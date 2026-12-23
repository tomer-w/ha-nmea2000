"""Offline tests: no release, remote branch or tag is mutated."""

import importlib.util
import json
from pathlib import Path
import subprocess
from unittest.mock import patch

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / ".github" / "scripts" / "prepare_release.py"
spec = importlib.util.spec_from_file_location("prepare_release", SCRIPT)
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


@pytest.fixture(autouse=True)
def bypass_setup_entry():
    yield


def item(tag="v2026.12.1", *, id=1, draft=False, **values):
    return {
        "id": id, "tag_name": tag, "name": f"{tag} ⚡", "draft": draft,
        "prerelease": False, "published_at": "2026-12-20T00:00:00Z",
        "body": "", "html_url": f"https://github.com/tomer-w/nmea2000/releases/tag/{tag}",
    } | values


def manifest(version="2026.12.0", library="2026.12.2"):
    return {
        "domain": "nmea2000", "version": version,
        "requirements": [f"nmea2000[cansub]=={library}"],
    }


def test_default_patch_ignores_api_order_and_wrong_historical_year():
    items = [
        item("v2025.12.0", id=2, published_at="2026-12-22T00:00:00Z"),
        item(), item("v2026.10.1.1", id=3),
    ]
    for ordering in (items, list(reversed(items))):
        chosen = release.select(ordering, [], "2026.12.0", "")
        assert chosen["version"] == "2026.12.2"
        assert chosen["from"] == "v2026.12.1"


def test_four_part_historical_patch_is_reserved_not_truncated():
    chosen = release.select([item("v2026.10.1.1")], [], "2026.10.0", "")
    assert chosen["version"] == "2026.10.2"
    assert chosen["from"] == "v2026.10.1.1"


def test_tags_reserve_versions_and_next_draft_follows_publication():
    assert release.select([item()], ["v2026.12.2"], "2026.12.0", "")["version"] == "2026.12.3"
    assert release.select([item("v2026.12.2")], [], "2026.12.2", "")["version"] == "2026.12.3"
    assert release.select([item()], [], "2026.12.2", "")["version"] == "2026.12.2"
    assert release.select([item()], ["2026.12.2.1"], "2026.12.0", "")["version"] == "2026.12.3"


def test_manual_year_month_name_and_notes_are_preserved():
    draft = item("v2027.1.0", id=2, draft=True, name="Reviewed release", body="Keep me")
    chosen = release.select([item(), draft], [], "2026.12.2", "")
    assert chosen["version"] == "2027.1.0"
    assert chosen["name"] == "Reviewed release"
    assert chosen["body"] == "Keep me"
    override = release.select([item(), draft], [], "2026.12.2", "2027.2.0")
    assert override["version"] == "2027.2.0"
    assert override["name"] == "Reviewed release"


@pytest.mark.parametrize("tag", [
    "untagged-deadbeef", "2026.12.2", "v2026.12.2.1",
    "v2026.13.0", "v2026.01.0", "v2026.12.2rc1", "v2026.12.2\nx=y",
])
def test_invalid_pending_tags_fail_closed(tag):
    with pytest.raises(ValueError, match="canonical"):
        release.select([item(), item(tag, id=2, draft=True)], [], "2026.12.0", "")


@pytest.mark.parametrize("requested", ["2026.12.1", "2025.12.9", "2026.12.2.1"])
def test_manual_downgrade_reuse_or_noncanonical_version_rejected(requested):
    with pytest.raises(ValueError):
        release.select([item()], [], "2026.12.2", requested)


def test_multiple_drafts_and_missing_baseline_rejected():
    with pytest.raises(ValueError, match="Multiple"):
        release.select([item(), item("v2026.12.2", id=2, draft=True),
                        item("v2026.12.3", id=3, draft=True)], [], "2026.12.0", "")
    with pytest.raises(ValueError, match="baseline"):
        release.select([], [], "2026.12.0", "")


