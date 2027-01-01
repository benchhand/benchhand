# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``version.save`` and ``version.list`` through the MCP server, as the owner's rc.11 walkthrough met them (beads
bhn-v9chz, bhn-bpgpx).

A save whose own ``references`` check failed was published and told the agent that nothing blocks. It is refused now,
with the check's error findings at the top of the reply and no tag. ``version.list`` went past the result bound at six
versions; it pages now, as ``record.list`` does."""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest
from benchhand.cli.edge import build_edge
from test_server_build import H2D
from test_server_stdio import LAMP_FDM, Client, host

OP_IDS = [f"01JH00000000000000000000{n:02d}" for n in range(1, 40)]
PART = Path("parts") / "LMP-0001" / "part.toml"


@pytest.fixture
def lamp(tmp_path: Path) -> Path:
    copy = tmp_path / "lamp-fdm"
    shutil.copytree(LAMP_FDM, copy)
    return copy.resolve()


@pytest.fixture
def client(lamp: Path, tmp_path: Path) -> Iterator[Client]:
    """A server bound to the lamp, opened with ``init`` and given its printer."""
    served = Client(build_edge(None, host(lamp, tmp_path), server=True))
    for tool, arguments in (
        ("project.open", {"init": True}),
        ("machine.new", {"process": "fdm", "id": "h2d", "fields": H2D}),
    ):
        assert served.call(tool, arguments)["status"] == "ok", tool
    yield served
    served.end_input()


def _tags(lamp: Path) -> list[str]:
    listed = subprocess.run(["git", "tag", "--list"], cwd=lamp, capture_output=True, text=True, check=True)
    return listed.stdout.split()


def test_a_save_whose_references_check_fails_tags_no_version_and_names_the_error(
    client: Client, lamp: Path
) -> None:
    """bhn-v9chz, false credit: the lamp's head names a material ``materials.toml`` lacks, so the save's own
    ``references`` check fails. The reply is an error led by ``save.checks_failed``, the check's error finding is
    among its findings, the guidance says the first finding blocks, a ``version.save`` next action follows, and no
    tag exists."""
    part = lamp / PART
    part.write_text(part.read_text().replace('material = "petg"', 'material = "unobtainium"'))

    refused = client.call("version.save", {"message": "The lamp", "op_id": OP_IDS[0]})

    assert refused["status"] == "error"
    assert refused["payload"] == {"published": False}
    codes = [(each["code"], each["severity"]) for each in refused["findings"]]
    assert codes[0] == ("save.checks_failed", "error")
    assert any(
        severity == "error" and each["path"] == PART.as_posix()
        for each, (_, severity) in zip(refused["findings"][1:], codes[1:], strict=True)
    ), refused["findings"]
    assert refused["guidance"].startswith("The first finding blocks: save.checks_failed")
    assert "Nothing blocks" not in refused["guidance"]
    assert [action["tool"] for action in refused["next_actions"]] == ["version.save"]
    assert _tags(lamp) == []
    listed = client.call("version.list", {})
    assert listed["payload"]["versions"] == []


def _save_many(client: Client, lamp: Path, count: int) -> list[str]:
    """``count`` versions of the lamp, each after an edit of a parameter, with a long message of many lines."""
    part = lamp / PART
    text = part.read_text()
    versions = []
    for index in range(count):
        part.write_text(f"{text}\n# edit {index}\n")
        message = f"Edit {index}: " + "a long note on what changed. " * 40 + "\n" + "More detail. " * 100
        saved = client.call("version.save", {"message": message, "op_id": OP_IDS[index]})
        assert saved["status"] == "ok", saved
        versions.append(saved["payload"]["version"])
    return versions


def test_version_list_pages_by_cursor_with_a_total_and_small_entries(client: Client, lamp: Path) -> None:
    """bhn-bpgpx: three versions read two at a time: each page names the total, and the first page's next_cursor
    is the version its last entry names; the entries hold the first line of the message, cut, never the message."""
    versions = _save_many(client, lamp, 3)

    first = client.call("version.list", {"limit": 2})["payload"]
    second = client.call("version.list", {"limit": 2, "cursor": first["next_cursor"]})["payload"]

    assert [each["version"] for each in first["versions"]] == versions[:2]
    assert (first["total"], first["next_cursor"], second["total"]) == (3, versions[1], 3)
    assert [each["version"] for each in second["versions"]] == versions[2:]
    assert "next_cursor" not in second
    entry = first["versions"][0]
    assert "message" not in entry
    assert entry["summary"].startswith("Edit 0: a long note") and len(entry["summary"]) <= 200


def test_a_version_list_past_the_result_bound_is_cut_to_pages_that_join_to_every_version(
    client: Client, lamp: Path
) -> None:
    """bhn-bpgpx: rc.11 gave six versions as one 33 KB stand-in. A listing past the bound is cut to the most
    versions that fit, with version.list_paged and a next action at next_cursor; following it joins every one."""
    versions = _save_many(client, lamp, 39)
    joined: list[str] = []
    arguments: dict[str, object] = {}
    pages = 0
    while True:
        listed = client.call("version.list", arguments)
        assert listed["status"] == "ok" and "truncated" not in listed, listed.get("truncated")
        joined += [each["version"] for each in listed["payload"]["versions"]]
        pages += 1
        cursor = listed["payload"].get("next_cursor")
        if cursor is None:
            break
        assert any(each["code"] == "version.list_paged" for each in listed["findings"])
        assert listed["next_actions"][0] == {
            "tool": "version.list",
            "arguments": {"cursor": cursor},
            "reason": "the next page of the listing",
            "needs_user": False,
        }
        arguments = {"cursor": cursor}
    assert joined == versions
    assert pages > 1


def test_a_machine_made_of_the_required_fields_names_the_ones_its_checks_miss(client: Client) -> None:
    """bhn-cx23l: the walkthrough's h2d held the required fields' examples alone, so fdm.temperatures read unknown
    and fdm.material_supported warned on every part. machine.new names each field a check misses, with an
    example and the machine.edit that sets it."""
    made = client.call(
        "machine.new",
        {
            "process": "fdm",
            "id": "x1",
            "fields": {"build_volume_mm": [256, 256, 256], "nozzle_mm": [0.4], "hotend_max_c": 300},
        },
    )
    assert made["status"] == "ok", made
    unset = {
        each["message"].split(" ")[0]: each
        for each in made["findings"]
        if each["code"] == "machine.field_unset"
    }
    assert set(unset) == {"fields.bed_max_c", "fields.materials"}
    assert all(each["severity"] == "warning" and "machine.edit" in each["action"] for each in unset.values())


def test_a_save_in_a_repository_that_keeps_its_branch_carries_no_warning_that_asks_for_nothing(
    lamp: Path, tmp_path: Path
) -> None:
    """bhn-cx23l: a project in a repository of its own whose [git] branch isn't "always" makes each version its tag
    only, as its configuration asks: git.branch_skipped is information. No save carries
    semver.capability_not_assessed, a note no action clears."""
    for command in (
        ["init", "-q"],
        ["add", "-A"],
        ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "lamp"],
    ):
        subprocess.run(["git", *command], cwd=lamp, check=True)
    served = Client(build_edge(None, host(lamp, tmp_path), server=True))
    try:
        opened = served.call("project.open", {"init": True, "adopt_repository": True})
        assert opened["status"] == "ok", opened
        served.call("machine.new", {"process": "fdm", "id": "h2d", "fields": H2D})
        saves = []
        for index in range(2):
            (lamp / "spec.md").write_text(f"The lamp, edit {index}.\n")
            saves.append(served.call("version.save", {"message": f"Edit {index}", "op_id": OP_IDS[index]}))
    finally:
        served.end_input()
    for saved in saves:
        assert saved["status"] == "ok", saved
        found = {(each["code"], each["severity"]) for each in saved["findings"]}
        assert ("git.branch_skipped", "info") in found, found
        assert not any(code == "semver.capability_not_assessed" for code, _ in found)
        assert "Nothing blocks" not in saved.get("guidance", "")


def test_a_model_that_imports_another_kernel_than_its_part_builds_on_is_refused_at_the_save(
    client: Client, lamp: Path
) -> None:
    """bhn-l7ke0: the walkthrough lost seven jobs to cadquery models built on the build123d default. With lamp-fdm's
    [build] kernel = "cadquery" gone, every model imports cadquery and builds on build123d: the save is refused
    with part.kernel_mismatch for each, naming the fix, and no tag exists, before any provider runs."""
    config = lamp / "benchhand.toml"
    config.write_text(config.read_text().replace('kernel = "cadquery"\n', ""))

    refused = client.call("version.save", {"message": "The lamp", "op_id": OP_IDS[0]})

    assert (refused["status"], refused["findings"][0]["code"]) == ("error", "save.checks_failed"), refused
    mismatched = [each for each in refused["findings"] if each["code"] == "part.kernel_mismatch"]
    assert {each["subject"] for each in mismatched} >= {"LMP-0001", "LMP-0004"}
    first = next(each for each in mismatched if each["subject"] == "LMP-0001")
    assert "imports cadquery" in first["message"] and "builds on build123d, the default" in first["message"]
    assert first["action"].startswith('Set kernel = "cadquery" in parts/LMP-0001/part.toml')
    assert _tags(lamp) == []


def _drafts(lamp: Path) -> list[str]:
    listed = subprocess.run(
        ["git", "for-each-ref", "--format=%(objectname)", "refs/benchhand/"],
        cwd=lamp,
        capture_output=True,
        text=True,
        check=True,
    )
    return listed.stdout.split()


def test_a_nested_model_that_imports_another_kernel_is_refused_at_the_save_and_kept_as_a_draft(
    client: Client, lamp: Path
) -> None:
    """PR #1810 review r1, false credit: the part contract lets ``model`` name a file below the part's folder, and
    the build reads that declared path. LMP-0001 builds on build123d, as its part.toml names, and its cadquery model
    is at ``src/model.py``, which the capture takes as source as it takes ``model.py`` (bead bhn-ncwza): the save is
    refused with part.kernel_mismatch for it, no tag exists, and a draft holds the nested model. The other parts build
    on cadquery, as the lamp names."""
    folder = lamp / PART.parent
    (folder / "src").mkdir()
    (folder / "model.py").rename(folder / "src" / "model.py")
    part = lamp / PART
    nested = part.read_text().replace('model = "model.py"', 'model = "src/model.py"\nkernel = "build123d"')
    part.write_text(nested)
    assert "import cadquery as cq" in (folder / "src" / "model.py").read_text()

    refused = client.call("version.save", {"message": "The lamp", "op_id": OP_IDS[0]})

    assert (refused["status"], refused["findings"][0]["code"]) == ("error", "save.checks_failed"), refused
    mismatched = {each["subject"] for each in refused["findings"] if each["code"] == "part.kernel_mismatch"}
    assert mismatched == {"LMP-0001"}, refused["findings"]
    assert _tags(lamp) == []
    nested = f"{PART.parent.as_posix()}/src/model.py"
    shown = [
        subprocess.run(["git", "cat-file", "-e", f"{commit}:{nested}"], cwd=lamp, check=False).returncode
        for commit in _drafts(lamp)
    ]
    assert 0 in shown, "no draft holds the nested model"
