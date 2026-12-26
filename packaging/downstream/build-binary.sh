#!/usr/bin/env bash
# Installs a validated downstream commit into a staging tree and packs it as
# the portable archive published for the -bin package.
#
# Environment:
#   SRC        checked-out worktree of the candidate (read-only use)
#   OUT        writable directory that receives the archive and its checksum
#   HOST_UID   uid that owns SRC on the host
#   COMMIT     commit to check out from SRC
#   PKGVER     upstream release version, without the leading v
#   PKGREL     package release number
#   NOTE_FILE  rendered DOWNSTREAM.md for the package
set -Eeuo pipefail

: "${SRC:?}" "${OUT:?}" "${COMMIT:?}" "${PKGVER:?}" "${PKGREL:?}" "${NOTE_FILE:?}"

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=arch-deps.sh
# shellcheck disable=SC1091
source "$script_dir/arch-deps.sh"

install_build_deps
pacman -S --noconfirm --needed zstd >/dev/null
prepare_builder
builder_dir "$OUT"

work="$(mktemp -d /var/tmp/umbriel-bin.XXXXXXXX)"
trap 'rm -rf "$work"' EXIT
chown builder "$work"
build="$work/build"
stage="$work/stage"
install -d -o builder -g "$(id -g builder)" "$build" "$stage"

cd "$SRC"
git checkout --quiet --detach "$COMMIT"

as_builder meson setup "$build" . \
  --buildtype=release \
  --prefix=/usr \
  --wrap-mode=nodownload \
  -Dcpp_std=c++23 \
  -Dinit=systemd
as_builder meson compile -C "$build"
as_builder env DESTDIR="$stage" meson install -C "$build" --no-rebuild

install -Dm 644 "$SRC/LICENSE" "$stage/usr/share/licenses/umbriel-input-mapping-bin/LICENSE"
install -d "$stage/usr/share/doc/umbriel-input-mapping-bin"
install -m 644 "$NOTE_FILE" "$stage/usr/share/doc/umbriel-input-mapping-bin/DOWNSTREAM.md"
chown -R builder "$stage"

test -x "$stage/usr/bin/umbriel"
test -x "$stage/usr/bin/start-umbriel"
test -f "$stage/usr/share/wayland-sessions/umbriel.desktop"
test -f "$stage/usr/share/umbriel/config.toml"
test -f "$stage/usr/lib/systemd/user/umbriel.service"
test -f "$stage/usr/share/doc/umbriel-input-mapping-bin/DOWNSTREAM.md"
libs="$(ldd "$stage/usr/bin/umbriel")"
if grep -q 'not found' <<< "$libs"; then
  printf '%s\n' "$libs" >&2
  echo 'the binary links against a library missing from the builder' >&2
  exit 1
fi

asset="umbriel-input-mapping-${PKGVER}-${PKGREL}-linux-x86_64.tar.zst"
tar -C "$stage" -cf - usr | zstd -T0 -6 -o "$OUT/$asset"
(cd "$OUT" && sha256sum "$asset" > "$asset.sha256")
(cd "$OUT" && sha256sum -c "$asset.sha256")
tar -tf "$OUT/$asset" usr/bin/umbriel >/dev/null
chown "$HOST_UID:$HOST_UID" "$OUT/$asset" "$OUT/$asset.sha256"
echo "Built $OUT/$asset"