def test_library_notes_include_all_intermediate_published_versions():
    notes = release.library_notes(manifest(library="2026.11.6"), manifest(), [
        item("v2026.12.2", body="Second update"),
        item("v2026.12.0", body="Decoder update"),
        item("v2026.12.1", body="First update"),
        item("v2026.12.3", draft=True, body="Unreleased"),
        item("v2026.11.6", body="Already shipped"),
    ])
    assert all(text in notes for text in ("Decoder update", "First update", "Second update"))
    assert "Unreleased" not in notes and "Already shipped" not in notes
    assert notes.index("Decoder update") < notes.index("First update") < notes.index("Second update")


def test_library_missing_notes_and_downgrade_are_explicit():
    assert "no matching published" in release.library_notes(manifest(library="2026.12.1"), manifest(), [])
    assert "downgrade" in release.library_notes(manifest(), manifest(library="2026.11.6"), [])
    assert release.library_notes(manifest(), manifest(), []) == ""


@pytest.mark.parametrize("requirements", [
    [], ["other==1"], ["nmea2000>=2026.12.2"],
    ["nmea2000==2026.12.*"], ["nmea2000==2026.12.2; python_version>'3'"],
    ["nmea2000==2026.12.2", "nmea2000[cansub]==2026.12.2"],
    ["not a requirement"],
])
def test_ambiguous_or_nonexact_library_pins_are_rejected(requirements):
    with pytest.raises(ValueError):
        release.library_version({"requirements": requirements})


def test_prereleases_are_not_baselines_or_library_notes():
    published = item()
    prerelease = item("v2027.1.0", id=2, prerelease=True, body="Unstable")
    assert release.select([published, prerelease], [], "2026.12.0", "")["from"] == published["tag_name"]
    assert "Unstable" not in release.library_notes(
        manifest(library="2026.11.6"), manifest(), [prerelease],
    )


def test_reviewed_notes_survive_refresh_without_duplicate_generated_sections():
    first = release.merge_notes("Reviewed intro\n", "Generated notes")
    second = release.merge_notes(first + "\nReviewed footer", "Updated notes")
    assert second.startswith("Reviewed intro\n\n")
    assert second.endswith("\nReviewed footer")
    assert "Updated notes" in second and "Generated notes" not in second
    assert second.count(release.START) == 1
    assert release.merge_notes(second, "Updated notes") == second
    assert release.merge_notes("Keep whitespace  \n\n\n", "Notes").startswith("Keep whitespace  \n\n\n")


def test_generated_block_edits_or_broken_markers_stop_without_overwrite():
    first = release.merge_notes("", "Generated")
    with pytest.raises(ValueError, match="edited"):
        release.merge_notes(first.replace("Generated", "Reviewed manually"), "New")
    with pytest.raises(ValueError, match="markers"):
        release.merge_notes(first + first, "New")


def test_source_and_release_snapshot_guards():
    planned = {"snapshot": release.snapshot([item()])}
    with (
        patch.object(release, "releases", return_value=[item(body="Edited")]),
        patch.object(release, "refs", return_value="same"),
        pytest.raises(ValueError, match="reviewed draft"),
    ):
        release.assert_unchanged("owner/repo", planned, "same")
    with (
        patch.object(release, "releases", return_value=[item()]),
        patch.object(release, "refs", return_value="changed"),
        pytest.raises(ValueError, match="Source or tag"),
    ):
        release.assert_unchanged("owner/repo", planned, "same")


def test_snapshot_ignores_asset_download_counts_but_not_reviewed_fields():
    original = item(assets=[{"download_count": 1}])
    assert release.snapshot([original]) == release.snapshot([
        original | {"assets": [{"download_count": 2}]},
    ])
    assert release.snapshot([original]) != release.snapshot([
        original | {"target_commitish": "edited"},
    ])


