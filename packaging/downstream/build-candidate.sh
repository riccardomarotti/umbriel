#!/usr/bin/env bash
# Builds and tests a downstream candidate inside archlinux:base-devel.
#
# Environment:
#   SRC       checked-out worktree of the candidate (read-only use)
#   BUILD     empty writable build directory
#   HOST_UID  uid that owns SRC on the host
#   COMMIT    commit to check out from SRC
#
# Runs the unit and umbrielfx suites. The headless harness checks need a DRM
# render node, which a GitHub runner does not have; packaging/downstream/
# dry-run.sh runs them on a workstation instead.
set -Eeuo pipefail

: "${SRC:?SRC is required}" "${BUILD:?BUILD is required}" "${COMMIT:?COMMIT is required}"

defaults_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=arch-deps.sh
# shellcheck disable=SC1091
source "$defaults_dir/arch-deps.sh"

install_build_deps
prepare_builder
builder_dir "$BUILD"

cd "$SRC"
git checkout --quiet --detach "$COMMIT"

# Match upstream CI: a debug build with warnings as errors, where every target
# is compiled. The release build happens through makepkg in check-package.sh.
as_builder meson setup "$BUILD" . \
  --buildtype=debug \
  --prefix=/usr \
  --wrap-mode=nodownload \
  -Dcpp_std=c++23 \
  -Dwerror=true \
  -Dtests=enabled \
  -Dinit=systemd
as_builder meson compile -C "$BUILD"
as_builder meson test -C "$BUILD" --print-errorlogs
