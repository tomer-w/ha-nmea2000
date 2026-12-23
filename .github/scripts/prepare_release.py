"""Prepare one version-matched release draft; never publish or rewrite tags."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

MANIFEST = "custom_components/nmea2000/manifest.json"
START = "<!-- nmea2000-release-notes:"
END = "<!-- /nmea2000-release-notes -->"
CALVER = r"[1-9][0-9]{3}\.(?:[1-9]|1[0-2])\.(?:0|[1-9][0-9]*)"


def command(*args: str, data: str | None = None) -> str:
    return subprocess.check_output(
        args, input=data, text=True, encoding="utf-8"
    ).strip()


def api(endpoint: str, payload: dict | None = None) -> object:
    args = ["gh", "api", endpoint]
    if payload is not None:
        args += ["--method", "PATCH", "--input", "-"]
    return json.loads(command(*args, data=json.dumps(payload) if payload is not None else None))


def releases(repository: str) -> list[dict]:
    pages = json.loads(command(
        "gh", "api", "--paginate", "--slurp",
        f"repos/{repository}/releases?per_page=100",
    ))
    return [release for page in pages for release in page]


def historical_version(tag: str) -> Version | None:
    """Reserve numeric historical tags too, including fourth patch components."""
    if not re.fullmatch(rf"v?{CALVER}(?:\.(?:0|[1-9][0-9]*))?", tag):
        return None
    return Version(tag.removeprefix("v"))


def canonical_version(tag: str) -> Version:
    if not re.fullmatch(rf"v{CALVER}", tag):
        raise ValueError(f"Expected canonical vYYYY.M.PATCH tag, got {tag!r}")
    return Version(tag[1:])


def select(items: list[dict], tags: list[str], source: str, requested: str) -> dict:
    """Select numerically, not by API ordering or historical publication dates."""
    published = [
        item for item in items
        if not item["draft"] and not item["prerelease"]
        and historical_version(item["tag_name"]) is not None
    ]
    if not published:
        raise ValueError("No versioned published stable release to use as the baseline")
    baseline = max(published, key=lambda item: (
        historical_version(item["tag_name"]),
        item["tag_name"].startswith("v"), item["published_at"], item["id"],
    ))
    drafts = [item for item in items if item["draft"] and not item["prerelease"]]
    if len(drafts) > 1:
        raise ValueError("Multiple stable drafts; reconcile them before refreshing")
    draft = drafts[0] if drafts else None
    source_version = canonical_version(f"v{source}")
    reserved = [
        version for tag in tags + [
            item["tag_name"] for item in items if item is not draft
        ] if (version := historical_version(tag)) is not None
    ]
    floor = max([source_version, *reserved])
    chosen = None
    if draft:
        draft_version = canonical_version(draft["tag_name"])
        if draft_version > historical_version(baseline["tag_name"]):
            chosen = draft_version
    if requested:
        chosen = canonical_version(f"v{requested}")
    if chosen is None:
        if all(source_version > version for version in reserved):
            chosen = source_version
        else:
            year, month, patch = floor.release[:3]
            chosen = Version(f"{year}.{month}.{patch + 1}")
    if chosen < source_version or any(chosen <= version for version in reserved):
        raise ValueError("Pending version must not downgrade source or reuse an existing tag")
    old_default = f'{draft["tag_name"]} ⚡' if draft else None
    name = (
        draft["name"] if draft and draft["name"] and draft["name"] != old_default
        else f"v{chosen} ⚡"
    )
    return {
        "version": str(chosen), "tag": f"v{chosen}", "name": name,
        "draft_id": draft["id"] if draft else None, "from": baseline["tag_name"],
        "body": (draft.get("body") or "") if draft else "",
    }


def refs() -> str:
    return command("git", "ls-remote", "origin", "refs/heads/main", "refs/tags/*")


def main_sha(remote: str) -> str:
    matches = [
        line.split()[0] for line in remote.splitlines()
        if line.endswith("\trefs/heads/main")
    ]
    if len(matches) != 1:
        raise ValueError("Expected exactly one remote main branch")
    return matches[0]


def tag_names(remote: str) -> list[str]:
    return [
        line.split("\t")[1].removeprefix("refs/tags/")
        for line in remote.splitlines()
        if "\trefs/tags/" in line and not line.endswith("^{}")
    ]


def snapshot(items: list[dict]) -> list[dict]:
    fields = (
        "id", "tag_name", "name", "draft", "prerelease",
        "published_at", "target_commitish", "body",
    )
    return [
        {key: item.get(key) for key in fields}
        for item in sorted(items, key=lambda item: item["id"])
    ]


def library_version(manifest: dict) -> Version:
    matches = [
        req for text in manifest["requirements"]
        if canonicalize_name((req := Requirement(text)).name) == "nmea2000"
    ]
    if len(matches) != 1:
        raise ValueError("Expected one exact nmea2000 runtime requirement")
    requirement = matches[0]
    pins = list(requirement.specifier)
    if (
        requirement.url or requirement.marker or len(pins) != 1
        or pins[0].operator != "==" or "*" in pins[0].version
    ):
        raise ValueError("Expected an unconditional exact nmea2000 pin")
    return Version(pins[0].version)


def library_notes(previous: dict, current: dict, items: list[dict]) -> str:
    old, new = library_version(previous), library_version(current)
    if old == new:
        return ""
    if new < old:
        return (
            f"## nmea2000 library\n\nDependency changed from **{old}** to **{new}** "
            "(downgrade; review compatibility).\n"
        )
    included = sorted([
        item for item in items if not item["draft"] and not item["prerelease"]
        and (version := historical_version(item["tag_name"])) is not None
        and old < version <= new
    ], key=lambda item: (historical_version(item["tag_name"]), item["id"]))
    sections = [f"## nmea2000 library\n\n**{old} → {new}**"]
    for item in included:
        sections.append(
            f'### [{item["tag_name"]}]({item["html_url"]})\n\n'
            + (item.get("body") or "No published release notes.").strip()
        )
    if not any(historical_version(item["tag_name"]) == new for item in included):
        sections.append(
            f"[PyPI {new}](https://pypi.org/project/nmea2000/{new}/): "
            "no matching published GitHub release notes were available."
        )
    return "\n\n".join(sections)


def merge_notes(existing: str, generated: str) -> str:
    """Keep maintainer text; refuse to overwrite edits inside the managed block."""
    digest = hashlib.sha256(generated.encode()).hexdigest()
    block = f"{START}{digest} -->\n{generated}\n{END}"
    if START not in existing and END not in existing:
        separator = "" if not existing or existing.endswith("\n\n") else (
            "\n" if existing.endswith("\n") else "\n\n"
        )
        return existing + separator + block + "\n"
    pattern = re.compile(
        re.escape(START) + r"([a-f0-9]{64}) -->\n(.*?)\n" + re.escape(END),
        re.DOTALL,
    )
    matches = list(pattern.finditer(existing))
    if len(matches) != 1 or existing.count(START) != 1 or existing.count(END) != 1:
        raise ValueError("Malformed generated-notes markers; preserve notes and reconcile manually")
    match = matches[0]
    if hashlib.sha256(match[2].encode()).hexdigest() != match[1]:
        raise ValueError("Generated notes were edited; move reviewed edits outside the markers before refresh")
    return existing[:match.start()] + block + existing[match.end():]


def comparison_base(tag: str, sha: str) -> str:
    """Bridge legacy unmarked preparation commits only at the start of the range."""
    base = f"refs/tags/{tag}"
    commits = command("git", "rev-list", "--first-parent", "--reverse", f"{base}..{sha}")
    for commit in commits.splitlines():
        message = command("git", "show", "-s", "--format=%B", commit)
        if not re.fullmatch(rf"Prepare release v{CALVER}", message):
            break
        if command("git", "show", "-s", "--format=%ae", commit) != (
            "41898282+github-actions[bot]@users.noreply.github.com"
        ):
            break
        parents = command("git", "rev-list", "--parents", "-n", "1", commit).split()
        if len(parents) != 2 or parents[1] != command("git", "rev-parse", f"{base}^{{commit}}"):
            break
        if command("git", "diff-tree", "--no-commit-id", "--name-only", "-r", commit) != MANIFEST:
            break
        before = json.loads(command("git", "show", f"{commit}^:{MANIFEST}"))
        after = json.loads(command("git", "show", f"{commit}:{MANIFEST}"))
        if after != before | {"version": message.removeprefix("Prepare release v")}:
            break
        base = commit
    return base


def plan(repository: str, requested: str) -> dict:
    remote = refs()
    sha = command("git", "rev-parse", "HEAD")
    if sha != main_sha(remote) or command("git", "status", "--porcelain"):
        raise ValueError("Checkout must be clean and match current main; retry on main")
    items = releases(repository)
    manifest = json.loads(Path(MANIFEST).read_text(encoding="utf-8"))
    selected = select(items, tag_names(remote), manifest["version"], requested)
    previous = json.loads(command("git", "show", f'{selected["from"]}:{MANIFEST}'))
    library = (
        library_notes(previous, manifest, releases("tomer-w/nmea2000"))
        if library_version(previous) != library_version(manifest) else ""
    )
    return selected | {
        "sha": sha, "refs": remote, "snapshot": snapshot(items),
        "manifest": manifest, "library": library,
        "comparison": comparison_base(selected["from"], sha),
    }


def assert_unchanged(repository: str, planned: dict, expected_refs: str) -> None:
    if snapshot(releases(repository)) != planned["snapshot"]:
        raise ValueError("Releases or reviewed draft changed during preparation; retry")
    if refs() != expected_refs:
        raise ValueError("Source or tag refs changed during preparation; retry on current main")


def refresh(repository: str, planned: dict, notes: str) -> None:
    """Write a version-only main commit, then draft its SHA without touching tags."""
    if not notes.strip():
        raise ValueError("Release Drafter returned empty notes")
    generated = notes.strip()
    if planned["library"]:
        generated += "\n\n" + planned["library"]
    body = merge_notes(planned["body"], generated)
    if len(body.encode("utf-8")) > 120000:
        raise ValueError("Release notes exceed the safe GitHub body size; shorten before refresh")
    assert_unchanged(repository, planned, planned["refs"])
    if (
        command("git", "rev-parse", "HEAD") != planned["sha"]
        or command("git", "status", "--porcelain")
        or json.loads(Path(MANIFEST).read_text(encoding="utf-8")) != planned["manifest"]
    ):
        raise ValueError("Local checkout changed during preparation")
    manifest = planned["manifest"] | {"version": planned["version"]}
    sha = planned["sha"]
    if manifest != planned["manifest"]:
        Path(MANIFEST).write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        command("git", "add", "--", MANIFEST)
        command(
            "git", "-c", "user.name=github-actions[bot]",
            "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
            "commit", "-m", f'chore(nmea2000-release): Prepare release {planned["tag"]}',
        )
        # A normal non-force push rejects any intervening source commit.
        command("git", "push", "origin", "HEAD:refs/heads/main")
        sha = command("git", "rev-parse", "HEAD")
    expected = planned["refs"].replace(
        planned["sha"] + "\trefs/heads/main", sha + "\trefs/heads/main"
    )
    assert_unchanged(repository, planned, expected)
    payload = {
        "tag_name": planned["tag"], "name": planned["name"], "body": body,
        "target_commitish": sha,
    }
    if planned["draft_id"] is None:
        payload.update(draft=True, prerelease=False)
        response = json.loads(command(
            "gh", "api", "--method", "POST", f"repos/{repository}/releases",
            "--input", "-", data=json.dumps(payload),
        ))
    else:
        response = api(f'repos/{repository}/releases/{planned["draft_id"]}', payload)
    if not response["draft"] or response["tag_name"] != planned["tag"] or response["target_commitish"] != sha:
        raise ValueError("GitHub draft response did not match the prepared release")
    print(f'Ready-to-publish draft: {response["html_url"]} ({sha})')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("plan", "refresh"))
    args = parser.parse_args()
    repository = os.environ["GITHUB_REPOSITORY"]
    if repository != "tomer-w/ha-nmea2000":
        raise ValueError("This release workflow is scoped to tomer-w/ha-nmea2000")
    path = Path(os.environ["RUNNER_TEMP"]) / "nmea2000-release-plan.json"
    if args.phase == "plan":
        planned = plan(repository, os.environ.get("RELEASE_VERSION", ""))
        path.write_text(json.dumps(planned), encoding="utf-8")
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
            for key in ("version", "tag", "comparison", "sha"):
                print(f"{key}={planned[key]}", file=output)
    else:
        refresh(
            repository, json.loads(path.read_text(encoding="utf-8")),
            os.environ["DRAFT_NOTES"],
        )


if __name__ == "__main__":
    main()
