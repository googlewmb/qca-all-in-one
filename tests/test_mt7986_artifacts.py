"""Exercise publication failures using small, real on-disk build fixtures."""

import hashlib
import importlib.util
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "nss/mt7986-25.12/collect_firmware.py"
SPEC = importlib.util.spec_from_file_location("mt7986_collect_firmware", SCRIPT)
collector = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(collector)


class FirmwareCollectionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.build = self.root / "openwrt"
        self.target = self.build / "bin/targets/mediatek/filogic"
        self.target.mkdir(parents=True)
        self.output = self.root / "firmware"
        (self.build / ".config").write_text("CONFIG_TARGET_mediatek_filogic=y\n", encoding="utf-8")
        self.images = []
        self.add_image("immortalwrt-clx_s20p-sysupgrade.bin", b"valid-sysupgrade-image", "sysupgrade")
        self.write_profiles()

    def add_image(self, name, content, image_type):
        (self.target / name).write_bytes(content)
        image = {
            "name": name, "type": image_type, "size": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
        }
        self.images.append(image)
        return image

    def write_profiles(self, *, target="mediatek/filogic", profiles=None):
        if profiles is None:
            profiles = {"clx_s20p": {"images": self.images}}
        (self.target / "profiles.json").write_text(
            json.dumps({"target": target, "profiles": profiles}), encoding="utf-8"
        )

    def collect(self, provenance=None):
        return collector.collect_firmware(self.build, self.output, provenance)

    def assert_rejected(self, message):
        with self.assertRaisesRegex(collector.ArtifactError, message):
            self.collect()
        self.assertFalse(self.output.exists(), "A rejected build must leave no publishable output")

    def test_compressed_images_metadata_and_final_checksums_survive(self):
        self.add_image("immortalwrt-clx_s20p-factory.img.gz", b"\x1f\x8bcompressed-factory", "factory")
        self.add_image("immortalwrt-clx_s20p-recovery.bin.gz", b"\x1f\x8bcompressed-recovery", "recovery")
        self.write_profiles()
        manifest = self.target / "immortalwrt-clx_s20p.manifest"
        manifest.write_text("base-files - 1.0\n", encoding="utf-8")
        (self.target / "feeds.buildinfo").write_text("src-git packages abc123\n", encoding="utf-8")
        upstream = "".join(f"{item['sha256']}  {item['name']}\n" for item in self.images)
        (self.target / "sha256sums").write_text(upstream, encoding="utf-8")
        (self.target / "packages").mkdir()
        (self.target / "packages/irrelevant.ipk").write_bytes(b"package")
        (self.build / "build-sources.txt").write_text("source revision: abc123\n", encoding="utf-8")

        result = self.collect()

        self.assertEqual(result, self.output.resolve())
        for image in self.images:
            self.assertEqual((self.output / image["name"]).read_bytes(), (self.target / image["name"]).read_bytes())
        self.assertFalse((self.output / "packages").exists())
        self.assertEqual((self.output / "upstream-sha256sums").read_text(), upstream)
        self.assertEqual((self.output / "build.config").read_bytes(), (self.build / ".config").read_bytes())
        self.assertEqual((self.output / "build-sources.txt").read_bytes(), (self.build / "build-sources.txt").read_bytes())
        listed = {}
        for line in (self.output / "sha256sums").read_text().splitlines():
            checksum, name = line.split("  ", 1)
            listed[name] = checksum
            self.assertEqual(checksum, hashlib.sha256((self.output / name).read_bytes()).hexdigest())
        self.assertEqual(set(listed), {path.name for path in self.output.iterdir()} - {"sha256sums"})

    def test_hash_mismatch_blocks_publication(self):
        path = self.target / self.images[0]["name"]
        path.write_bytes(b"tampered-sysupgrade-img")
        self.images[0]["size"] = path.stat().st_size
        self.write_profiles()
        self.assert_rejected("SHA256 does not match")

    def test_empty_image_is_not_publishable_even_with_matching_hash(self):
        (self.target / self.images[0]["name"]).write_bytes(b"")
        self.images[0].update(size=0, sha256=hashlib.sha256(b"").hexdigest())
        self.write_profiles()
        self.assert_rejected("file is empty")

    def test_metadata_without_images_cannot_be_published(self):
        (self.target / self.images[0]["name"]).unlink()
        self.images.clear()
        self.write_profiles()
        self.assert_rejected("No images were declared")

    def test_missing_one_of_multiple_declared_images_blocks_release(self):
        image = self.add_image("immortalwrt-clx_s20p-factory.bin", b"factory-image", "factory")
        self.write_profiles()
        (self.target / image["name"]).unlink()
        self.assert_rejected("Required file is missing")

    def test_path_traversal_and_platform_path_spellings_are_rejected(self):
        for name in ("../outside.bin", "..\\outside.bin", "/tmp/outside.bin", "C:\\outside.bin", "dir/image.bin", "image.bin\nforged"):
            with self.subTest(name=name):
                self.images[0]["name"] = name
                self.write_profiles()
                self.assert_rejected("Unsafe image filename")

    def test_another_device_profile_is_rejected(self):
        self.write_profiles(profiles={"clx_s20p": {"images": self.images}, "other_device": {"images": []}})
        self.assert_rejected("only profile clx_s20p")

    def test_wrong_target_is_rejected(self):
        self.write_profiles(target="qualcommax/ipq60xx")
        self.assert_rejected("target mediatek/filogic")

    def test_only_factory_images_are_rejected(self):
        self.images[0]["type"] = "factory"
        self.write_profiles()
        self.assert_rejected("No validated sysupgrade")

    def test_profiles_json_is_required(self):
        (self.target / "profiles.json").unlink()
        self.assert_rejected("Required file is missing")

    def test_preexisting_output_cannot_mix_old_and_new_firmware(self):
        self.output.mkdir()
        old = self.output / "old-image.bin"
        old.write_bytes(b"old-image")
        with self.assertRaisesRegex(collector.ArtifactError, "new or empty directory"):
            self.collect()
        self.assertEqual(list(self.output.iterdir()), [old])
        self.assertEqual(old.read_bytes(), b"old-image")

    def test_empty_existing_output_is_supported(self):
        self.output.mkdir()
        self.collect()
        self.assertTrue((self.output / self.images[0]["name"]).is_file())

    def test_explicit_provenance_is_copied(self):
        record = self.root / "source-revisions.txt"
        record.write_text("openwrt abc123\nfeeds def456\n", encoding="utf-8")
        self.collect(record)
        self.assertEqual((self.output / "build-sources.txt").read_bytes(), record.read_bytes())

    def test_configuration_audit_and_diff_are_included_in_checksums(self):
        audit = "Warning: optional package was dropped\n"
        (self.build / "config-audit.txt").write_text(audit, encoding="utf-8", newline="\n")
        (self.build / "config.diff").write_text("", encoding="utf-8")
        self.collect()
        self.assertEqual((self.output / "config-audit.txt").read_text(), audit)
        self.assertEqual((self.output / "config.diff").read_bytes(), b"")
        checksum_text = (self.output / "sha256sums").read_text()
        self.assertIn(hashlib.sha256(audit.encode()).hexdigest() + "  config-audit.txt\n", checksum_text)
        self.assertIn(hashlib.sha256(b"").hexdigest() + "  config.diff\n", checksum_text)

    def test_image_size_mismatch_is_rejected(self):
        self.images[0]["size"] += 1
        self.write_profiles()
        self.assert_rejected("Image size does not match")

    def test_duplicate_json_profile_keys_cannot_hide_an_image_set(self):
        (self.target / "profiles.json").write_text(
            '{"target":"mediatek/filogic","profiles":{"clx_s20p":{},"clx_s20p":{}}}',
            encoding="utf-8",
        )
        self.assert_rejected("Duplicate key in profiles.json")

    def test_command_reports_a_nonzero_status_for_invalid_artifacts(self):
        (self.target / self.images[0]["name"]).unlink()
        diagnostic = io.StringIO()
        with contextlib.redirect_stderr(diagnostic):
            status = collector.main(["--build-root", str(self.build), "--output", str(self.output)])
        self.assertEqual(status, 1)
        self.assertIn("Firmware collection failed", diagnostic.getvalue())
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
