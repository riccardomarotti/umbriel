# umbriel-input-mapping-bin (AUR)

Binary package for the unofficial downstream Umbriel build with the
screen-effect input mapping patch. It installs a prebuilt Arch Linux archive
and compiles nothing.

- `PKGBUILD.in` is a template. `packaging/downstream/release.py render` fills in
  the version, the package release and the real SHA-256 of the published
  archive. There is no placeholder checksum anywhere in the repository: the
  workflow renders the recipe only after it has the archive in hand.
- The archive is published immutably as
  `umbriel-input-mapping-bin-v<version>-<pkgrel>` on GitHub Releases with its
  checksum and `build-info.json`. The recipe downloads that exact URL.
- `build-arch.sh` and the other container scripts live in
  `packaging/downstream/`; this directory only holds the recipe template.

See [DOWNSTREAM.md](../../DOWNSTREAM.md) for the release and AUR workflow.
