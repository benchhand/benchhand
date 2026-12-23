# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The chain run (tools/chain_run, spec 011 quickstart scenario 11) on a small synthetic record: the real chain
over the installed packages, a read tool and a write tool, and the checks the review gate relies on."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from chain_run.checks import AUDITED, audit_problems, content_probes, tree_digest
from chain_run.cli import main
from chain_run.run import run

NOTES = "the lamp sweep notes, a line the audit must never repeat\nsecond line of the notes file\n"


def make_record_copy(tmp_path: Path) -> Path:
    project = tmp_path / "record"
    (project / "hw").mkdir(parents=True)
    (project / "hw" / "product.yaml").write_text(NOTES, encoding="utf-8")
    (project / "hw" / "parts").mkdir()
    (project / "hw" / "parts" / "bracket.yaml").write_text("id: bracket\n", encoding="utf-8")
    return project


def test_the_run_leaves_the_record_byte_identical_and_its_envelopes_and_audit_pass(tmp_path: Path) -> None:
    project = make_record_copy(tmp_path)
    before = tree_digest(project / "hw")

    report = run(project, tmp_path / "out", calls=3)

    assert report.problems == []
    assert (report.unchanged_after_read, report.unchanged_after_write) == (True, True)
    assert tree_digest(project / "hw") == before
    assert before[1] == 2
    # 2 checked calls, 1 + 3 timed read calls, 1 write call, 1 + 3 timed write calls.
    assert (report.envelope_count, report.audit_lines) == (11, 11)
    written = sorted((tmp_path / "out").glob("envelope-*.json"))
    assert len(written) == 11
    wires = [json.loads(path.read_text(encoding="utf-8")) for path in written]
    # Per call: the second checked call is the malformed one, and every other call passes with no finding.
    assert [wire["status"] for wire in wires] == ["ok", "error", *["ok"] * 9]
    assert [finding["code"] for finding in wires[1]["findings"]] == ["chain.validation.argument_invalid"]
    assert all(wire["findings"] == [] for index, wire in enumerate(wires) if index != 1)


def test_a_second_run_on_the_same_copy_is_refused_before_it_calls_anything(tmp_path: Path) -> None:
    project = make_record_copy(tmp_path)
    run(project, tmp_path / "out", calls=1)

    with pytest.raises(SystemExit, match="already holds an audit"):
        run(project, tmp_path / "again", calls=1)

    assert not (tmp_path / "again").exists()


