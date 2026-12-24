#!/usr/bin/env bash
# Build the Apple Maps drive-time helper (chief-maps-eta) used by commute.eta when
# "commute_provider" is "apple". Run this on the Mac; it needs the Xcode command line tools.
#
#   scripts/cos-build-maps-helper.sh
#
# The helper reads and writes no files and starts no other program. It is only ever run by cos,
# with two rounded coordinates. It needs no Calendar-style permission and no signing identity.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
pkg="${root}/cos/helpers/maps-eta"
out="${pkg}/build/chief-maps-eta"

swift build -c release --package-path "${pkg}"
mkdir -p "${pkg}/build"
cp "${pkg}/.build/release/maps-eta" "${out}"
chmod 755 "${out}"
codesign --force --sign - "${out}" >/dev/null 2>&1 || true

echo "Built: ${out}"
echo "Check it (one real Apple Maps lookup, Sims to Clayton):"
echo "  ${out} --from 35.76,-78.06 --to 35.65,-78.46"
