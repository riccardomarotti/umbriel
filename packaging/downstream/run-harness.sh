#!/usr/bin/env bash
# Runs the upstream headless harness checks against one downstream commit.
# Needs a DRM render node, so it is not part of the GitHub workflow; use it
# from packaging/downstream/dry-run.sh or by hand on a workstation.
#
# Environment:
#   SRC       checked-out worktree (read-only use)
#   BUILD     writable build directory
#   HOST_UID  uid that owns SRC on the host
#   COMMIT    commit to check out from SRC
set -Eeuo pipefail

: "${SRC:?}" "${BUILD:?}" "${COMMIT:?}"

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$script_dir/arch-deps.sh"

install_build_deps
pacman -S --noconfirm --needed grim jq python foot wl-clipboard imagemagick ttf-dejavu ripgrep >/dev/null
prepare_builder
builder_dir "$BUILD"

cd "$SRC"
git checkout --quiet --detach "$COMMIT"

as_builder meson setup "$BUILD" . \
  --buildtype=debug \
  --prefix=/usr \
  --wrap-mode=nodownload \
  -Dcpp_std=c++23 \
  -Dwerror=true \
  -Dtests=enabled \
  -Dharness=enabled \
  -Dinit=systemd
as_builder meson compile -C "$BUILD" umbriel harness-clients

# check.sh reads --help to find the harness-only commands; report the real
# runtime error here instead of its generic message.
help_output="$(as_builder "$BUILD/umbriel" --help 2>&1 || true)"
if ! grep -qw settle <<< "$help_output"; then
  printf '%s\n' "$help_output" >&2
  echo 'the harness build cannot run its own binary; --help did not list settle' >&2
  exit 1
fi

as_builder bash tests/harness/check.sh "$BUILD/umbriel" -j "$(nproc)"
