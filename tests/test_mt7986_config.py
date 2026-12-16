import importlib.util
import tempfile
import unittest
from pathlib import Path


SPEC = importlib.util.spec_from_file_location(
    'check_config', Path(__file__).parents[1] / 'nss/mt7986-25.12/check_config.py')
CHECK = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CHECK)


class ConfigAuditTests(unittest.TestCase):
    def test_required_features_and_expected_target_pass(self):
        self.assertEqual(CHECK.audit(CHECK.REQUIRED, CHECK.REQUIRED), ([], []))

    def test_defconfig_cannot_silently_drop_wireless_or_bpf(self):
        for symbol in ('CONFIG_PACKAGE_kmod-mt_wifi', 'CONFIG_KERNEL_CGROUP_BPF'):
            with self.subTest(symbol=symbol):
                actual = dict(CHECK.REQUIRED)
                del actual[symbol]
                errors, differences = CHECK.audit(CHECK.REQUIRED, actual)
                self.assertTrue(any(symbol in line for line in errors))
                self.assertTrue(any(symbol in line for line in differences))

    def test_additional_device_is_rejected(self):
        actual = dict(CHECK.REQUIRED, CONFIG_TARGET_DEVICE_mediatek_filogic_DEVICE_other='y')
        self.assertTrue(CHECK.audit(CHECK.REQUIRED, actual)[0])

    def test_vendor_and_mt76_conflict_is_rejected(self):
        actual = dict(CHECK.REQUIRED)
        actual['CONFIG_PACKAGE_kmod-mt7915e'] = 'y'
        self.assertTrue(CHECK.audit(CHECK.REQUIRED, actual)[0])

    def test_missing_optional_package_is_visible(self):
        requested = dict(CHECK.REQUIRED, CONFIG_PACKAGE_optional='y')
        errors, differences = CHECK.audit(requested, CHECK.REQUIRED)
        self.assertFalse(errors)
        self.assertEqual(differences, ['CONFIG_PACKAGE_optional: requested y, actual n'])

    def test_explicit_disable_syntax_and_last_assignment(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / '.config'
            path.write_text('CONFIG_TEST=y\n# CONFIG_TEST is not set\nCONFIG_OTHER=m\n', encoding='utf-8')
            self.assertEqual(CHECK.read_config(path), {'CONFIG_TEST': 'n', 'CONFIG_OTHER': 'm'})


if __name__ == '__main__':
    unittest.main()
