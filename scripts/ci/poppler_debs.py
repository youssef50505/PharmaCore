#!/usr/bin/env python3
"""Resolve the .deb files needed to install poppler-utils, without the runner's apt index.

Why this exists: on 2026-12-10 some runners on image build 20261207.23.1 returned success from
`apt-get update` with an index that did not contain poppler-utils, so `apt-get install poppler-utils`
answered "E: Unable to locate package" three times in a row and the job died before pytest. A retry
cannot help when the package is not in the index it just fetched.

This reads the release's own Packages index straight from a mirror over HTTPS, walks poppler-utils'
Depends (skipping anything dpkg already reports installed), and prints one "filename<TAB>path" line
per .deb, where path is relative to a mirror root. The caller downloads them and installs with dpkg.

Exit codes:
  0  a manifest was printed
  2  no mirror answered with a Packages index for this release
  3  poppler-utils is not in any index that answered
"""

from __future__ import annotations

import argparse
import gzip
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

MIRRORS = [
    "https://archive.ubuntu.com/ubuntu",
    "https://security.ubuntu.com/ubuntu",
    "https://mirrors.edge.kernel.org/ubuntu",
    "https://mirror.math.princeton.edu/pub/ubuntu",
]

# Dependencies that are always part of a base image; resolving them adds noise, never a fix.
SKIP = {"libc6", "libstdc++6", "zlib1g", "dpkg", "debconf"}


def os_release() -> tuple[str, str]:
    values: dict[str, str] = {}
    with open("/etc/os-release", encoding="utf-8") as handle:
        for line in handle:
            key, _, value = line.strip().partition("=")
            values[key] = value.strip('"')
    codename = values.get("VERSION_CODENAME") or values.get("UBUNTU_CODENAME") or ""
    version = values.get("VERSION_ID", "")
    return codename, version


def arch() -> str:
    return subprocess.run(["dpkg", "--print-architecture"], capture_output=True, text=True,
                          check=True).stdout.strip()


def installed(name: str) -> bool:
    if os.environ.get("POPPLER_IGNORE_INSTALLED") == "1":
        return False
    result = subprocess.run(["dpkg-query", "-W", "-f=${db:Status-Status}", name],
                            capture_output=True, text=True)
    return result.returncode == 0 and result.stdout.strip() == "installed"


def fetch(url: str, timeout: int = 120) -> bytes | None:
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as response:
                return response.read()
        except (urllib.error.URLError, TimeoutError, OSError):
            if attempt == 2:
                return None
    return None


def parse_stanzas(text: str) -> dict[str, dict[str, str]]:
    packages: dict[str, dict[str, str]] = {}
    for stanza in text.split("\n\n"):
        if "Package: " not in stanza:
            continue
        fields: dict[str, str] = {}
        for line in stanza.splitlines():
            if line[:1] in (" ", "\t") or ": " not in line:
                continue
            key, _, value = line.partition(": ")
            fields[key] = value.strip()
        name = fields.get("Package")
        if name:
            packages[name] = fields
    return packages


def index_bytes(mirror: str, suite: str, component: str, arch_: str) -> bytes | None:
    """The Packages.gz for one suite/component, from the local cache when one is given."""
    cache = os.environ.get("POPPLER_INDEX_DIR")
    if cache:
        cached = os.path.join(cache, f"{suite}-{component}.gz")
        if os.path.exists(cached):
            with open(cached, "rb") as handle:
                return handle.read()
    return fetch(f"{mirror}/dists/{suite}/{component}/binary-{arch_}/Packages.gz")


def load_indexes(codename: str, arch_: str, mirrors: list[str]) -> dict[str, dict[str, str]]:
    """name -> newest stanza, updates first, then security, then the release suite.

    Only the main component is read first: poppler-utils, libpoppler and poppler-data all live there. The
    universe indexes are read only when the package is not in main, which keeps a normal run to three
    downloads instead of six.
    """
    suites = [f"{codename}-updates", f"{codename}-security", codename]
    merged: dict[str, dict[str, str]] = {}
    answered = 0

    def load(component: str) -> None:
        nonlocal answered
        for suite in suites:
            for mirror in mirrors:
                blob = index_bytes(mirror, suite, component, arch_)
                if not blob:
                    continue
                try:
                    text = gzip.decompress(blob).decode("utf-8", "replace")
                except OSError:
                    continue
                answered += 1
                for name, fields in parse_stanzas(text).items():
                    merged.setdefault(name, fields)
                break

    load("main")
    if "poppler-utils" not in merged:
        load("universe")
    return merged


def alternatives(dep: str) -> list[str]:
    return [re.sub(r"\s*\(.*?\)", "", part).strip() for part in dep.split("|")]


def resolve(index: dict[str, dict[str, str]], root: str) -> list[dict[str, str]]:
    needed: list[dict[str, str]] = []
    seen: set[str] = set()
    queue = [root]
    while queue:
        name = queue.pop(0)
        if name in seen or name in SKIP or installed(name):
            continue
        fields = index.get(name)
        if not fields:
            continue
        seen.add(name)
        needed.append(fields)
        for dep in (fields.get("Depends") or "").split(","):
            dep = dep.strip()
            if not dep:
                continue
            for option in alternatives(dep):
                if option in index and not installed(option):
                    queue.append(option)
                    break
    return needed


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--package", default="poppler-utils")
    parser.add_argument("--mirrors", default=",".join(MIRRORS))
    args = parser.parse_args()

    codename, version = os_release()
    codename = os.environ.get("POPPLER_CODENAME") or codename
    if not codename:
        print(f"cannot read VERSION_CODENAME from /etc/os-release (VERSION_ID={version or '?'})",
              file=sys.stderr)
        return 2
    arch_ = arch()
    mirrors = [m.strip().rstrip("/") for m in args.mirrors.split(",") if m.strip()]

    index = load_indexes(codename, arch_, mirrors)
    if not index:
        print(f"no Ubuntu mirror answered with a Packages index for {codename} ({arch_}); tried "
              + ", ".join(mirrors), file=sys.stderr)
        return 2
    if args.package not in index:
        print(f"{args.package} is not in the Packages index of {codename} ({arch_}) on any mirror that "
              "answered: " + ", ".join(mirrors), file=sys.stderr)
        return 3

    for fields in resolve(index, args.package):
        filename = os.path.basename(fields["Filename"])
        print(f"{filename}\t{fields['Filename']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
