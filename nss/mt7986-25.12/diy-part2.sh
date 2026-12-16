#!/bin/bash
# MT7986 / ImmortalWrt 25.12 only. Run from the OpenWrt source tree.
set -eo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
TOPDIR="$(pwd)"
export TOPDIR
[ -f rules.mk ] && [ -f .config ] || {
    echo 'ERROR: run DIY2 from the configured OpenWrt source tree' >&2
    exit 1
}

# DIY1 owns these repositories. A second clone here creates duplicate packages
# and deleting the feed sources leaves dangling package/feeds links.
for source in package/myapp/passwall/luci-app-passwall/Makefile \
              package/myapp/passwall-packages/sing-box/Makefile; do
    [ -f "$source" ] || { echo "ERROR: missing DIY1 source: $source" >&2; exit 1; }
done

# PassWall also bundles SmartDNS. The explicitly cloned pymumu source is the
# requested provider; exclude the bundled Makefile before metadata scanning.
# Retain it alongside its repository so the source revision remains traceable.
[ -f package/myapp/smartdns/Makefile ] || {
    echo 'ERROR: missing standalone pymumu SmartDNS source' >&2
    exit 1
}
if [ -f package/myapp/passwall-packages/smartdns/Makefile ]; then
    mv package/myapp/passwall-packages/smartdns/Makefile \
       package/myapp/passwall-packages/smartdns/Makefile.mt7986-disabled
fi

# Keep the existing Rust workaround and refresh its package metadata.
# Preserve the feed's native Go toolchains: 25.12 provides golang-bootstrap
# and versioned golang1.26/golang1.27 host packages used by its applications.
# Replacing that tree leaves stale feed links and removes golang1.27/host.
# Current third-party dae/daed and Xray need Go 1.27 even when their Makefiles
# request the unversioned golang/host alias. Select that native toolchain.
GOLANG_DIR=feeds/packages/lang/golang
[ -f "$GOLANG_DIR/golang1.27/Makefile" ] || {
    echo 'ERROR: packages feed is missing the native Go 1.27 toolchain' >&2
    exit 1
}
sed -i 's/^GO_DEFAULT_VERSION:=.*/GO_DEFAULT_VERSION:=1.27/' "$GOLANG_DIR/golang-values.mk"
grep -qx 'GO_DEFAULT_VERSION:=1.27' "$GOLANG_DIR/golang-values.mk"
RUST_MK=feeds/packages/lang/rust/Makefile
if [ -f "$RUST_MK" ]; then
    sed -i 's/--set=llvm\.download-ci-llvm=true/--set=llvm.download-ci-llvm=false/' "$RUST_MK"
fi
./scripts/feeds update -i packages
./scripts/feeds install -a

# The standalone SmartDNS package is outside feeds/packages/net.
for makefile in package/myapp/smartdns/Makefile \
                package/myapp/smartdns/package/openwrt/Makefile; do
    if [ -f "$makefile" ]; then
        sed -i 's@include ../../lang/rust/rust-package.mk@include $(TOPDIR)/feeds/packages/lang/rust/rust-package.mk@g' "$makefile"
    fi
done

# All standalone LuCI packages must exist before scanning for duplicates.
git clone --depth 1 https://github.com/eamonxg/luci-theme-shadcn.git \
    package/myapp/luci-theme-shadcn
git clone --depth 1 https://github.com/jerrykuku/luci-theme-argon.git \
    package/myapp/luci-theme-argon

# Use OpenWrt's own Makefile evaluation, which also expands LUCI_NAME,
# BuildPackage macros, translations and multiple packages from one source.
MYAPP_TMP="$TOPDIR/tmp/mt7986-myapp"
mkdir -p "$MYAPP_TMP/info"
make -s prepare-mk OPENWRT_BUILD=
make -s -f include/scan.mk IS_TTY=0 SCAN_TARGET=packageinfo \
    SCAN_DIR=package/myapp SCAN_NAME=package SCAN_DEPTH=5 SCAN_EXTRA= \
    TMP_DIR="$MYAPP_TMP"
python3 "$SCRIPT_DIR/package_sources.py" --topdir "$TOPDIR" \
    --myapp-index "$MYAPP_TMP/.packageinfo"

# Put the binary into the rootfs overlay, rather than an unused feed checkout.
# A configuration-only run does not need a target executable.
if grep -qx 'CONFIG_PACKAGE_luci-app-openclash=y' .config && \
   [ "${BUILD_CONFIG_ONLY:-false}" != true ]; then
    core_tmp="$(mktemp -d)"
    trap 'rm -rf "$core_tmp"' EXIT
    curl --fail --location --show-error --silent --connect-timeout 15 \
        --max-time 120 --retry 3 \
        https://raw.githubusercontent.com/vernesong/OpenClash/core/master/meta/clash-linux-arm64.tar.gz \
        --output "$core_tmp/clash.tar.gz"
    tar -xzf "$core_tmp/clash.tar.gz" -C "$core_tmp"
    [ -s "$core_tmp/clash" ] || { echo 'ERROR: OpenClash core archive has no clash binary' >&2; exit 1; }
    python3 - "$core_tmp/clash" <<'PY'
from pathlib import Path
import struct
import sys
with Path(sys.argv[1]).open('rb') as binary:
    header = binary.read(20)
if (len(header) != 20 or header[:6] != b'\x7fELF\x02\x01'
        or struct.unpack_from('<H', header, 18)[0] != 183):
    raise SystemExit('ERROR: OpenClash core must be a little-endian AArch64 ELF64 binary')
PY
    install -Dm0755 "$core_tmp/clash" files/etc/openclash/core/clash_meta
    sha256sum files/etc/openclash/core/clash_meta > tmp/openclash-core.sha256
    rm -rf "$core_tmp"
    trap - EXIT
fi

DDNS_CONFIG=feeds/packages/net/ddns-scripts/files/etc/config/ddns
if [ -f "$DDNS_CONFIG" ]; then
    sed -i '/myddns_ipv4/,$d' "$DDNS_CONFIG"
fi

# Keep the upstream conntrack sizing and the MT7986 kernel defaults. The
# shared script's fixed 655550 entries and Qualcomm SKB recycler do not belong
# to this platform.

# Upstream boot generates mtwifi configuration before uci-defaults and already
# enables new radios. Keep that lifecycle and restored user radio settings.

echo 'MT7986 25.12 DIY2 OK'
