"""Offline regression tests for the manifest-only dependency updater."""

import importlib.util
import io
import json
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from packaging.version import Version
import pytest

SCRIPT = Path(__file__).resolve().parents[1] / ".github" / "scripts" / "update_nmea2000.py"
spec = importlib.util.spec_from_file_location("update_nmea2000", SCRIPT)
updater = importlib.util.module_from_spec(spec)
spec.loader.exec_module(updater)


def published(*, yanked=False):
    return {
        "filename": "nmea2000.tar.gz",
        "packagetype": "sdist",
        "yanked": yanked,
    }


def metadata(releases):
    return {"info": {"name": "nmea2000"}, "releases": releases}


@pytest.fixture(autouse=True)
def bypass_setup_entry():
    """This standalone script does not use the integration setup-entry mock."""
    yield


@pytest.fixture
def manifest(tmp_path):
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps({
        "domain": "nmea2000", "version": "2026.12.0",
        "requirements": ["other-package>=1", "nmea2000[cansub]==2026.12.0"],
        "config_flow": True,
    }), encoding="utf-8")
    return path


def test_latest_stable_uses_pep440_not_info_or_lexical_order():
    payload = metadata({
        "2026.9.9": [published()],
        "2026.10.0": [published()],
        "2026.12.1": [published()],
        "2027.1.0rc1": [published()],
        "2027.1.0.dev1": [published()],
        "2027.1.0": [published(yanked=True)],
        "2027.2.0": [],
    })
    payload["info"]["version"] = "2027.1.0rc1"
    assert updater.latest_stable(payload) == Version("2026.12.1")


def test_partially_yanked_release_requires_one_available_distribution():
    assert updater.latest_stable(metadata({
        "2026.12.1": [published(yanked=True), published()],
    })) == Version("2026.12.1")


@pytest.mark.parametrize("payload", [
    None, [], {}, {"info": {"name": "different"}, "releases": {"1": [published()]}},
    metadata({}), metadata({"invalid": [published()]}),
    metadata({"1": None}), metadata({"1": [{}]}),
    metadata({"1": [{"filename": "x", "packagetype": "sdist", "yanked": "false"}]}),
    metadata({"1": [{"filename": "", "packagetype": "sdist", "yanked": False}]}),
    metadata({"1": [published(yanked=True)]}),
    metadata({"1": []}), metadata({"2rc1": [published()]}),
])
def test_incomplete_or_unusable_pypi_metadata_fails(payload):
    with pytest.raises(ValueError):
        updater.latest_stable(payload)


@pytest.mark.parametrize("current,latest,expected", [
    ("2026.12.0", "2026.12.0", False),
    ("2026.12.1", "2026.12.0", False),
    ("2026.12.0", "2026.12.1", True),
    ("2026.9.9", "2026.10.0", True),
    ("2026.12.1", "2027.1.0", True),
])
def test_manifest_update_or_byte_identical_noop(manifest, current, latest, expected):
    contents = json.loads(manifest.read_text())
    contents["requirements"][1] = f"NMEA2000[cansub,extra] == {current}"
    manifest.write_text(json.dumps(contents, indent=4) + "\n")
    original = manifest.read_bytes()
    old, updated = updater.update_manifest(manifest, Version(latest))
    assert old == Version(current)
    assert updated is expected
    if not expected:
        assert manifest.read_bytes() == original
        return
    after = json.loads(manifest.read_text())
    assert after["requirements"][1] == f"NMEA2000[cansub,extra] == {latest}"
    assert after["requirements"][0] == "other-package>=1"
    assert after["version"] == "2026.12.0"
    after["requirements"][1] = contents["requirements"][1]
    assert after == contents


@pytest.mark.parametrize("requirements", [
    [], ["other-package==1"], ["nmea2000==1", "nmea2000[cansub]==1"],
    ["nmea2000>=1"], ["nmea2000==1.*"], ["nmea2000==1,!=2"],
    ["nmea2000===1"], ["nmea2000 @ https://example.invalid/package.whl"],
    ['nmea2000==1; python_version>="3"'], ["not valid $$$"], [None],
])
def test_unknown_or_non_exact_requirements_fail_without_writing(manifest, requirements):
    manifest.write_text(json.dumps({"requirements": requirements, "version": "2026.12.0"}))
    before = manifest.read_bytes()
    with pytest.raises(ValueError):
        updater.update_manifest(manifest, Version("2027.1.0"))
    assert manifest.read_bytes() == before


@pytest.mark.parametrize("text", ["not json", "[]", "{}", '{"requirements": "nmea2000==1"}'])
def test_invalid_manifest_shape_is_not_rewritten(manifest, text):
    manifest.write_text(text)
    with pytest.raises(ValueError):
        updater.update_manifest(manifest, Version("2027.1.0"))
    assert manifest.read_text() == text


@pytest.mark.parametrize("error", [
    HTTPError(updater.PYPI_URL, 503, "Unavailable", {}, None),
    URLError("network unavailable"),
])
def test_network_failure_does_not_emit_success_or_touch_manifest(manifest, tmp_path, monkeypatch, error):
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    before = manifest.read_bytes()
    with (
        patch.object(updater.sys, "argv", ["update", "--manifest", str(manifest)]),
        patch.object(updater, "urlopen", side_effect=error),
        pytest.raises(OSError),
    ):
        updater.main()
    assert not output.exists()
    assert manifest.read_bytes() == before


def test_main_emits_only_validated_outputs(manifest, tmp_path, monkeypatch):
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    payload = metadata({"2026.12.1": [published()]})
    with (
        patch.object(updater.sys, "argv", ["update", "--manifest", str(manifest)]),
        patch.object(updater, "urlopen", return_value=io.StringIO(json.dumps(payload))) as fetch,
    ):
        updater.main()
    fetch.assert_called_once_with(updater.PYPI_URL, timeout=30)
    assert output.read_text() == "updated=true\ncurrent_version=2026.12.0\nlatest_version=2026.12.1\n"
    assert json.loads(manifest.read_text())["version"] == "2026.12.0"


def test_invalid_json_response_fails_before_manifest_edit(manifest):
    before = manifest.read_bytes()
    with (
        patch.object(updater.sys, "argv", ["update", "--manifest", str(manifest)]),
        patch.object(updater, "urlopen", return_value=io.StringIO("{")),
        pytest.raises(ValueError),
    ):
        updater.main()
    assert manifest.read_bytes() == before
