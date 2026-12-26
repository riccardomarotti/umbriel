#!/usr/bin/env bash
# Local dry run of .github/workflows/downstream-release.yml.
#
# Resolves the newest stable upstream release, applies the canonical patch,
# builds and tests the candidate in an Arch Linux container, renders both AUR
# recipes, builds and validates the binary archive and both packages, and then
# stops. Nothing is pushed, released, or published.
#
# Usage:
#   packaging/downstream/dry-run.sh [--upstream-tag vX.Y.Z] [--pkgrel N] [--harness] [--work DIR]
#
# DOCKER is used for the Arch Linux containers; the harness checks need a DRM
# render node and are opt-in with --harness.
set -Eeuo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
arch_image="${ARCH_IMAGE:-archlinux:base-devel}"
upstream_tag=""
pkgrel=""
harness=no
work="${WORK:-$(mktemp -d /var/tmp/umbriel-dry-run.XXXXXXXX)}"

while (($# > 0)); do
  case "$1" in
    --upstream-tag) upstream_tag="$2"; shift 2 ;;
    --pkgrel) pkgrel="$2"; shift 2 ;;
    --harness) harness=yes; shift ;;
    --work) work="$2"; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

mkdir -p "$work"
clone="$work/repo"
if [[ ! -d "$clone/.git" ]]; then
  # Clone the downstream main branch explicitly: the developer's checkout may
  # have any branch checked out.
  git clone --quiet --no-hardlinks --branch main "$repo_root" "$clone"
fi
# A previous run leaves the clone on its candidate branch.
git -C "$clone" fetch --quiet origin main
git -C "$clone" checkout --quiet --force -B main FETCH_HEAD

plan_args=(
  plan
  --repo "$clone"
  --work-dir "$work"
  --branch input-mapping
  --patch-tag input-mapping-patch-v1
  --upstream-repo noctalia-dev/umbriel
  --github-repo riccardomarotti/umbriel
  --source-package umbriel-input-mapping
  --bin-package umbriel-input-mapping-bin
  --dry-run
)
[[ -n "$upstream_tag" ]] && plan_args+=(--upstream-tag "$upstream_tag")
[[ -n "$pkgrel" ]] && plan_args+=(--pkgrel "$pkgrel")

python3 "$repo_root/packaging/downstream/release.py" "${plan_args[@]}"

state="$work/plan.json"
read_state() {
  python3 -c 'import json,sys; state=json.load(open(sys.argv[1])); print(state[sys.argv[2]])' "$state" "$1"
}

if [[ "$(read_state nothing_to_do)" == "True" ]]; then
  echo
  echo "Nothing to do: $(read_state pkgver)-$(read_state pkgrel) is already published with this patch."
  exit 0
fi

candidate="$(read_state candidate_sha)"
pkgver="$(read_state pkgver)"
release_pkgrel="$(read_state pkgrel)"

echo
echo "==> Building and testing the candidate in Arch Linux"
docker run --rm --shm-size=2g \
  --volume "$clone:$clone" \
  --volume "$work:$work" \
  --volume "$repo_root/packaging/downstream:/downstream:ro" \
  --env SRC="$clone" \
  --env BUILD="$work/candidate-build" \
  --env COMMIT="$candidate" \
  --env HOST_UID="$(id -u)" \
  "$arch_image" bash /downstream/build-candidate.sh

if [[ "$harness" == yes ]]; then
  echo
  echo "==> Running the headless harness checks"
  docker_args=(--shm-size=2g)
  if [[ -e /dev/dri ]]; then
    docker_args+=(--device /dev/dri:/dev/dri)
  fi
  docker run --rm "${docker_args[@]}" \
    --volume "$clone:$clone" \
    --volume "$work:$work" \
    --volume "$repo_root/packaging/downstream:/downstream:ro" \
    --env SRC="$clone" \
    --env BUILD="$work/harness-build" \
    --env COMMIT="$candidate" \
    --env HOST_UID="$(id -u)" \
    "$arch_image" bash /downstream/run-harness.sh
fi

echo
echo "==> Validating the source package"
mkdir -p "$work/source-aur" "$work/source-aur-dry"
python3 "$repo_root/packaging/downstream/release.py" render \
  --templates "$work/templates.json" --state "$state" --package source --out "$work/source-aur"
git clone --quiet --bare "$clone" "$work/mirror.git"
python3 "$repo_root/packaging/downstream/release.py" render \
  --templates "$work/templates.json" --state "$state" --package source \
  --out "$work/source-aur-dry" --source-url "file://$work/mirror.git"
docker run --rm --shm-size=2g \
  --volume "$work:$work" \
  --volume "$repo_root/packaging/downstream:/downstream:ro" \
  --env PKG_DIR="$work/source-aur-dry" \
  --env KIND=source \
  --env HOST_UID="$(id -u)" \
  "$arch_image" bash /downstream/check-package.sh

echo
echo "==> Building the binary archive"
mkdir -p "$work/artifacts"
docker run --rm --shm-size=2g \
  --volume "$clone:$clone" \
  --volume "$work:$work" \
  --volume "$repo_root/packaging/downstream:/downstream:ro" \
  --env SRC="$clone" \
  --env OUT="$work/artifacts" \
  --env COMMIT="$candidate" \
  --env PKGVER="$pkgver" \
  --env PKGREL="$release_pkgrel" \
  --env NOTE_FILE="$work/source-aur/DOWNSTREAM.md" \
  --env HOST_UID="$(id -u)" \
  "$arch_image" bash /downstream/build-binary.sh

echo
echo "==> Validating the binary package"
asset="$(read_state asset)"
sha256="$(sha256sum "$work/artifacts/$asset" | awk '{print $1}')"
mkdir -p "$work/bin-aur"
python3 "$repo_root/packaging/downstream/release.py" render \
  --templates "$work/templates.json" --state "$state" --package bin \
  --out "$work/bin-aur" --checksum "$sha256"
docker run --rm --shm-size=2g \
  --volume "$work:$work" \
  --volume "$repo_root/packaging/downstream:/downstream:ro" \
  --env PKG_DIR="$work/bin-aur" \
  --env KIND=bin \
  --env SRCDEST="$work/artifacts" \
  --env HOST_UID="$(id -u)" \
  "$arch_image" bash /downstream/check-package.sh

echo
echo "==> Dry run complete; nothing was published."
echo "    Work directory: $work"
echo "    Recipes:        $work/source-aur/PKGBUILD, $work/bin-aur/PKGBUILD"
echo "    Archive:        $work/artifacts/$asset ($sha256)"
