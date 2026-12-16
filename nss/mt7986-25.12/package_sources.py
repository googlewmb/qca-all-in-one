#!/usr/bin/env python3
"""Resolve source packages from OpenWrt's evaluated package metadata.

Only package/feeds symlinks are changed; feed checkouts remain intact. A
Makefile is an indivisible source unit, even when it emits several packages.
"""
import argparse
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import sys

THIRD_PARTY = ("nas", "nas_luci", "jjm2473_apps", "kenzo", "small")
LOCKED = {
    "dae": "feeds/small/dae",
    "daed": "feeds/small/daed",
    "rtp2httpd": "feeds/rtp2httpd/openwrt-support/rtp2httpd",
    "luci-app-rtp2httpd": "feeds/rtp2httpd/openwrt-support/luci-app-rtp2httpd",
}


@dataclass
class Source:
    directory: Path
    packages: set[str] = field(default_factory=set)
    feed: str | None = None
    priority: tuple = (3, 0)


def read_index(index: Path, topdir: Path) -> dict[Path, Source]:
    sources = {}
    current = None
    for line in index.read_text(encoding="utf-8").splitlines():
        if line.startswith("Source-Makefile: " ):
            name = line.partition(":")[2].strip()
            directory = (topdir / name).resolve().parent
            if not directory.is_relative_to(topdir):
                raise ValueError(f"source escapes OpenWrt tree: {name}")
            current = sources.setdefault(directory, Source(directory))
            parts = directory.relative_to(topdir).parts
            if len(parts) > 2 and parts[0] == "feeds":
                current.feed = parts[1]
        elif line.startswith("Package: ") and current is not None:
            name = line.partition(":")[2].strip()
            if re.fullmatch(r"[A-Za-z0-9_.+@:-]+", name):
                current.packages.add(name)
    return sources


def choose_sources(candidates: dict[Path, Source], requested: set[str]):
    accepted = {}
    package_owner = {}
    source_owner = {}
    removed_packages = set()
    for source in sorted(candidates.values(), key=lambda s: (s.priority, str(s.directory))):
        conflicts = {package_owner[p] for p in source.packages if p in package_owner}
        if source.directory.name in source_owner:
            conflicts.add(source_owner[source.directory.name])
        if conflicts:
            if source.priority[0] <= 1:
                raise ValueError(f"conflicting mandatory source: {source.directory}; owners: {sorted(map(str, conflicts))}")
            removed_packages.update(source.packages)
            continue
        accepted[source.directory] = source
        source_owner[source.directory.name] = source.directory
        package_owner.update((package, source.directory) for package in source.packages)
    lost = requested & (removed_packages - package_owner.keys())
    if lost:
        raise ValueError("source replacement would drop selected packages: " + ", ".join(sorted(lost)))
    return accepted


def configure(topdir: Path, myapp_index: Path):
    topdir = topdir.resolve()
    local = read_index(myapp_index, topdir)
    if not local or not any(s.packages for s in local.values()):
        raise ValueError("empty standalone package index; inspect logs/package/myapp/*/dump.txt")
    for source in local.values():
        if not source.directory.is_relative_to(topdir / "package/myapp"):
            raise ValueError(f"unexpected standalone source: {source.directory}")
        source.priority = (0, 0)
    feeds = {}
    available = {}
    for index in sorted((topdir / "feeds").glob("*.index")):
        entries = read_index(index, topdir)
        feeds[index.stem] = entries
        available.update(entries)
    requested = set(re.findall(
        r"^CONFIG_PACKAGE_([A-Za-z0-9_.+@:-]+)=(?:y|m)$",
        (topdir / ".config").read_text(encoding="utf-8"), re.MULTILINE,
    ))
    existing = {}
    candidates = dict(local)
    for entry in sorted((topdir / "package/feeds").glob("*/*")):
        if not entry.is_symlink():
            raise ValueError(f"refusing to replace a non-symlink feed entry: {entry}")
        directory = entry.resolve()
        if directory not in available:
            raise ValueError(f"feed entry has no evaluated metadata: {entry} -> {directory}")
        existing[entry] = directory
        candidates.setdefault(directory, available[directory])
    local_packages = set().union(*(s.packages for s in local.values()))
    for package in sorted(requested - local_packages - LOCKED.keys()):
        for preference, feed in enumerate(THIRD_PARTY):
            matches = [s for s in feeds.get(feed, {}).values() if package in s.packages]
            if matches:
                if len(matches) > 1:
                    raise ValueError(f"feed {feed} defines {package} more than once")
                source = matches[0]
                source.priority = min(source.priority, (2, preference))
                candidates[source.directory] = source
                break
    for package, relative in LOCKED.items():
        directory = (topdir / relative).resolve()
        source = available.get(directory)
        if source is None or package not in source.packages:
            raise ValueError(f"required source unavailable: {package} from {relative}")
        source.priority = (1, 0)
        candidates[directory] = source
    accepted = choose_sources(candidates, requested)
    desired = {}
    for source in accepted.values():
        if source.feed:
            entry = topdir / "package/feeds" / source.feed / source.directory.name
            if entry in desired and desired[entry] != source.directory:
                raise ValueError(f"source-link collision: {entry}")
            desired[entry] = source.directory
    # Plan and validate every change before touching the installation entries.
    for entry in desired:
        if entry.exists() and not entry.is_symlink():
            raise ValueError(f"refusing to replace a directory: {entry}")
    for entry, directory in existing.items():
        if desired.get(entry) != directory:
            print(f"Remove duplicate feed entry: {entry.relative_to(topdir)}")
            entry.unlink()
    for entry, directory in desired.items():
        if not entry.is_symlink():
            entry.parent.mkdir(parents=True, exist_ok=True)
            entry.symlink_to(directory, target_is_directory=True)
    report = [{
        "source": str(s.directory.relative_to(topdir)).replace("\\", "/"),
        "feed": s.feed or "package/myapp",
        "packages": sorted(s.packages),
    } for s in sorted(accepted.values(), key=lambda s: str(s.directory))]
    output = topdir / "tmp/mt7986-package-sources.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Resolved {len(report)} source packages; report: {output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--topdir", type=Path, required=True)
    parser.add_argument("--myapp-index", type=Path, required=True)
    args = parser.parse_args()
    try:
        configure(args.topdir, args.myapp_index)
    except (OSError, ValueError) as error:
        parser.exit(1, f"ERROR: {error}\n")


if __name__ == "__main__":
    main()
