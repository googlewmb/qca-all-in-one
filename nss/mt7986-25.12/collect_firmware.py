#!/usr/bin/env python3
"""Validate and collect only the CLX S20P images from an OpenWrt build."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile


TARGET = "mediatek/filogic"
PROFILE = "clx_s20p"
SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]*\Z")
SHA256 = re.compile(r"[0-9a-fA-F]{64}\Z")
RESERVED_NAMES = {
    "build.config", "build-sources.txt", "upstream-sha256sums",
    "config-audit.txt", "config.diff",
}


class ArtifactError(ValueError):
    """The build cannot safely be published."""


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def regular_file(path, *, nonempty=False):
    try:
        info = path.lstat()
    except FileNotFoundError as exc:
        raise ArtifactError(f"Required file is missing: {path}") from exc
    if not stat.S_ISREG(info.st_mode):
        raise ArtifactError(f"Expected a regular file, not a symlink or directory: {path}")
    if nonempty and info.st_size == 0:
        raise ArtifactError(f"Required file is empty: {path}")
    return info


def unique_object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ArtifactError(f"Duplicate key in profiles.json: {name}")
        result[name] = value
    return result


def declared_images(target_dir):
    metadata = target_dir / "profiles.json"
    regular_file(metadata, nonempty=True)
    try:
        overview = json.loads(metadata.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
    except (json.JSONDecodeError, UnicodeError) as exc:
        raise ArtifactError(f"Invalid profiles.json: {exc}") from exc
    if not isinstance(overview, dict) or overview.get("target") != TARGET:
        raise ArtifactError(f"profiles.json must describe target {TARGET}")
    profiles = overview.get("profiles")
    if not isinstance(profiles, dict) or set(profiles) != {PROFILE}:
        raise ArtifactError(f"profiles.json must contain only profile {PROFILE}")
    profile = profiles[PROFILE]
    images = profile.get("images") if isinstance(profile, dict) else None
    if not isinstance(images, list) or not images:
        raise ArtifactError(f"No images were declared for {PROFILE}")

    expected = {}
    has_sysupgrade = False
    for image in images:
        if not isinstance(image, dict):
            raise ArtifactError("Every declared image must be an object")
        name = image.get("name")
        if not isinstance(name, str) or not SAFE_NAME.fullmatch(name):
            raise ArtifactError(f"Unsafe image filename: {name!r}")
        if name in RESERVED_NAMES or name in {"sha256sums", "profiles.json"}:
            raise ArtifactError(f"Image filename conflicts with build metadata: {name}")
        if name in expected:
            raise ArtifactError(f"Image is declared more than once: {name}")
        checksum = image.get("sha256")
        if not isinstance(checksum, str) or not SHA256.fullmatch(checksum):
            raise ArtifactError(f"Image has no valid SHA256: {name}")
        info = regular_file(target_dir / name, nonempty=True)
        if "size" in image and (
            type(image["size"]) is not int or image["size"] != info.st_size
        ):
            raise ArtifactError(f"Image size does not match profiles.json: {name}")
        checksum = checksum.lower()
        if sha256(target_dir / name) != checksum:
            raise ArtifactError(f"Image SHA256 does not match profiles.json: {name}")
        expected[name] = checksum
        if image.get("type") == "sysupgrade":
            has_sysupgrade = True
    if not has_sysupgrade:
        raise ArtifactError("No validated sysupgrade image was produced")
    return expected


def collect_firmware(build_root, output, provenance=None):
    build_root = Path(build_root).resolve(strict=True)
    target_dir = build_root / "bin" / "targets" / "mediatek" / "filogic"
    if not target_dir.is_dir() or target_dir.is_symlink():
        raise ArtifactError(f"Required target output directory is missing or unsafe: {target_dir}")
    target_dir = target_dir.resolve(strict=True)
    if not target_dir.is_relative_to(build_root):
        raise ArtifactError("Target output escapes the build root")
    output = Path(output).absolute()
    if output.is_symlink():
        raise ArtifactError("Output directory must not be a symlink")
    output = output.resolve()
    if output.is_relative_to(target_dir) or target_dir.is_relative_to(output):
        raise ArtifactError("Output directory must not overlap the target directory")
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise ArtifactError(f"Output must be a new or empty directory: {output}")

    expected = declared_images(target_dir)
    config = build_root / ".config"
    regular_file(config, nonempty=True)
    source_record = Path(provenance) if provenance is not None else build_root / "build-sources.txt"
    if provenance is not None or source_record.exists():
        regular_file(source_record, nonempty=True)
    else:
        source_record = None
    config_reports = []
    for name in ("config-audit.txt", "config.diff"):
        report = build_root / name
        if report.exists() or report.is_symlink():
            regular_file(report)
            config_reports.append(report)

    source_files = []
    for source in sorted(target_dir.iterdir()):
        if stat.S_ISREG(source.lstat().st_mode):
            if not SAFE_NAME.fullmatch(source.name) or source.name in RESERVED_NAMES:
                raise ArtifactError(f"Unsafe or reserved target filename: {source.name!r}")
            source_files.append(source)
    # All validation happens before creating the output. A failed copy or a file
    # changing during collection also leaves no partially publishable directory.
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".mt7986-artifacts-", dir=output.parent) as temporary:
        staged = Path(temporary) / "firmware"
        staged.mkdir()
        for source in source_files:
            destination = "upstream-sha256sums" if source.name == "sha256sums" else source.name
            shutil.copy2(source, staged / destination)
        shutil.copy2(config, staged / "build.config")
        if source_record is not None:
            shutil.copy2(source_record, staged / "build-sources.txt")
        for report in config_reports:
            shutil.copy2(report, staged / report.name)
        for name, checksum in expected.items():
            if sha256(staged / name) != checksum:
                raise ArtifactError(f"Image changed during collection: {name}")
        checksums = [
            f"{sha256(path)}  {path.name}\n" for path in sorted(staged.iterdir())
        ]
        (staged / "sha256sums").write_text("".join(checksums), encoding="utf-8", newline="\n")
        if output.exists():
            output.rmdir()
        os.replace(staged, output)
    return output


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--provenance", type=Path, help="Optional build source revision record")
    arguments = parser.parse_args(argv)
    try:
        destination = collect_firmware(arguments.build_root, arguments.output, arguments.provenance)
    except (ArtifactError, OSError) as exc:
        print(f"Firmware collection failed: {exc}", file=sys.stderr)
        return 1
    print(f"Validated {PROFILE} firmware collected in {destination}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
