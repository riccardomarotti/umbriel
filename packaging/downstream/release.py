#!/usr/bin/env python3
"""Downstream release tooling for the Umbriel input-mapping fork.

The workflow in .github/workflows/downstream-release.yml and the local
dry-run driver in packaging/downstream/dry-run.sh call the same subcommands,
so a dry run exercises the real resolution, candidate and recipe logic.

Subcommands:

  plan         Resolve the upstream release and patch tag, build a temporary
               candidate, read the published AUR and GitHub state and decide
               what a release run must do. Writes plan.json.
  render       Write the PKGBUILD for the source or the binary package.
  aur-publish  Clone an AUR repository, refuse concurrent modification and a
               same-version change without a pkgrel bump, then commit and push
               (or only validate with --dry-run).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

STABLE_TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
AUR_BASE = "https://aur.archlinux.org"
GITHUB_API = "https://api.github.com"


class Failure(Exception):
    """A condition that must stop the release run."""


def log(message: str) -> None:
    print(message, flush=True)


def run(args: list[str], cwd: Path | None = None, check: bool = True, capture: bool = True) -> str:
    result = subprocess.run(
        args,
        cwd=cwd,
        check=False,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise Failure(f"{' '.join(args)} failed: {detail}")
    return (result.stdout or "").strip()


def git(repo: Path, *args: str, check: bool = True) -> str:
    return run(["git", "-C", str(repo), *args], check=check)


def git_raw(repo: Path, *args: str, check: bool = True) -> str:
    """Like git(), but keeps the exact bytes git printed."""
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=False,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if check and result.returncode != 0:
        raise Failure(f"git {' '.join(args)} failed: {(result.stderr or '').strip()}")
    return result.stdout


def version_tuple(version: str) -> tuple[int, int, int]:
    parts = version.split(".")
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        raise Failure(f"unexpected version: {version}")
    return (int(parts[0]), int(parts[1]), int(parts[2]))


def http_get(url: str, token: str | None, missing_ok: bool = False, attempts: int = 3) -> str | None:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "umbriel-downstream-release",
            "Accept": "application/vnd.github+json" if token else "*/*",
            **({"Authorization": f"Bearer {token}"} if token else {}),
        },
    )
    last_error = ""
    for attempt in range(attempts):
        if attempt:
            time.sleep(2**attempt)
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as error:
            if missing_ok and error.code == 404:
                return None
            last_error = f"HTTP {error.code}"
            if error.code < 500:
                break
        except urllib.error.URLError as error:
            last_error = str(error.reason)
    raise Failure(f"GET {url} failed: {last_error}")


# --------------------------------------------------------------------------- #
# Recipe rendering
# --------------------------------------------------------------------------- #


def load_templates(repo: Path, revision: str) -> dict[str, str]:
    """Read both recipes from the run's starting commit.

    plan switches the checkout to the upstream release tree, which has no
    downstream packaging, so the templates must be taken from the commit the
    run started on (normally main).
    """
    templates = {}
    for key, package in (("source", "umbriel-input-mapping"), ("bin", "umbriel-input-mapping-bin")):
        path = f"packaging/{package}/PKGBUILD.in"
        text = git_raw(repo, "show", f"{revision}:{path}", check=False)
        if not text:
            raise Failure(f"{path} is missing from {revision}; run plan from a checkout of main")
        templates[key] = text
    return templates


def downstream_note(state: dict[str, object]) -> str:
    return f"""\
# Unofficial downstream build

This package is an unofficial downstream build of Umbriel. It is not built,
reviewed, or published by the Umbriel maintainers.

- Upstream release: {state["upstream_tag"]} ({state["upstream_sha"]})
- Downstream commit: {state["published_downstream_sha"]}
- Downstream patch: {state["patch_tag"]} ({state["patch_sha"]})
- Patch provenance: see the tagged patch commit in
  https://github.com/riccardomarotti/umbriel

