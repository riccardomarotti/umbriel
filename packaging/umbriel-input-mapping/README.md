# umbriel-input-mapping (AUR)

Source package for the unofficial downstream Umbriel build with the
screen-effect input mapping patch.

- `PKGBUILD.in` is a template. `packaging/downstream/release.py render` fills in
  the version, the package release, the exact downstream commit and the
  provenance note.
- The source is pinned with `git+… #commit=<sha>`, so every published package
  builds one immutable commit. `pkgver` follows the upstream release and
  `pkgrel` is independent.
- The build matches the official Arch package: `-Dinit=systemd`,
  `arch-meson`, and the same installed layout. `check()` runs the upstream test
  suite, and the recipe enables `-Dtests=enabled` so that build has tests.
- `provides=('umbriel')` and `conflicts` against `umbriel`, `umbriel-git` and
  `umbriel-input-mapping-bin` make it a drop-in replacement for the official
  package.

The published AUR recipe is generated; do not edit the AUR copy by hand. See
[DOWNSTREAM.md](../../DOWNSTREAM.md).
