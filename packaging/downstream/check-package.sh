#!/usr/bin/env bash
# Validates a rendered AUR recipe end to end inside archlinux:base-devel:
# regenerates .SRCINFO, verifies the sources, builds the package with makepkg,
# installs it, and checks the installed files and runtime links.
#
# Environment:
#   PKG_DIR  directory that holds the PKGBUILD (writable; becomes the build dir)
#   HOST_UID uid that owns the recipe on the host
#   KIND     "source" or "bin"
#   SRCDEST  optional directory holding already downloaded sources
#
# Prints the generated .SRCINFO to stdout's sibling file PKG_DIR/.SRCINFO, so
# the caller can publish exactly the validated metadata.
set -Eeuo pipefail

: "${PKG_DIR:?}" "${KIND:?}"

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=arch-deps.sh
# shellcheck disable=SC1091
source "$script_dir/arch-deps.sh"

case "$KIND" in
  source) package=umbriel-input-mapping ;;
  bin) package=umbriel-input-mapping-bin ;;
  *) echo "KIND must be source or bin" >&2; exit 2 ;;
esac

install_build_deps
pacman -S --noconfirm --needed devtools >/dev/null
prepare_builder
chown -R builder "$PKG_DIR"
cd "$PKG_DIR"

srcenv=()
if [[ -n ${SRCDEST:-} ]]; then
  install -d -o builder -g "$(id -g builder)" "$SRCDEST"
  srcenv=(env "SRCDEST=$SRCDEST")
fi

as_builder "${srcenv[@]}" makepkg --printsrcinfo > .SRCINFO
grep -qx "pkgbase = $package" .SRCINFO
grep -qx "pkgname = $package" .SRCINFO

# Verify the declared sources before compiling: a placeholder or mismatched
# checksum, or a source commit that is not fetchable, fails here.
as_builder "${srcenv[@]}" makepkg --verifysource --noconfirm

as_builder "${srcenv[@]}" makepkg --syncdeps --noconfirm --cleanbuild

# makepkg may also emit a separate debug package.
mapfile -t packages < <(find "$PKG_DIR" -maxdepth 1 -type f \
  -name "$package-*.pkg.tar.*" ! -name "$package-debug-*.pkg.tar.*" ! -name '*.sig')
if (( ${#packages[@]} != 1 )); then
  printf 'expected exactly one built package, found %s\n' "${#packages[@]}" >&2
  exit 1
fi

# The Arch container excludes usr/share/doc/* by default. Override only
# that exclusion for the local install and its integrity check.
pacman_conf="$(mktemp)"
trap 'rm -f "$pacman_conf"' EXIT
cp /etc/pacman.conf "$pacman_conf"
printf '\n[options]\nNoExtract = !usr/share/doc !usr/share/doc/*\n' >> "$pacman_conf"
pacman --config "$pacman_conf" -U --noconfirm "${packages[0]}"
pacman --config "$pacman_conf" -Qkk "$package"
pacman -Q "$package"

test -x "/usr/bin/umbriel"
test -x "/usr/bin/start-umbriel"
test -f "/usr/share/wayland-sessions/umbriel.desktop"
test -f "/usr/share/umbriel/config.toml"
test -d "/usr/share/umbriel/effects"
test -f "/usr/lib/systemd/user/umbriel.service"
test -f "/usr/lib/systemd/user/umbriel-session.target"
test -f "/usr/share/doc/$package/DOWNSTREAM.md"
test -f "/usr/share/licenses/$package/LICENSE"
grep -q "unofficial downstream build" "/usr/share/doc/$package/DOWNSTREAM.md"

/usr/bin/umbriel --version
/usr/bin/umbriel config schema > /dev/null

libs="$(ldd /usr/bin/umbriel)"
if grep -q 'not found' <<< "$libs"; then
  printf '%s\n' "$libs" >&2
  echo 'the installed compositor links against a missing library' >&2
  exit 1
fi

echo "Validated $package $(pacman -Q "$package")"