The only downstream change is the screen-effect input mapping documented at
https://github.com/riccardomarotti/umbriel/blob/main/DOWNSTREAM.md
Report packaging problems to the fork, and upstream bugs to
https://github.com/noctalia-dev/umbriel.
"""


def render_source_recipe(templates: dict[str, str], state: dict[str, object], source_url: str | None) -> str:
    template = templates["source"]
    values = {
        "PKGVER": str(state["pkgver"]),
        "PKGREL": str(state["pkgrel"]),
        "COMMIT": str(state["published_downstream_sha"]),
        "UPSTREAM_TAG": str(state["upstream_tag"]),
        "UPSTREAM_COMMIT": str(state["upstream_sha"]),
        "PATCH_TAG": str(state["patch_tag"]),
        "PATCH_COMMIT": str(state["patch_sha"]),
        "SOURCE_URL": source_url or "https://github.com/riccardomarotti/umbriel.git",
        "PACKAGE_NAME": "umbriel-input-mapping",
        "DOWNSTREAM_NOTE": downstream_note(state),
    }
    return substitute(template, values)


def render_bin_recipe(templates: dict[str, str], state: dict[str, object], sha256: str) -> str:
    if not SHA256_RE.match(sha256):
        raise Failure(f"refusing to render a binary recipe with checksum {sha256!r}")
    template = templates["bin"]
    values = {
        "PKGVER": str(state["pkgver"]),
        "PKGREL": str(state["pkgrel"]),
        "SHA256": sha256,
        "COMMIT": str(state["published_downstream_sha"]),
        "UPSTREAM_TAG": str(state["upstream_tag"]),
        "UPSTREAM_COMMIT": str(state["upstream_sha"]),
        "PATCH_TAG": str(state["patch_tag"]),
        "PATCH_COMMIT": str(state["patch_sha"]),
        "PACKAGE_NAME": "umbriel-input-mapping-bin",
        "DOWNSTREAM_NOTE": downstream_note(state),
    }
    return substitute(template, values)


def substitute(template: str, values: dict[str, str]) -> str:
    for key, value in values.items():
        template = template.replace(f"@{key}@", value)
    leftover = re.search(r"@[A-Z0-9_]+@", template)
    if leftover:
        raise Failure(f"unresolved template token {leftover.group(0)}")
    return template


# --------------------------------------------------------------------------- #
# Published state
# --------------------------------------------------------------------------- #


def aur_recipe(package: str, token: str | None = None) -> str | None:
    return http_get(f"{AUR_BASE}/cgit/aur.git/plain/PKGBUILD?h={package}", token, missing_ok=True)


def aur_fields(pkgbuild: str | None) -> dict[str, object] | None:
    if pkgbuild is None:
        return None

    def assignment(name: str) -> str | None:
        match = re.search(rf"^{name}=(['\"]?)([^'\"\n]*)\1$", pkgbuild, re.MULTILINE)
        return match.group(2) if match else None

    pkgver = assignment("pkgver")
    pkgrel = assignment("pkgrel")
    if pkgver is None or pkgrel is None:
        raise Failure("published AUR PKGBUILD has no pkgver/pkgrel")
    checksum = None
    block = re.search(r"^sha256sums=\((.*?)\)$", pkgbuild, re.MULTILINE | re.DOTALL)
    if block:
        found = re.findall(r"['\"]([^'\"]+)['\"]", block.group(1))
        if found and SHA256_RE.match(found[0]):
            checksum = found[0]
    return {
        "pkgver": pkgver,
        "pkgrel": int(pkgrel),
        "sha256": checksum,
        "text": pkgbuild,
        "sha256_of_text": hashlib.sha256(pkgbuild.encode()).hexdigest(),
    }


def bin_release_tag(pkgver: str, pkgrel: int) -> str:
    return f"umbriel-input-mapping-bin-v{pkgver}-{pkgrel}"


def bin_asset_name(pkgver: str, pkgrel: int) -> str:
    return f"umbriel-input-mapping-{pkgver}-{pkgrel}-linux-x86_64.tar.zst"


def github_release(slug: str, tag: str, token: str | None) -> dict[str, object] | None:
    body = http_get(f"{GITHUB_API}/repos/{slug}/releases/tags/{tag}", token, missing_ok=True)
    if body is None:
        return None
    return json.loads(body)


def published_checksum(release: dict[str, object] | None, asset: str, token: str | None) -> str | None:
    if release is None:
        return None
    for item in release.get("assets", []):  # type: ignore[union-attr]
        if item.get("name") == f"{asset}.sha256":
            text = http_get(item["browser_download_url"], token, missing_ok=True)
            if not text:
                return None
            first = text.split()[0] if text.split() else ""
            if SHA256_RE.match(first):
                return first
    return None


# --------------------------------------------------------------------------- #
# plan
# --------------------------------------------------------------------------- #


def stable_tags(repo: Path) -> list[tuple[tuple[int, int, int], str]]:
    tags = git(repo, "tag", "--list", "v*").splitlines()
    stable = []
    for tag in tags:
        match = STABLE_TAG.match(tag)
        if match:
            stable.append(((int(match.group(1)), int(match.group(2)), int(match.group(3))), tag))
    return sorted(stable)


def select_upstream_tag(repo: Path, requested: str | None) -> str:
    if requested:
        if not STABLE_TAG.match(requested):
            raise Failure(f"requested tag is not a stable vX.Y.Z release: {requested}")
        if git(repo, "rev-parse", "--verify", "--quiet", f"refs/tags/{requested}^{{commit}}", check=False) == "":
            raise Failure(f"requested tag does not exist upstream: {requested}")
        return requested
    tags = stable_tags(repo)
    if not tags:
        raise Failure("no stable upstream vX.Y.Z tag found")
    return tags[-1][1]


def fetch_upstream(repo: Path, slug: str) -> None:
    remotes = git(repo, "remote").splitlines()
    if "upstream" not in remotes:
        git(repo, "remote", "add", "upstream", f"https://github.com/{slug}.git")
    else:
        git(repo, "remote", "set-url", "upstream", f"https://github.com/{slug}.git")
    git(repo, "fetch", "--force", "--tags", "upstream", "+refs/tags/*:refs/tags/*")


def resolve_patch(repo: Path, patch_tag: str) -> tuple[str, str]:
    # Always take the published tag: the local ref may be stale or tampered with.
    git(repo, "fetch", "--force", "origin", f"refs/tags/{patch_tag}:refs/tags/{patch_tag}")
    patch_sha = git(repo, "rev-parse", f"{patch_tag}^{{commit}}")
    if not SHA_RE.match(patch_sha):
        raise Failure(f"{patch_tag} does not resolve to a commit")
    parents = git(repo, "rev-list", "--parents", "-n", "1", patch_sha).split()
    if len(parents) != 2:
        raise Failure(f"{patch_tag} must point at a single patch commit, not a merge")
    # The downstream branch must stay exactly one commit ahead of the upstream
    # release, so the canonical patch is one commit, not a series.
    if git(repo, "rev-list", "--count", f"{patch_sha}^..{patch_sha}") != "1":
        raise Failure(f"{patch_tag} must be a single commit")
    changed = [line for line in git(repo, "show", "--name-only", "--format=", patch_sha).splitlines() if line]
    forbidden = [path for path in changed if path.startswith((".github/", "packaging/", "downstream/"))]
    if forbidden:
        raise Failure(f"{patch_tag} must not touch packaging or automation files: {', '.join(forbidden)}")
    return patch_sha, parents[1]


def create_candidate(repo: Path, upstream_sha: str, patch_sha: str, branch_name: str) -> str:
    git(repo, "switch", "--detach", upstream_sha)
    git(repo, "switch", "-C", branch_name)
    result = subprocess.run(
        [
            "git", "-C", str(repo),
            "-c", "user.name=github-actions[bot]",
            "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
            "cherry-pick", patch_sha,
        ],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    if result.returncode != 0:
        conflicts = [
            line
            for line in git(repo, "diff", "--name-only", "--diff-filter=U", check=False).splitlines()
            if line
        ]
        git(repo, "cherry-pick", "--abort", check=False)
        if not conflicts:
            raise Failure(f"git cherry-pick failed: {(result.stdout or '').strip()}")
        detail = ", ".join(conflicts)
        raise Failure(
            "the canonical patch no longer applies to this upstream release; "
            f"rebase it and publish a new patch tag (conflicts: {detail})"
        )
    return git(repo, "rev-parse", "HEAD")


def tree(repo: Path, revision: str) -> str:
    return git(repo, "rev-parse", f"{revision}^{{tree}}")


def plan(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    work = Path(args.work_dir).resolve()
    work.mkdir(parents=True, exist_ok=True)
    token = os.environ.get("GITHUB_TOKEN") or None

    fetch_upstream(repo, args.upstream_repo)
    upstream_tag = select_upstream_tag(repo, args.upstream_tag)
    upstream_sha = git(repo, "rev-parse", f"{upstream_tag}^{{commit}}")
    pkgver = upstream_tag[1:]
    version_tuple(pkgver)

    # Read the recipes now: creating the candidate switches the checkout to the
    # upstream release tree, which does not contain the downstream packaging.
    templates = load_templates(repo, git(repo, "rev-parse", "HEAD"))
    (work / "templates.json").write_text(json.dumps(templates) + "\n")

    patch_sha, patch_base = resolve_patch(repo, args.patch_tag)
    log(f"Upstream {upstream_tag} ({upstream_sha}); patch {args.patch_tag} ({patch_sha}).")

    # Published downstream branch.
    current_branch_sha = ""
    fetched = git(
        repo, "ls-remote", "origin", f"refs/heads/{args.branch}", check=False
    )
    if fetched:
        current_branch_sha = fetched.split()[0]
        git(repo, "fetch", "--force", "origin", f"refs/heads/{args.branch}:refs/remotes/origin/{args.branch}")
    elif git(repo, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{args.branch}", check=False):
        git(repo, "update-ref", "-d", f"refs/remotes/origin/{args.branch}")

    candidate_sha = create_candidate(repo, upstream_sha, patch_sha, "downstream-candidate")
    ahead = git(repo, "rev-list", "--count", f"{upstream_sha}..{candidate_sha}")
    if ahead != "1":
        raise Failure(f"the downstream branch must be exactly one commit ahead of {upstream_tag}, found {ahead}")
    branch_needs_update = True
    published_downstream_sha = candidate_sha
    if current_branch_sha and tree(repo, current_branch_sha) == tree(repo, candidate_sha):
        branch_needs_update = False
        # Keep the published commit: recreated candidate commits must not move a
        # package's recorded source commit without a content change.
        published_downstream_sha = current_branch_sha
    log(f"Candidate {candidate_sha}; published downstream {published_downstream_sha}.")

    # Published AUR state.
    source_pkgbuild = aur_recipe(args.source_package, token)
    bin_pkgbuild = aur_recipe(args.bin_package, token)
    source_aur = aur_fields(source_pkgbuild)
    bin_aur = aur_fields(bin_pkgbuild)

    # Released binary state for the desired version.
    requested_rel = args.pkgrel
    if requested_rel is not None:
        if not re.fullmatch(r"[1-9][0-9]*", str(requested_rel)):
            raise Failure(f"pkgrel must be a positive integer: {requested_rel}")
        requested_rel = int(requested_rel)

    def pick_pkgrel() -> int:
        if source_aur is None:
            return requested_rel or 1
        current = version_tuple(str(source_aur["pkgver"]))
        desired = version_tuple(pkgver)
        if desired < current:
            raise Failure(f"refusing to downgrade {source_aur['pkgver']}-{source_aur['pkgrel']} to {pkgver}")
        if desired > current:
            return requested_rel or 1
        if requested_rel is not None:
            return requested_rel
        return int(source_aur["pkgrel"])

    pkgrel = pick_pkgrel()
    if source_aur is not None:
        current = (version_tuple(str(source_aur["pkgver"])), int(source_aur["pkgrel"]))
        desired = (version_tuple(pkgver), pkgrel)
        if desired < current:
            raise Failure(f"refusing to downgrade {current[0]}-{current[1]} to {pkgver}-{pkgrel}")

    release_tag = bin_release_tag(pkgver, pkgrel)
    asset = bin_asset_name(pkgver, pkgrel)
    release = github_release(args.github_repo, release_tag, token)
    release_sha256 = published_checksum(release, asset, token)
    bin_release_exists = release is not None

    state: dict[str, object] = {
        "upstream_tag": upstream_tag,
        "upstream_sha": upstream_sha,
        "patch_tag": args.patch_tag,
        "patch_sha": patch_sha,
        "patch_base": patch_base,
        "pkgver": pkgver,
        "pkgrel": pkgrel,
        "candidate_sha": candidate_sha,
        "current_branch_sha": current_branch_sha,
        "published_downstream_sha": published_downstream_sha,
        "branch_needs_update": branch_needs_update,
        "release_tag": release_tag,
        "asset": asset,
        "bin_release_exists": bin_release_exists,
        "bin_release_sha256": release_sha256,
        "source_aur_pkgver": source_aur["pkgver"] if source_aur else None,
        "source_aur_pkgrel": source_aur["pkgrel"] if source_aur else None,
        "source_aur_text_sha256": source_aur["sha256_of_text"] if source_aur else None,
        "bin_aur_pkgver": bin_aur["pkgver"] if bin_aur else None,
        "bin_aur_pkgrel": bin_aur["pkgrel"] if bin_aur else None,
        "bin_aur_sha256": bin_aur["sha256"] if bin_aur else None,
        "bin_aur_text_sha256": bin_aur["sha256_of_text"] if bin_aur else None,
        "branch": args.branch,
    }

    # Compare the recipes we would publish with the published AUR files. A
    # binary recipe can only be rendered once the archive checksum is known.
    state["source_recipe"] = render_source_recipe(templates, state, args.source_url)
    if release_sha256:
        state["bin_recipe"] = render_bin_recipe(templates, state, release_sha256)
        state["bin_recipe_pending"] = False
    else:
        state["bin_recipe"] = None
        state["bin_recipe_pending"] = True

    source_aur_matches = source_aur is not None and source_aur["text"] == state["source_recipe"]
    bin_aur_matches = (
        bin_aur is not None
        and state["bin_recipe"] is not None
        and bin_aur["text"] == state["bin_recipe"]
    )

    # A same-version run that changes anything needs a higher pkgrel: the AUR
    # file text covers the recorded commit and the packaging itself.
    if source_aur is not None and version_tuple(str(source_aur["pkgver"])) == version_tuple(pkgver):
        content_differs = branch_needs_update or not source_aur_matches or not bin_aur_matches
        if content_differs and pkgrel <= int(source_aur["pkgrel"]):
            raise Failure(
                f"upstream {pkgver} is already published at pkgrel {source_aur['pkgrel']} with different content; "
                f"pass pkgrel {int(source_aur['pkgrel']) + 1} or higher"
            )

    nothing_to_do = (
        not branch_needs_update
        and source_aur_matches
        and bin_aur_matches
        and bin_release_exists
    )

    state.update(
        {
            "source_aur_matches": source_aur_matches,
            "bin_aur_matches": bin_aur_matches,
            "nothing_to_do": nothing_to_do,
            "needs_validation": not nothing_to_do,
            "build_binary": not bin_release_exists and not nothing_to_do,
            "download_binary": bin_release_exists and not nothing_to_do and not bin_aur_matches,
            "publish_source_aur": not source_aur_matches and not nothing_to_do,
            "publish_bin_aur": not bin_aur_matches and not nothing_to_do,
            "dry_run": bool(args.dry_run),
        }
    )

    state_path = work / "plan.json"
    state_path.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")
    write_github_output(state)

    log("")
    log(f"  upstream release : {upstream_tag} ({upstream_sha})")
    log(f"  downstream patch : {args.patch_tag} ({patch_sha}), based on {patch_base}")
    log(f"  candidate        : {candidate_sha}")
    log(f"  published commit : {published_downstream_sha}")
    log(f"  package version  : {pkgver}-{pkgrel}")
    log(f"  branch update    : {branch_needs_update}")
    log(f"  source AUR       : {'current' if source_aur_matches else 'update needed'}")
    log(f"  binary release   : {'exists' if bin_release_exists else 'missing'}")
    log(f"  binary AUR       : {'current' if bin_aur_matches else 'update needed'}")
    log(f"  nothing to do    : {nothing_to_do}")
    log(f"  state            : {state_path}")
    return 0


def write_github_output(state: dict[str, object]) -> None:
    target = os.environ.get("GITHUB_OUTPUT")
    if not target:
        return
    lines = []
    for key, value in state.items():
        if key in {"source_recipe", "bin_recipe"}:
            continue
        if isinstance(value, bool):
            lines.append(f"{key}={'true' if value else 'false'}")
        elif value is not None:
            lines.append(f"{key}={value}")
    with open(target, "a", encoding="utf-8") as output:
        output.write("\n".join(lines) + "\n")


# --------------------------------------------------------------------------- #
# render
# --------------------------------------------------------------------------- #


def render(args: argparse.Namespace) -> int:
    templates = json.loads(Path(args.templates).read_text())
    state = json.loads(Path(args.state).read_text())
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if args.package == "source":
        text = render_source_recipe(templates, state, args.source_url)
        # The binary archive installs the same notice as the source package.
        (out / "DOWNSTREAM.md").write_text(downstream_note(state))
    else:
        checksum = args.checksum or state.get("bin_release_sha256")
        if not checksum:
            raise Failure("the binary recipe needs the archive checksum")
        text = render_bin_recipe(templates, state, str(checksum))
    (out / "PKGBUILD").write_text(text)
    log(f"Rendered {args.package} PKGBUILD for {state['pkgver']}-{state['pkgrel']} in {out}.")
    return 0


# --------------------------------------------------------------------------- #
# aur-publish
# --------------------------------------------------------------------------- #


def aur_publish(args: argparse.Namespace) -> int:
    state = json.loads(Path(args.state).read_text())
    recipe = Path(args.recipe).resolve() / "PKGBUILD"
    new_text = recipe.read_text()
    package = args.package
    aur_dir = Path(args.aur_dir).resolve()
    text_key = "source_aur_text_sha256" if package == "source" else "bin_aur_text_sha256"
    expected_text_sha = state.get(text_key)

    if aur_dir.exists():
        shutil.rmtree(aur_dir)
    clone = subprocess.run(
        ["git", "clone", "--quiet", args.aur_url, str(aur_dir)],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    empty = clone.returncode != 0
    if empty:
        log(f"{package}: AUR repository is empty or missing; starting a new package.")
        aur_dir.mkdir(parents=True, exist_ok=True)
        git(aur_dir, "init", "--quiet")
        git(aur_dir, "symbolic-ref", "HEAD", "refs/heads/master")
        git(aur_dir, "remote", "add", "origin", args.aur_url)
    else:
        git(aur_dir, "symbolic-ref", "HEAD", "refs/heads/master")

    current_pkgbuild = aur_dir / "PKGBUILD"
    if current_pkgbuild.exists():
        current_text = current_pkgbuild.read_text()
        current_sha = hashlib.sha256(current_text.encode()).hexdigest()
        if expected_text_sha and current_sha != expected_text_sha:
            raise Failure(
                f"{package}: the AUR package changed while this run was building; "
                "refusing to overwrite the new content"
            )
        if current_text == new_text:
            log(f"{package}: AUR package is already current.")
            return 0
        if not args.dry_run:
            old = aur_fields(current_text)
            new = aur_fields(new_text)
            assert old is not None and new is not None
            old_version = (version_tuple(str(old["pkgver"])), int(old["pkgrel"]))
            new_version = (version_tuple(str(new["pkgver"])), int(new["pkgrel"]))
            if new_version == old_version:
                raise Failure(
                    f"{package}: refusing to change {new['pkgver']}-{new['pkgrel']} without a pkgrel bump"
                )
            if new_version < old_version:
                raise Failure(
                    f"{package}: refusing to downgrade {old['pkgver']}-{old['pkgrel']} to {new['pkgver']}-{new['pkgrel']}"
                )
    else:
        log(f"{package}: creating the initial AUR package.")

    shutil.copyfile(recipe, current_pkgbuild)
    srcinfo = Path(args.srcinfo).resolve()
    shutil.copyfile(srcinfo, aur_dir / ".SRCINFO")
    git(aur_dir, "add", "PKGBUILD", ".SRCINFO")
    diff_check = subprocess.run(
        ["git", "-C", str(aur_dir), "diff", "--cached", "--check"],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    if diff_check.returncode != 0:
        raise Failure(f"{package}: AUR changes contain whitespace errors:\n{diff_check.stdout}")

    summary = git(aur_dir, "diff", "--cached", "--stat", check=False)
    if args.dry_run:
        log(f"{package}: dry run; would publish:\n{summary}")
        return 0

    version = state["pkgver"]
    rel = state["pkgrel"]
    git(
        aur_dir,
        "-c",
        "user.name=github-actions[bot]",
        "-c",
        "user.email=41898282+github-actions[bot]@users.noreply.github.com",
        "commit",
        "--quiet",
        "-m",
        f"Update to Umbriel {version}-{rel} (input mapping)",
    )
    # An explicit ordinary push: a rejected non-fast-forward means someone else
    # published between the clone and now, and the run must fail rather than
    # overwrite their commit.
    git(aur_dir, "push", "origin", "HEAD:master")
    log(f"{package}: published {version}-{rel} to the AUR.")
    return 0


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    plan_parser = sub.add_parser("plan")
    plan_parser.add_argument("--repo", default=".")
    plan_parser.add_argument("--work-dir", required=True)
    plan_parser.add_argument("--branch", default="input-mapping")
    plan_parser.add_argument("--patch-tag", required=True)
    plan_parser.add_argument("--upstream-repo", default="noctalia-dev/umbriel")
    plan_parser.add_argument("--github-repo", default="riccardomarotti/umbriel")
    plan_parser.add_argument("--source-package", default="umbriel-input-mapping")
    plan_parser.add_argument("--bin-package", default="umbriel-input-mapping-bin")
    plan_parser.add_argument("--upstream-tag")
    plan_parser.add_argument("--pkgrel", type=int)
    plan_parser.add_argument("--source-url")
    plan_parser.add_argument("--dry-run", action="store_true")
    plan_parser.set_defaults(func=plan)

    render_parser = sub.add_parser("render")
    render_parser.add_argument("--templates", required=True)
    render_parser.add_argument("--state", required=True)
    render_parser.add_argument("--package", choices=["source", "bin"], required=True)
    render_parser.add_argument("--out", required=True)
    render_parser.add_argument("--checksum")
    render_parser.add_argument("--source-url")
    render_parser.set_defaults(func=render)

    aur_parser = sub.add_parser("aur-publish")
    aur_parser.add_argument("--state", required=True)
    aur_parser.add_argument("--package", choices=["source", "bin"], required=True)
    aur_parser.add_argument("--recipe", required=True)
    aur_parser.add_argument("--srcinfo", required=True)
    aur_parser.add_argument("--aur-url", required=True)
    aur_parser.add_argument("--aur-dir", required=True)
    aur_parser.add_argument("--dry-run", action="store_true")
    aur_parser.set_defaults(func=aur_publish)

    args = parser.parse_args()
    try:
        return int(args.func(args))
    except Failure as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
