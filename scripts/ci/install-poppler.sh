#!/usr/bin/env bash
# Install poppler-utils (pdftotext) without trusting the runner image's apt mirror.
#
# Why: on 2026-12-10, on image build 20261207.23.1, `apt-get update` returned success with an index that
# did not contain poppler-utils, so the retry loop answered "E: Unable to locate package" three times and
# the job died before pytest ran a single test. Retrying an index that does not contain the package cannot
# work, so this path does not use the runner's apt index at all: it reads the release's own Packages index
# from an Ubuntu mirror, downloads the .deb set poppler-utils needs, and installs it with dpkg.
#
# apt stays as the fallback, and the step fails loudly when neither path works: a green run whose receipt
# tests silently skipped is worse than a red one.
set -uo pipefail

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)

read -r -a MIRRORS <<< "${POPPLER_MIRRORS:-https://archive.ubuntu.com/ubuntu https://security.ubuntu.com/ubuntu https://mirrors.edge.kernel.org/ubuntu https://mirror.math.princeton.edu/pub/ubuntu}"

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

version() {
  command -v pdftotext >/dev/null 2>&1 || return 1
  pdftotext -v 2>&1 | head -1
}

download_and_dpkg() {
  local manifest="$work/debs.txt" name path mirror count=0
  python3 "$SCRIPT_DIR/poppler_debs.py" --mirrors "$(IFS=,; printf '%s' "${MIRRORS[*]}")" > "$manifest" || return 1
  if [ ! -s "$manifest" ]; then
    echo "poppler-utils is already installed; nothing to download"
    return 0
  fi
  while IFS=$'\t' read -r name path; do
    count=$((count + 1))
    for mirror in "${MIRRORS[@]}"; do
      if curl -fsSL --retry 3 --retry-delay 3 --retry-all-errors --max-time 180 \
           "$mirror/$path" -o "$work/$name"; then
        break
      fi
    done
    if [ ! -s "$work/$name" ]; then
      echo "::error::poppler: $name could not be downloaded from any mirror (tried ${MIRRORS[*]})"
      return 1
    fi
  done < "$manifest"
  echo "downloaded $count .deb file(s) straight from a mirror"
  sudo dpkg -i "$work"/*.deb
}

apt_install() {
  local attempt
  for attempt in 1 2 3; do
    if sudo apt-get update && sudo apt-get install -y poppler-utils; then
      return 0
    fi
    echo "apt attempt $attempt failed; retrying in 20s"
    sleep 20
  done
  sudo apt-get install -y poppler-utils
}

if download_and_dpkg && version; then
  echo "poppler-utils installed from a mirror, without the runner's apt index: $(version)"
  exit 0
fi

echo "::warning::poppler: the direct .deb path did not produce pdftotext; falling back to apt"
if apt_install && version; then
  echo "poppler-utils installed by apt: $(version)"
  exit 0
fi

echo "::error::poppler-utils is not installable on this runner: no mirror delivered the .deb set and apt cannot locate the package. The receipt tests would silently skip, so this job fails instead of going green without them."
exit 1
