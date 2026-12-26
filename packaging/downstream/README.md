# Downstream release tooling

These scripts turn a stable upstream Umbriel release into the downstream
input-mapping release. Both `.github/workflows/downstream-release.yml` and
`packaging/downstream/dry-run.sh` call them, so a dry run exercises the same
code as a publishing run. See [DOWNSTREAM.md](../../DOWNSTREAM.md) for the
maintenance workflow.

## Scripts

| Path | Runs on | Purpose |
| --- | --- | --- |
| `release.py plan` | host | Select the upstream tag, resolve `PATCH_TAG`, build the candidate, read AUR and GitHub state, refuse downgrades and same-version changes without a `pkgrel` bump, write `plan.json`. |
| `release.py render` | host | Render the source or binary `PKGBUILD` from `packaging/*/PKGBUILD.in`. |
| `release.py aur-publish` | host | Clone an AUR repository, detect concurrent modification, refuse a same-version change, commit and push. |
| `build-candidate.sh` | `archlinux:base-devel` | Configure with `-Dwerror=true -Dtests=enabled`, compile and run the unit and umbrielfx suites. |
| `run-harness.sh` | `archlinux:base-devel` | Run the upstream headless harness checks; needs a DRM render node. |
| `build-binary.sh` | `archlinux:base-devel` | Install into a staging tree and pack the `-bin` archive with its SHA-256. |
| `check-package.sh` | `archlinux:base-devel` | Regenerate `.SRCINFO`, `makepkg --verifysource`, build, install and verify a rendered recipe. |
| `dry-run.sh` | host | Run all of the above without publishing. |
| `arch-deps.sh` | container | Shared package installation and builder-user helpers. |

## Plan decisions

`plan.json` records the upstream tag and commit, the patch tag and commit, the
candidate and published downstream commits, the package version and release,
and whether the branch, the source AUR package, the binary release or the
binary AUR package need work. `nothing_to_do` skips the whole run; a binary
release that already exists is downloaded and re-verified rather than rebuilt,
so a failed AUR publication can be retried without replacing a validated
artifact.

## Container contract

Every container script takes explicit environment variables and writes only
into directories it is given. Builds run as a `builder` user whose uid matches
the host, so the workflow can keep working with the files afterwards. The AUR
SSH key is never mounted into a container.
