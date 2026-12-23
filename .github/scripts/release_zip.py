"""Attach an exact tagged integration archive; never publish or rewrite a tag."""

import hashlib
from datetime import UTC, datetime
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tempfile
import zipfile

REPOSITORY = "tomer-w/ha-nmea2000"
DIRECTORY = "custom_components/nmea2000"
FILENAME = "nmea2000.zip"
TAG_PATTERN = r"v[1-9][0-9]{3}\.(?:[1-9]|1[0-2])\.(?:0|[1-9][0-9]*)"


def command(*args: str) -> str:
    return subprocess.check_output(args, text=True, encoding="utf-8").strip()


def get_release(tag: str) -> dict:
    release = json.loads(command("gh", "api", f"repos/{REPOSITORY}/releases/tags/{tag}"))
    if release["draft"] or release["prerelease"] or release["tag_name"] != tag:
        raise ValueError("Expected an existing published stable release with the exact tag")
    return release


def remote_tag(tag: str) -> str:
    refs = command("git", "ls-remote", "origin", f"refs/tags/{tag}", f"refs/tags/{tag}^{{}}")
    if not refs:
        raise ValueError("Published release tag does not exist on origin")
    return refs


def build_archive(tag: str, output: Path, expected_sha: str = "") -> tuple[str, str]:
    if not re.fullmatch(TAG_PATTERN, tag):
        raise ValueError("Expected canonical vYYYY.M.PATCH release tag")
    source_refs = remote_tag(tag)
    command("git", "fetch", "--no-tags", "origin", f"refs/tags/{tag}")
    sha = command("git", "rev-parse", "FETCH_HEAD^{commit}")
    if expected_sha and sha != expected_sha:
        raise ValueError("Release tag no longer matches the triggering release commit")
    manifest = json.loads(command("git", "show", f"{sha}:{DIRECTORY}/manifest.json"))
    if manifest["version"] != tag[1:] or manifest["domain"] != "nmea2000":
        raise ValueError("Tagged manifest version/domain does not match the release")
    timestamp = datetime.fromtimestamp(
        int(command("git", "show", "-s", "--format=%ct", sha)), UTC
    ).timetuple()[:6]
    # Archive the commit to retain its timestamp, then remove the directory prefix.
    # Stored entries keep identical bytes across Git/zlib versions on recovery runs.
    with tempfile.TemporaryFile() as staging:
        subprocess.run(
            ["git", "-c", "core.autocrlf=false", "-c", "core.eol=lf",
             "archive", "--format=zip", "-0", sha, DIRECTORY],
            stdout=staging, check=True,
        )
        staging.seek(0)
        with zipfile.ZipFile(staging) as source, zipfile.ZipFile(output, "w") as target:
            for entry in source.infolist():
                if entry.is_dir():
                    continue
                if not entry.filename.startswith(DIRECTORY + "/"):
                    raise ValueError("Unexpected file outside the integration")
                data = source.read(entry)
                entry.filename = entry.filename.removeprefix(DIRECTORY + "/")
                entry.date_time = timestamp
                target.writestr(entry, data)
    files = command("git", "ls-tree", "-r", "--name-only", f"{sha}:{DIRECTORY}").splitlines()
    with zipfile.ZipFile(output) as archive:
        names = [entry.filename for entry in archive.infolist() if not entry.is_dir()]
        if sorted(names) != sorted(files) or archive.testzip() is not None:
            raise ValueError("Archive content differs from the tagged integration tree")
        for name in names:
            path = PurePosixPath(name)
            if path.is_absolute() or ".." in path.parts or "\\" in name:
                raise ValueError("Unsafe ZIP member")
            original = subprocess.check_output(["git", "show", f"{sha}:{DIRECTORY}/{name}"])
            if archive.read(name) != original:
                raise ValueError(f"Archive file differs from the tagged source: {name}")
        if json.loads(archive.read("manifest.json")) != manifest or "__init__.py" not in names:
            raise ValueError("ZIP must contain the complete integration directly at its root")
    if remote_tag(tag) != source_refs:
        raise ValueError("Release tag moved while building; refusing upload")
    return sha, source_refs


def matching_asset(release: dict) -> dict | None:
    matches = [asset for asset in release["assets"] if asset["name"] == FILENAME]
    if len(matches) > 1:
        raise ValueError("Multiple identically named integration assets")
    return matches[0] if matches else None


def verify_asset(asset: dict, archive: Path) -> None:
    if asset["state"] != "uploaded" or asset["size"] != archive.stat().st_size:
        raise ValueError("Existing integration asset is incomplete or differs; not overwriting")
    expected = hashlib.sha256(archive.read_bytes()).hexdigest()
    if digest := asset.get("digest"):
        actual = digest
    else:
        # Older GitHub assets may lack a digest; compare downloaded bytes instead.
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / FILENAME
            with target.open("wb") as output:
                subprocess.run(
                    ["gh", "api", f"repos/{REPOSITORY}/releases/assets/{asset['id']}",
                     "-H", "Accept: application/octet-stream"],
                    stdout=output, check=True,
                )
            actual = "sha256:" + hashlib.sha256(target.read_bytes()).hexdigest()
    if actual != "sha256:" + expected:
        raise ValueError("Existing integration asset differs; refusing to overwrite it")


def main() -> None:
    if os.environ["GITHUB_REPOSITORY"] != REPOSITORY:
        raise ValueError("Release packaging is scoped to tomer-w/ha-nmea2000")
    tag = os.environ["RELEASE_TAG"]
    # Validate before constructing a release API path.
    if not re.fullmatch(TAG_PATTERN, tag):
        raise ValueError("Expected canonical vYYYY.M.PATCH release tag")
    initial = get_release(tag)
    with tempfile.TemporaryDirectory() as directory:
        archive = Path(directory) / FILENAME
        sha, source_refs = build_archive(tag, archive, os.environ.get("EXPECTED_RELEASE_SHA", ""))
        current = get_release(tag)
        if current["id"] != initial["id"] or remote_tag(tag) != source_refs:
            raise ValueError("Release or tag changed during packaging")
        if asset := matching_asset(current):
            verify_asset(asset, archive)
            print(f"Identical {FILENAME} already attached; leaving asset/count unchanged")
        else:
            # No --clobber: a concurrent upload fails rather than destroying its count.
            command("gh", "release", "upload", tag, str(archive), "--repo", REPOSITORY)
            uploaded = get_release(tag)
            asset = matching_asset(uploaded)
            if uploaded["id"] != initial["id"] or asset is None:
                raise ValueError("Uploaded asset was not found on the expected release")
            verify_asset(asset, archive)
        if remote_tag(tag) != source_refs:
            raise ValueError("Release tag moved during upload; inspect the asset manually")
        print(f"{tag} ({sha}): {asset['browser_download_url']}; downloads={asset['download_count']}")


if __name__ == "__main__":
    main()