def test_refresh_prepares_manifest_before_pinning_draft_without_tag_commands(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = Path(release.MANIFEST)
    path.parent.mkdir(parents=True)
    original = manifest()
    path.write_text(json.dumps(original))
    planned = {
        "sha": "a" * 40, "refs": "a" * 40 + "\trefs/heads/main",
        "snapshot": [], "manifest": original, "version": "2026.12.2",
        "tag": "v2026.12.2", "name": "Reviewed", "body": "Manual notes",
        "library": "", "draft_id": None,
    }
    calls = []

    def command(*args, data=None):
        calls.append((args, data))
        if args[:3] == ("git", "rev-parse", "HEAD"):
            return ("b" if any(call[0][:2] == ("git", "push") for call in calls) else "a") * 40
        if args[0] == "gh":
            payload = json.loads(data)
            assert json.loads(path.read_text())["version"] == "2026.12.2"
            assert payload["draft"] is True
            assert payload["target_commitish"] == "b" * 40
            assert "Manual notes" in payload["body"]
            return json.dumps(payload | {"html_url": "https://example.test/draft"})
        return ""

    with patch.object(release, "assert_unchanged") as guard, patch.object(release, "command", side_effect=command):
        release.refresh("tomer-w/ha-nmea2000", planned, "Integration notes")
    assert guard.call_count == 2
    assert json.loads(path.read_text()) == original | {"version": "2026.12.2"}
    assert not any("tag" in call[0] or "--force" in call[0] for call in calls)
    assert [call[0] for call in calls if call[0][:2] == ("git", "push")] == [
        ("git", "push", "origin", "HEAD:refs/heads/main")
    ]


@pytest.fixture
def prepared_checkout(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = Path(release.MANIFEST)
    path.parent.mkdir(parents=True)
    original = manifest()
    path.write_text(json.dumps(original))
    return {
        "sha": "a" * 40, "refs": "a" * 40 + "\trefs/heads/main",
        "snapshot": [], "manifest": original, "version": "2026.12.2",
        "tag": "v2026.12.2", "name": "Reviewed", "body": "",
        "library": "", "draft_id": None,
    }


def test_rejected_nonforce_push_never_writes_draft(prepared_checkout):
    calls = []

    def command(*args, data=None):
        calls.append(args)
        if args[:3] == ("git", "rev-parse", "HEAD"):
            return "a" * 40
        if args[:2] == ("git", "push"):
            raise subprocess.CalledProcessError(1, args)
        return ""

    with (
        patch.object(release, "assert_unchanged"),
        patch.object(release, "command", side_effect=command),
        pytest.raises(subprocess.CalledProcessError),
    ):
        release.refresh("tomer-w/ha-nmea2000", prepared_checkout, "Notes")
    assert not any(args[0] == "gh" for args in calls)


def test_existing_preparation_commit_is_reused_and_api_failure_is_visible(prepared_checkout):
    planned = prepared_checkout
    planned["manifest"]["version"] = planned["version"]
    Path(release.MANIFEST).write_text(json.dumps(planned["manifest"]))
    planned["draft_id"] = 42

    def command(*args, data=None):
        return "a" * 40 if args[:3] == ("git", "rev-parse", "HEAD") else ""

    with (
        patch.object(release, "assert_unchanged"),
        patch.object(release, "command", side_effect=command) as commands,
        patch.object(release, "api", side_effect=subprocess.CalledProcessError(1, "gh")),
        pytest.raises(subprocess.CalledProcessError),
    ):
        release.refresh("tomer-w/ha-nmea2000", planned, "Notes")
    assert commands.call_count == 2  # Only clean HEAD/status checks, no new commit/push.

    with (
        patch.object(release, "assert_unchanged"),
        patch.object(release, "command", side_effect=command),
        patch.object(release, "api", return_value={
            "draft": True, "tag_name": planned["tag"],
            "target_commitish": planned["sha"], "html_url": "https://example.test/draft",
        }) as write,
    ):
        release.refresh("tomer-w/ha-nmea2000", planned, "Notes")
    endpoint, payload = write.call_args.args
    assert endpoint.endswith("/releases/42")
    assert payload["name"] == "Reviewed"
    assert payload["target_commitish"] == planned["sha"]