def test_the_audit_check_names_a_value_repeated_from_the_arguments_or_the_record(tmp_path: Path) -> None:
    project = make_record_copy(tmp_path)
    run(project, tmp_path / "out", calls=1)
    lines = (tmp_path / "out" / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    wires = {
        json.loads(line)["call_id"]: {"provenance": json.loads(line).get("provenance")} for line in lines
    }

    probes = content_probes(NOTES.encode())
    assert audit_problems(lines, wires, probes) == []
    # A realistic leak: an entry that carries a line of the record file the read tool read.
    leaked = json.loads(lines[0])
    leaked["finding_codes"] = [NOTES.splitlines()[0]]
    found = audit_problems([json.dumps(leaked), *lines[1:]], wires, probes)
    assert any(problem.startswith("the audit holds") for problem in found)
    assert audit_problems(lines[:-1], wires, [])  # one call without its audit line


def test_the_audit_check_names_an_entry_whose_fields_differ_from_its_call(tmp_path: Path) -> None:
    project = make_record_copy(tmp_path)
    run(project, tmp_path / "out", calls=1)
    lines = (tmp_path / "out" / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    entries = [json.loads(line) for line in lines]
    wires = {entry["call_id"]: {"provenance": entry.get("provenance")} for entry in entries}
    expected = {entry["call_id"]: {name: entry.get(name) for name in AUDITED} for entry in entries}
    assert audit_problems(lines, wires, [], expected) == []

    expected[entries[0]["call_id"]]["arguments_sha256"] = "0" * 64

    assert audit_problems(lines, wires, [], expected) == [
        "an audit entry's arguments_sha256 differs from its call's"
    ]


def test_the_audit_check_names_a_line_that_is_not_json_apart_from_one_that_is_not_an_object() -> None:
    count = "1 audit lines for 0 calls, or the call ids differ"

    assert audit_problems(["{"], {}, []) == ["an audit line is not JSON", count]
    assert audit_problems(["null"], {}, []) == ["an audit line is not a JSON object", count]
    assert audit_problems(["[1]"], {}, []) == ["an audit line is not a JSON object", count]


def test_an_out_folder_inside_the_record_copy_or_holding_files_is_refused(tmp_path: Path) -> None:
    project = make_record_copy(tmp_path)
    with pytest.raises(SystemExit, match="inside the record copy"):
        run(project, project / "hw" / "out", calls=1)
    assert not (project / "hw" / "out").exists()
    (tmp_path / "full").mkdir()
    (tmp_path / "full" / "left.json").write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit, match="already holds files"):
        run(project, tmp_path / "full", calls=1)


def test_an_out_folder_inside_the_record_under_another_spelling_is_refused(tmp_path: Path) -> None:
    """#305 r2: on a case-insensitive volume (macOS by default) another case of the record's name is the same
    folder, which a comparison of resolved paths misses."""
    project = make_record_copy(tmp_path)
    other = tmp_path / "RECORD"
    if not other.exists():
        pytest.skip("the temp folder's volume is case-sensitive")
    with pytest.raises(SystemExit, match="inside the record copy"):
        run(project, other / "hw" / "out", calls=1)
    assert not (project / "hw" / "out").exists()


def test_an_out_folder_under_a_link_into_the_record_is_refused(tmp_path: Path) -> None:
    """#305 r3: a link beside the record copy that points into it, here at hw/, is inside it."""
    project = make_record_copy(tmp_path)
    (tmp_path / "alias").symlink_to(project / "hw", target_is_directory=True)
    with pytest.raises(SystemExit, match="inside the record copy"):
        run(project, tmp_path / "alias" / "out", calls=1)
    assert not (project / "hw" / "out").exists()


def test_an_out_path_that_climbs_back_out_of_the_record_creates_nothing_in_it(tmp_path: Path) -> None:
    """#305 delta: an --out that passes through a missing folder of the record and climbs out with .. writes only
    where it resolves, so the record folder gains nothing."""
    project = make_record_copy(tmp_path)
    before = tree_digest(project / "hw")
    report = run(project, project / "hw" / "new" / ".." / ".." / ".." / "out", calls=1)
    assert report.problems == []
    assert not (project / "hw" / "new").exists()
    assert tree_digest(project / "hw") == before
    assert (tmp_path / "out").is_dir()


def test_the_tree_digest_hashes_a_link_to_a_folder_and_stops_on_an_unreadable_folder(tmp_path: Path) -> None:
    project = make_record_copy(tmp_path)
    before = tree_digest(project / "hw")
    (project / "hw" / "linked").symlink_to("parts", target_is_directory=True)
    assert tree_digest(project / "hw") != before

    locked = project / "hw" / "locked"
    locked.mkdir()
    locked.chmod(0)
    try:
        with pytest.raises(SystemExit, match="can't be read"):
            tree_digest(project / "hw")
    finally:
        locked.chmod(0o755)


def test_the_tree_digest_changes_when_a_record_file_changes(tmp_path: Path) -> None:
    project = make_record_copy(tmp_path)
    before = tree_digest(project / "hw")

    (project / "hw" / "parts" / "bracket.yaml").write_text("id: other\n", encoding="utf-8")

    assert tree_digest(project / "hw") != before


def test_main_exits_zero_on_a_clean_run_and_prints_no_record_file_name(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = make_record_copy(tmp_path)

    assert main(["--record-copy", str(project), "--out", str(tmp_path / "out")]) == 0

    printed = capsys.readouterr().out
    assert "unchanged after the read tool: True" in printed
    assert "product.yaml" not in printed
    assert "bracket" not in printed
