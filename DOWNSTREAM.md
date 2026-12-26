# Downstream maintenance

This fork carries one compositor patch on top of stable Umbriel releases:
generic screen-effect input mapping with an optional cursor transform
([noctalia-dev/umbriel#865](https://github.com/noctalia-dev/umbriel/pull/865)).
The live-uniform IPC half of that work was merged upstream as
[#907](https://github.com/noctalia-dev/umbriel/pull/907); this fork only
maintains the remaining behaviour, and packaging plus automation.

Everything here is unofficial. Upstream is
<https://github.com/noctalia-dev/umbriel>.

## Repository layout

| Ref | Contents |
| --- | --- |
| `main` | Upstream `main` plus the downstream automation, packaging and this document. No compositor changes. |
| `input-mapping` | The newest stable upstream release with the canonical downstream patch applied. Always exactly **one** commit ahead of the upstream release tag, never built from a development branch or a patch series. |
| `input-mapping-patch-vN` | Annotated tag that names that single downstream commit. `v1` is prepared against upstream `v1.1.0`. |
| `feature/*`, `backup/*`, `archive/*` | Preserved development history, including `feature/generic-effect-input-mapping`, `feature/effect-input-mapping` and the original PR branches. They are reference material, not release inputs. |

Packaging and automation never appear in the patch: a patch commit may not
touch `.github/`, `packaging/` or `downstream/`, and `release.py plan` refuses
one that does. It also refuses anything other than exactly one downstream
commit on top of the upstream release, so every release stays a single patch
on a single release commit.

### The downstream patch

The patch is one commit that:

- accepts a version 2 live-uniform snapshot with a validated projective
  `input_mapping` matrix and the optional `cursor_with_screen` flag;
- applies that mapping to pointer hit testing when the matching frame is
  presented, and restores ordinary coordinates for version 1 snapshots or when
  the feed goes away;
- can draw the software cursor before the screen effect, in which case input
  uses the original scene coordinates;
- keeps the existing IPC request shape and configuration syntax used by
  Orametra and other clients.

Provenance lives in the tagged commit message: the fork commit it was derived
from, the upstream development base it was tested on, and the release commit
it was rebased onto. `git show input-mapping-patch-v1` is the authoritative
record.

## Upstream synchronization

`.github/workflows/sync-main.yml` runs daily at 04:30 UTC and on demand. It
fetches `noctalia-dev/umbriel` `main`, rebases the fork's `main` onto it,
refuses to continue on any conflict, and pushes with an explicit
`--force-with-lease` against the exact remote commit the run observed. If
`main` already contains upstream, nothing is pushed.

Because the rebase rewrites downstream commits, pushing it needs the
repository secret `MAIN_SYNC_TOKEN`, which must be a fine-grained token with
Contents and Workflows read/write access to this repository. Workflow access is
required because downstream commits also change files under
`.github/workflows/`.

The sync applies the fork changes as one commit on upstream main. It keeps
only `sync-main.yml` and `downstream-release.yml` as workflow definitions,
even when upstream adds or edits workflows. Supporting scripts are retained.

### Resolving a synchronization conflict

1. `git fetch upstream --tags`
2. `git switch main && git rebase upstream/main`
3. Resolve conflicts, keeping only the two fork workflows. Stage the
   resolutions and run `git rebase --continue`. Check for new upstream
   workflow files and remove them before amending the single fork commit.
4. `git push --force-with-lease origin main`
5. Rerun the synchronization workflow to confirm it reports nothing to do.

## Stable downstream releases

`.github/workflows/downstream-release.yml` runs daily at 06:17 UTC, on demand,
and as a dry run for pull requests that touch `packaging/`. One run:

1. Selects the newest stable upstream tag (`vX.Y.Z` only, prereleases are
   ignored) or the tag you pass to the manual run.
2. Fetches `input-mapping-patch-v1`, refuses a patch that touches packaging or
   automation, and creates a throwaway candidate branch from the exact
   upstream release commit.
3. Cherry-picks the patch. Any conflict aborts the run before the remote
   branch is touched and names the files involved.
4. Compares the candidate tree with the published `input-mapping` branch, so an
   unchanged result does not rewrite the branch or the recorded source commit.
5. Reads the published AUR recipes and the GitHub binary release, refuses
   downgrades, and decides whether anything at all needs rebuilding.
6. Builds and tests the candidate in an Arch Linux container
   (`-Dwerror=true -Dtests=enabled`, unit and umbrielfx suites).
7. Pushes `input-mapping` only after that build and test pass, with a lease
   against the branch commit the run observed.
8. Renders the source recipe, builds it with `makepkg`, installs it, and checks
   the installed files and runtime links.
9. Builds the binary archive from the same commit, installs it into a staging
   tree, generates the binary recipe from the archive's real SHA-256, and
   validates that recipe with `makepkg` as well.
10. Creates `umbriel-input-mapping-bin-vX.Y.Z-N` with the archive, its checksum
    and `build-info.json` (upstream tag and commit, downstream commit, patch
    tag and commit, package release). Existing releases are never overwritten.
11. Publishes both AUR repositories, after verifying that each AUR repository
    still matches the state the run started from.

A run with nothing to do exits successfully without building anything.

### Manual runs

`workflow_dispatch` inputs:

- `upstream_tag`: an optional stable tag such as `v1.1.0`. Defaults to the
  newest stable upstream release.
- `pkgrel`: an optional package release number.
- `dry_run`: defaults to `true`. A manual run validates everything but pushes
  no branch, creates no GitHub release and publishes nothing to the AUR. Set it
  to `false` to publish.

Scheduled runs are never dry runs.

### Bumping `pkgrel`

Rebuilding the same upstream version with changed patches, recipes or build
options is a new package release:

1. Rerun the workflow with `pkgrel` set to one more than the published value,
   for example `2`.
2. The run refuses a same-version change at an unchanged or lower `pkgrel`, and
   refuses to downgrade. A new `pkgrel` also produces a new binary release tag,
   so the previous archive stays immutable.

### Recovering from a patch conflict

When upstream rewrites code the patch touches, the release workflow stops with
`the canonical patch no longer applies to this upstream release`. The branch
and the AUR are untouched. To recover:

1. Create a work branch at the new upstream tag.
2. Cherry-pick `input-mapping-patch-v1` and resolve the conflicts, adapting to
   the new upstream code. Do not drop conflicts silently.
3. Build it and run the tests, including the harness checks that cover the
   mapped input, live uniforms and focus/zoom behaviour.
4. Rebase the result into a single commit whose message records the new base
   and the previous patch tag.
5. Tag the new commit `input-mapping-patch-v2` and push the tag.
6. Update `PATCH_TAG` in `.github/workflows/downstream-release.yml` to the new
   tag, then rerun the release workflow.

Keep the old tag: published packages reference it.

### Runtime validation locally

`packaging/downstream/dry-run.sh` runs the same resolution, candidate, recipe
and package logic on a workstation. It clones this repository into a scratch
directory, never pushes, and needs Docker with network access.

```sh
packaging/downstream/dry-run.sh --upstream-tag v1.1.0
packaging/downstream/dry-run.sh --upstream-tag v1.1.0 --harness
```

`--harness` additionally runs the upstream headless harness checks in the Arch
container; they need a DRM render node (`/dev/dri`). The checks specific to this
patch are `effect/input_mapping`, `effect/mapped_focus_zoom` and
`effect/live_uniforms`.

## Secrets

| Secret | Purpose |
| --- | --- |
| `MAIN_SYNC_TOKEN` | Fine-grained token for rebasing and force-pushing `main`, including workflow files. Contents and Workflows read/write. |
| `AUR_SSH_PRIVATE_KEY` | Unencrypted SSH private key whose public half is registered in the AUR account and may push `umbriel-input-mapping` and `umbriel-input-mapping-bin`. |

The AUR host key is pinned in the workflow
(`SHA256:RFzBCUItH9LZS0cKB5UE6ceAYhBD5C8GeOBip8Z11+4`). The AUR key is only
present in the publication step, never in a build or test container.

## Installing the AUR packages

From the [AUR](https://aur.archlinux.org/):

```sh
paru -S umbriel-input-mapping        # builds the compositor from the pinned commit
paru -S umbriel-input-mapping-bin    # installs the prebuilt archive
```

Both packages provide `umbriel` and replace `umbriel`, `umbriel-git` and each
other; they carry their own `pkgrel` and never shadow an official package
version. Neither is an official Arch or upstream artifact.

## Retiring the patch

If the remaining behaviour lands upstream:

1. Delete the patch step from
   `.github/workflows/downstream-release.yml` (or point it at an empty series)
   once an upstream stable release contains the functionality.
2. Retag or deprecate `input-mapping-patch-vN` with a note that it is obsolete.
3. Publish a final `umbriel-input-mapping` release that simply follows
   upstream, or disown the AUR packages and tell users to migrate to `umbriel`.
4. Delete the `input-mapping` branch once no published package references it.
   Keep the development and backup branches for history.
5. Remove this document and `packaging/` from `main` in a final cleanup commit.

## Activating the automation

Nothing in this repository is active until its refs and secrets exist:

1. Push `main` (with the rebased history) to the fork.
2. Push the `input-mapping` branch and the `input-mapping-patch-v1` tag.
3. Create `MAIN_SYNC_TOKEN` and `AUR_SSH_PRIVATE_KEY`.
4. Make sure the AUR key can push both package names; the first run creates the
   AUR repositories.
5. Run the release workflow once with `dry_run: true` against the newest stable
   release, then rerun with `dry_run: false` to publish the first release.
