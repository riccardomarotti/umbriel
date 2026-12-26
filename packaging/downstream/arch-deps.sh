#!/usr/bin/env bash
# Helpers for packaging/downstream scripts that run inside archlinux:base-devel.
# The scripts are mounted read-only; every writable path is an explicit argument.

set -Eeuo pipefail

install_build_deps() {
  pacman -Syu --noconfirm --needed --disable-download-timeout >/dev/null \
    base-devel git jemalloc meson mold ninja pkgconf \
    cairo libpng lcms2 libdisplay-info libdrm libei libinput libxcb libxkbcommon \
    mesa nlohmann-json pango pixman tomlplusplus wayland wayland-protocols wlroots0.20
}

# Creates the host-uid builder and lets it install package dependencies.
prepare_builder() {
  : "${HOST_UID:?HOST_UID is required}"
  if ! id -u builder >/dev/null 2>&1; then
    useradd --uid "$HOST_UID" --create-home --shell /bin/bash builder
  fi
  printf '%s\n' 'builder ALL=(root) NOPASSWD: /usr/bin/pacman' > /etc/sudoers.d/builder
  chmod 440 /etc/sudoers.d/builder
  git config --global --add safe.directory '*'
}

# Owns a writable path for the builder, creating it when missing.
builder_dir() {
  install -d -o builder -g "$(id -g builder)" "$1"
}

# Runs a command as the builder with a stable HOME.
as_builder() {
  runuser -u builder -- env HOME=/home/builder "$@"
}
