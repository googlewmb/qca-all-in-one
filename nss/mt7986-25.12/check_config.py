#!/usr/bin/env python3
"""Reject a wrong target or missing core features after OpenWrt defconfig."""
import argparse
import re
from pathlib import Path


REQUIRED = {
    'CONFIG_TARGET_mediatek': 'y',
    'CONFIG_TARGET_mediatek_filogic': 'y',
    'CONFIG_TARGET_MULTI_PROFILE': 'y',
    'CONFIG_TARGET_PER_DEVICE_ROOTFS': 'y',
    'CONFIG_TARGET_DEVICE_mediatek_filogic_DEVICE_clx_s20p': 'y',
    'CONFIG_JSON_OVERVIEW_IMAGE_INFO': 'y',
    'CONFIG_PACKAGE_kmod-mt_wifi': 'y',
    'CONFIG_PACKAGE_kmod-warp': 'y',
    'CONFIG_PACKAGE_mtwifi-cfg-ucode': 'y',
    'CONFIG_PACKAGE_firewall4': 'y',
    'CONFIG_PACKAGE_dnsmasq-full': 'y',
    'CONFIG_PACKAGE_luci': 'y',
    'CONFIG_PACKAGE_luci-app-passwall': 'y',
    'CONFIG_PACKAGE_luci-app-openclash': 'y',
    'CONFIG_PACKAGE_smartdns': 'y',
    'CONFIG_PACKAGE_dae': 'y',
    'CONFIG_PACKAGE_daed': 'y',
    'CONFIG_PACKAGE_luci-app-daede': 'y',
    'CONFIG_PACKAGE_rtp2httpd': 'y',
    'CONFIG_PACKAGE_luci-app-rtp2httpd': 'y',
    'CONFIG_PACKAGE_easytier': 'y',
    'CONFIG_PACKAGE_luci-app-easytier': 'y',
    'CONFIG_PACKAGE_luci-theme-fluent': 'y',
    'CONFIG_KERNEL_DEBUG_INFO_BTF': 'y',
    'CONFIG_KERNEL_CGROUP_BPF': 'y',
}


def read_config(path):
    values = {}
    for line in Path(path).read_text(encoding='utf-8').splitlines():
        match = re.fullmatch(r'(CONFIG_[A-Za-z0-9_.+@:-]+)=(.*)', line)
        if match:
            values[match[1]] = match[2]
        else:
            match = re.fullmatch(r'# (CONFIG_[A-Za-z0-9_.+@:-]+) is not set', line)
            if match:
                values[match[1]] = 'n'
    return values


def audit(requested, actual):
    errors = []
    for symbol, value in REQUIRED.items():
        if actual.get(symbol, 'n') != value:
            errors.append(f'{symbol}: required {value}, actual {actual.get(symbol, "n")}')
    devices = {key for key, value in actual.items()
               if key.startswith('CONFIG_TARGET_DEVICE_') and value == 'y'}
    if devices != {'CONFIG_TARGET_DEVICE_mediatek_filogic_DEVICE_clx_s20p'}:
        errors.append(f'Unexpected device selection: {sorted(devices)}')
    if actual.get('CONFIG_TARGET_ALL_PROFILES') == 'y':
        errors.append('CONFIG_TARGET_ALL_PROFILES must be disabled')
    if actual.get('CONFIG_PACKAGE_kmod-mt7915e') in ('y', 'm'):
        errors.append('Both mt76 and vendor mt_wifi drivers are selected')
    differences = []
    for symbol, value in sorted(requested.items()):
        resolved = actual.get(symbol, 'n')
        if value != resolved:
            differences.append(f'{symbol}: requested {value}, actual {resolved}')
    return errors, differences


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--requested', required=True, type=Path)
    parser.add_argument('--actual', required=True, type=Path)
    parser.add_argument('--report', required=True, type=Path)
    args = parser.parse_args()
    errors, differences = audit(read_config(args.requested), read_config(args.actual))
    lines = ['MT7986 25.12 / S20P configuration audit',
             f'Critical errors: {len(errors)}',
             f'Requested/resolved differences: {len(differences)}', '']
    if errors:
        lines += ['ERROR: required target/features missing', *errors, '']
    if differences:
        lines += ['WARNING: options changed or unavailable after defconfig',
                  'Review these differences before flashing or expecting these features.',
                  *differences, '']
    else:
        lines += ['All requested options survived defconfig.', '']
    report = '\n'.join(lines)
    args.report.write_text(report, encoding='utf-8')
    print(report)
    return 1 if errors else 0


if __name__ == '__main__':
    raise SystemExit(main())
