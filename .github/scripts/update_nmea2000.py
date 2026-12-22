"""Update only the integration's exact nmea2000 runtime pin from PyPI."""

import argparse
import json
import os
from pathlib import Path
import re
import sys
from urllib.request import urlopen

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

PYPI_URL = "https://pypi.org/pypi/nmea2000/json"
MANIFEST = Path("custom_components/nmea2000/manifest.json")


def latest_stable(metadata: object) -> Version:
    """Choose the highest stable release with a non-yanked distribution."""
    if not isinstance(metadata, dict):
        raise ValueError("PyPI response must be an object")
    info = metadata.get("info")
    releases = metadata.get("releases")
    if (
        not isinstance(info, dict)
        or info.get("name") != "nmea2000"
        or not isinstance(releases, dict)
        or not releases
    ):
        raise ValueError("PyPI response is missing nmea2000 project/release metadata")
    candidates = []
    for text, files in releases.items():
        version = Version(text)
        if not isinstance(files, list):
            raise ValueError(f"PyPI release {version} has no distribution list")
        usable = False
        for file in files:
            if (
                not isinstance(file, dict)
                or not isinstance(file.get("yanked"), bool)
                or not isinstance(file.get("filename"), str)
                or not file["filename"]
                or file.get("packagetype") not in ("sdist", "bdist_wheel")
            ):
                raise ValueError(f"PyPI release {version} has incomplete distribution metadata")
            usable |= not file["yanked"]
        if usable and not (version.is_prerelease or version.is_devrelease or version.local):
            candidates.append(version)
    if not candidates:
        raise ValueError("PyPI has no published, non-yanked stable nmea2000 release")
    return max(candidates)


def update_manifest(path: Path, latest: Version) -> tuple[Version, bool]:
    """Fail closed for unexpected requirements; never downgrade or bump HA version."""
    if latest.is_prerelease or latest.is_devrelease or latest.local:
        raise ValueError("The proposed nmea2000 version must be a public stable release")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or not isinstance(manifest.get("requirements"), list):
        raise ValueError("Manifest must contain a requirements list")
    matches = []
    for index, text in enumerate(manifest["requirements"]):
        if not isinstance(text, str):
            raise ValueError("Manifest requirements must be strings")
        requirement = Requirement(text)
        if canonicalize_name(requirement.name) == "nmea2000":
            matches.append((index, text, requirement))
    if len(matches) != 1:
        raise ValueError("Manifest must contain exactly one nmea2000 requirement")
    index, text, requirement = matches[0]
    pins = list(requirement.specifier)
    if (
        requirement.url is not None
        or requirement.marker is not None
        or len(pins) != 1
        or pins[0].operator != "=="
        or "*" in pins[0].version
    ):
        raise ValueError("The nmea2000 runtime requirement must be one unconditional exact == pin")
    current = Version(pins[0].version)
    if latest <= current:
        return current, False
    match = re.fullmatch(r"(.*?==\s*)\S+(\s*)", text)
    if match is None:
        raise ValueError("Cannot safely locate the nmea2000 version pin")
    manifest["requirements"][index] = f"{match[1]}{latest}{match[2]}"
    path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return current, True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=MANIFEST)
    args = parser.parse_args()
    with urlopen(PYPI_URL, timeout=30) as response:
        metadata = json.load(response)
    latest = latest_stable(metadata)
    current, updated = update_manifest(args.manifest, latest)
    print(f"nmea2000: current={current}, latest_stable={latest}, updated={updated}")
    if output := os.environ.get("GITHUB_OUTPUT"):
        with Path(output).open("a", encoding="utf-8") as file:
            file.write(
                f"updated={str(updated).lower()}\n"
                f"current_version={current}\nlatest_version={latest}\n"
            )


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        print(f"nmea2000 dependency update failed: {error}", file=sys.stderr)
        sys.exit(1)
