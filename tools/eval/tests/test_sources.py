# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The eval inventory's source parsers and `just eval-inventory` (spec 017 FR-006 to FR-008, research R13)."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from release_eval.cli import INVENTORY_FILE, REPO_ROOT, SCHEMA_FILE, run_inventory
from release_eval.sources import (
    GAP_SKILLS,
    InventoryError,
    build_inventory,
    design_plan_items,
    register_items,
    skill_items,
    spec_items,
)

PLAN_TABLE_COMMIT = "4eab4a7c"
"""The commit whose spec headings and bullets plan.md's per-spec table counts."""

SPEC = """\
# Feature Specification: A fixture

## User Scenarios & Testing

### User Story 1 - The first story (Priority: P1)

A paragraph.

**Acceptance Scenarios**:

1. **Given** a start, **When** it runs, **Then** it ends.
2. **Given** a second start,
   **When** it runs, **Then** it ends again.

### User Story 2 - The second story (Priority: P2)

**Acceptance Scenarios**:

1. **Given** a third start, **When** it runs, **Then** it ends.

### Edge Cases

- The first edge case.
- The second edge case, with a
  wrapped line.

## Requirements

- **FR-001**: The system MUST do the first thing.
- **FR-002**: The system MUST do the second thing. Superseded by FR-001 (bead x). History: "the old words".

- **FR-003**: The system MUST keep three limits:
  - a first limit: a fixed 64 (bead y). History: this was a fixed 32, which was unreachable;
  - a second limit: a fixed 10 seconds.

- **SC-001**: The first measurable outcome.
"""


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def write_spec(root: Path, text: str = SPEC, number: str = "001") -> None:
    folder = root / "specs" / f"{number}-fixture"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "spec.md").write_text(text, encoding="utf-8")


def spec_by_id(root: Path) -> dict[str, dict]:
    return {item["id"]: item for item in spec_items(root, 1)}


def line_of(prefix: str, text: str = SPEC) -> int:
    """The 1-based line of the first line of `text` that starts with `prefix`."""
    return next(n for n, line in enumerate(text.splitlines(), start=1) if line.startswith(prefix))


def test_sources_each_spec_kind_gives_one_item_with_its_id_line_and_digest(tmp_path: Path) -> None:
    write_spec(tmp_path)
    found = spec_by_id(tmp_path)
    file = "specs/001-fixture/spec.md"
    edge_two = "The second edge case, with a wrapped line."
    expected = {
        "S001-US1": ("user-story", "### User Story 1", "User Story 1 - The first story (Priority: P1)"),
        "S001-US1-AS1": (
            "acceptance-scenario",
            "1. **Given** a start",
            "**Given** a start, **When** it runs, **Then** it ends.",
        ),
        "S001-US1-AS2": (
            "acceptance-scenario",
            "2. **Given** a second start",
            "**Given** a second start, **When** it runs, **Then** it ends again.",
        ),
        "S001-US2": ("user-story", "### User Story 2", "User Story 2 - The second story (Priority: P2)"),
        "S001-US2-AS1": (
            "acceptance-scenario",
            "1. **Given** a third start",
            "**Given** a third start, **When** it runs, **Then** it ends.",
        ),
        f"S001-EDGE-2-{sha(edge_two)[:6]}": ("edge-case", "- The second edge case", edge_two),
        "S001-FR-001": ("fr", "- **FR-001**", "**FR-001**: The system MUST do the first thing."),
        "S001-SC-001": ("sc", "- **SC-001**", "**SC-001**: The first measurable outcome."),
    }
    for item_id, (kind, start, text) in expected.items():
        source = found[item_id]["source"]
        assert (source["kind"], source["file"], source["spec"]) == (kind, file, "001"), item_id
        assert source["line"] == line_of(start), item_id
        assert source["text"] == text, item_id
        assert source["text_sha256"] == sha(text), item_id
    assert sorted(found) == sorted(
        [*expected, "S001-EDGE-1-" + sha("The first edge case.")[:6], "S001-FR-002", "S001-FR-003"]
    )
    assert not any(item["report_only"] for item in found.values())


def test_sources_a_superseded_item_digest_ignores_its_history_part(tmp_path: Path) -> None:
    write_spec(tmp_path)
    before = spec_by_id(tmp_path)["S001-FR-002"]["source"]
    assert before["text"] == "**FR-002**: The system MUST do the second thing. Superseded by FR-001 (bead x)."
    reworded = SPEC.replace('"the old words"', '"quite other words, kept as history"')
    write_spec(tmp_path, reworded)
    assert spec_by_id(tmp_path)["S001-FR-002"]["source"]["text_sha256"] == before["text_sha256"]
    edited = SPEC.replace("do the second thing.", "do the second thing, now.")
    write_spec(tmp_path, edited)
    assert spec_by_id(tmp_path)["S001-FR-002"]["source"]["text_sha256"] != before["text_sha256"]


def test_sources_a_history_note_without_a_superseded_marker_is_not_in_the_digest(tmp_path: Path) -> None:
    write_spec(tmp_path)
    before = spec_by_id(tmp_path)["S001-FR-003"]["source"]
    kept = "**FR-003**: The system MUST keep three limits: - a first limit: a fixed 64 (bead y). "
    assert before["text"] == kept + "- a second limit: a fixed 10 seconds."
    assert before["text_sha256"] == sha(before["text"])
    reworded = SPEC.replace("this was a fixed 32, which was unreachable", "this was something else")
    write_spec(tmp_path, reworded)
    assert spec_by_id(tmp_path)["S001-FR-003"]["source"]["text_sha256"] == before["text_sha256"]
    edited = SPEC.replace("a fixed 10 seconds", "a fixed 20 seconds")
    write_spec(tmp_path, edited)
    assert spec_by_id(tmp_path)["S001-FR-003"]["source"]["text_sha256"] != before["text_sha256"]


QUOTED_HISTORY = """\
# Feature Specification: A fixture

## Requirements

- **FR-001**: The candidate is eligible when it is final. Superseded by FR-002 (bead z). History: "The
  candidate is eligible." Each of these MUST give a refusal:
  - a conditional candidate;
  - a candidate the report doesn't list.
"""


def test_sources_a_quoted_history_note_ends_at_its_closing_quote(tmp_path: Path) -> None:
    write_spec(tmp_path, QUOTED_HISTORY)
    before = spec_by_id(tmp_path)["S001-FR-001"]["source"]
    current = (
        "**FR-001**: The candidate is eligible when it is final. Superseded by FR-002 (bead z). "
        "Each of these MUST give a refusal: - a conditional candidate; - a candidate the report doesn't list."
    )
    assert before["text"] == current
    assert before["text_sha256"] == sha(current)
    write_spec(tmp_path, QUOTED_HISTORY.replace('"The\n  candidate is eligible."', '"Old words."'))
    assert spec_by_id(tmp_path)["S001-FR-001"]["source"]["text_sha256"] == before["text_sha256"]
    for edit in ("Each of these MUST give", "a conditional candidate"):
        write_spec(tmp_path, QUOTED_HISTORY.replace(edit, edit + " now"))
        assert spec_by_id(tmp_path)["S001-FR-001"]["source"]["text_sha256"] != before["text_sha256"]


@pytest.mark.parametrize(
    ("note", "after"),
    [
        ('History: "MUST NOT change the others" held\n  without that condition.', ""),
        (
            'History: "MUST report "not compared" when a side has none". (Source: a test.)',
            "(Source: a test.)",
        ),
        ('History: "and a stray file", for both modes. (Source: a test.)', "(Source: a test.)"),
        ('History: "One old sentence." and "A second. Old sentence." (Source: C1.)', "(Source: C1.)"),
        ('History: "Old words (FR-045)." Current words.', "Current words."),
        ("History: it was one rule. It replaced a value. It also set a mode.", ""),
        (
            'History, superseded by bhn-mol-zg6.8: "A call answers in under 200 ms." Current words.',
            "Current words.",
        ),
        ('\n  History, superseded by bhn-mol-zg6.8: "A call answers in under 200 ms."', ""),
    ],
)
def test_sources_a_history_note_ends_at_its_sentence_outside_quotes(
    tmp_path: Path, note: str, after: str
) -> None:
    write_spec(tmp_path, f"## Requirements\n\n- **FR-001**: Current rule. {note}\n")
    text = spec_by_id(tmp_path)["S001-FR-001"]["source"]["text"]
    assert text == " ".join(f"**FR-001**: Current rule. {after}".split())


def test_sources_reordering_two_edge_cases_changes_their_ids(tmp_path: Path) -> None:
    write_spec(tmp_path)
    first = {i for i in spec_by_id(tmp_path) if "EDGE" in i}
    swapped = SPEC.replace("- The first edge case.\n", "- @@\n").replace(
        "- The second edge case, with a\n  wrapped line.\n", "- The first edge case.\n"
    )
    swapped = swapped.replace("- @@\n", "- The second edge case, with a\n  wrapped line.\n")
    write_spec(tmp_path, swapped)
    second = {i for i in spec_by_id(tmp_path) if "EDGE" in i}
    assert len(first) == len(second) == 2
    assert first.isdisjoint(second)


def test_sources_register_design_plan_and_skill_items_come_from_their_files(tmp_path: Path) -> None:
    register = tmp_path / "docs/migration/issue-register.yaml"
    register.parent.mkdir(parents=True)
    register.write_text(
        "design_rules:\n  - id: RULE-01\n    rule: x\nissues:\n  - id: IR-001\n    title: The first\n"
        "      issue.\n  - id: IR-002\n    title: The second issue.\n",
        encoding="utf-8",
    )
    plan = tmp_path / "docs/design-plan.md"
    plan.write_text(
        "## Before\n\n- not counted\n\n## Verification\n\n- **One.** First.\n  - Nested.\n"
        "  wrapped on.\n- Two.\n\n## After\n\n- not counted\n",
        encoding="utf-8",
    )
    tests = tmp_path / "reference/skills/cad-fits/tests"
    tests.mkdir(parents=True)
    (tests / "test_fits.py").write_text("", encoding="utf-8")
    (tests / "helper.py").write_text("", encoding="utf-8")
    registered = {i["id"]: i["source"] for i in register_items(tmp_path)}
    assert registered["R-IR-001"]["line"] == 5
    assert registered["R-IR-001"]["text"] == "The first issue."
    assert registered["R-IR-001"]["text_sha256"] == sha("The first issue.")
    assert sorted(registered) == ["R-IR-001", "R-IR-002"]
    bullets = {i["id"]: i["source"] for i in design_plan_items(tmp_path)}
    assert sorted(bullets) == ["D-VER-01", "D-VER-02", "D-VER-03"]
    assert bullets["D-VER-02"]["line"] == 8
    assert bullets["D-VER-02"]["text"] == "Nested. wrapped on."
    assert bullets["D-VER-02"]["text_sha256"] == sha("Nested. wrapped on.")
    skills = {i["id"]: i for i in skill_items(tmp_path)}
    assert sorted(skills) == ["P-cad-fits-test_fits", "P-cad-review-dfm", "P-cad-review-mech"]
    module = skills["P-cad-fits-test_fits"]["source"]
    assert module["file"] == "reference/skills/cad-fits/tests/test_fits.py"
    assert module["line"] == 1
    assert module["text_sha256"] == sha("reference/skills/cad-fits/tests/test_fits.py")
    assert [skills[f"P-{name}"]["report_only"] for name in GAP_SKILLS] == [True, True]


def test_sources_two_items_with_one_id_are_refused(tmp_path: Path) -> None:
    write_spec(tmp_path, SPEC + "\n- **SC-001**: A repeated id.\n")
    for number in range(2, 17):
        write_spec(tmp_path, SPEC.replace("- **FR-900**", "- **FR-901**"), f"{number:03d}")
    with pytest.raises(InventoryError, match="S001-SC-001"):
        build_committed_like(tmp_path)


def build_committed_like(root: Path) -> dict:
    """The full inventory over a fixture root that borrows the committed register, plan and skills."""
    for name in ("docs", "reference"):
        (root / name).symlink_to(REPO_ROOT / name)
    return build_inventory(root)


def committed() -> dict:
    return json.loads((REPO_ROOT / INVENTORY_FILE).read_text(encoding="utf-8"))


def test_sources_the_committed_file_is_current_and_valid() -> None:
    schema = json.loads((REPO_ROOT / SCHEMA_FILE).read_text(encoding="utf-8"))
    assert list(Draft202012Validator(schema).iter_errors(committed())) == []
    assert "is current" in run_inventory(REPO_ROOT, check=True)


def test_sources_check_fails_after_one_fr_bullet_of_a_spec_is_edited(tmp_path: Path) -> None:
    shutil.copytree(REPO_ROOT / "specs", tmp_path / "specs")
    for name in ("docs", "reference", "tools"):
        (tmp_path / name).symlink_to(REPO_ROOT / name)
    run_inventory(tmp_path, check=True)
    spec = next((tmp_path / "specs").glob("013-*/spec.md"))
    text = spec.read_text(encoding="utf-8")
    assert "- **FR-001**: " in text
    spec.write_text(text.replace("- **FR-001**: ", "- **FR-001**: An extra word. ", 1), encoding="utf-8")
    with pytest.raises(InventoryError, match=r"out of date: S013-FR-001"):
        run_inventory(tmp_path, check=True)


def test_sources_check_passes_after_a_blank_line_moves_every_item_of_a_spec(tmp_path: Path) -> None:
    shutil.copytree(REPO_ROOT / "specs", tmp_path / "specs")
    for name in ("docs", "reference", "tools"):
        (tmp_path / name).symlink_to(REPO_ROOT / name)
    spec = next((tmp_path / "specs").glob("013-*/spec.md"))
    spec.write_text("\n" + spec.read_text(encoding="utf-8"), encoding="utf-8")
    assert "is current" in run_inventory(tmp_path, check=True)


def writable_checkout(root: Path) -> Path:
    """A fixture root whose committed inventory can be edited: `tools/eval/inventory` is a copy and the rest of
    the checkout is borrowed. Returns the copied inventory file."""
    shutil.copytree(REPO_ROOT / "specs", root / "specs")
    for name in ("docs", "reference"):
        (root / name).symlink_to(REPO_ROOT / name)
    (root / "tools" / "eval").mkdir(parents=True)
    for entry in (REPO_ROOT / "tools").iterdir():
        if entry.name != "eval":
            (root / "tools" / entry.name).symlink_to(entry)
    for entry in (REPO_ROOT / "tools" / "eval").iterdir():
        if entry.name != "inventory":
            (root / "tools" / "eval" / entry.name).symlink_to(entry)
    shutil.copytree(REPO_ROOT / "tools" / "eval" / "inventory", root / "tools" / "eval" / "inventory")
    return root / INVENTORY_FILE


def edit_committed(target: Path, edit: Callable[[dict], None]) -> None:
    data = json.loads(target.read_text(encoding="utf-8"))
    edit(data)
    target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def spec_item(data: dict) -> dict:
    return next(item for item in data["items"] if item["source"]["kind"] == "fr")


def test_sources_check_passes_before_the_committed_copy_is_edited(tmp_path: Path) -> None:
    writable_checkout(tmp_path)
    assert "is current" in run_inventory(tmp_path, check=True)


def test_sources_check_passes_when_a_committed_line_differs_but_is_valid(tmp_path: Path) -> None:
    target = writable_checkout(tmp_path)
    edit_committed(target, lambda data: spec_item(data)["source"].update(line=99999))
    assert "is current" in run_inventory(tmp_path, check=True)


@pytest.mark.parametrize("damage", ["missing", "zero"])
def test_sources_check_fails_when_a_spec_item_has_no_valid_line(tmp_path: Path, damage: str) -> None:
    target = writable_checkout(tmp_path)

    def edit(data: dict) -> None:
        source = spec_item(data)["source"]
        if damage == "missing":
            del source["line"]
        else:
            source["line"] = 0

    edit_committed(target, edit)
    with pytest.raises(
        InventoryError, match=r"breaks .*case-inventory\.schema\.json.*run `just eval-inventory`"
    ):
        run_inventory(tmp_path, check=True)


def test_sources_check_fails_when_a_spec_item_has_a_null_line(tmp_path: Path) -> None:
    target = writable_checkout(tmp_path)
    edit_committed(target, lambda data: spec_item(data)["source"].update(line=None))
    with pytest.raises(InventoryError, match=r"out of date: S001-FR-001; run `just eval-inventory`"):
        run_inventory(tmp_path, check=True)


def test_sources_check_fails_with_a_hint_when_a_source_is_not_an_object(tmp_path: Path) -> None:
    target = writable_checkout(tmp_path)
    edit_committed(target, lambda data: spec_item(data).update(source=None))
    with pytest.raises(InventoryError, match=r"run `just eval-inventory`"):
        run_inventory(tmp_path, check=True)


def test_sources_check_fails_with_a_hint_when_the_committed_file_is_not_json(tmp_path: Path) -> None:
    target = writable_checkout(tmp_path)
    target.write_text("{not json", encoding="utf-8")
    with pytest.raises(InventoryError, match=r"not valid JSON.*run `just eval-inventory`"):
        run_inventory(tmp_path, check=True)


def test_sources_skill_items_are_one_per_test_module_plus_two_gap_items() -> None:
    skills = [i for i in committed()["items"] if i["source"]["kind"] == "skill"]
    modules = sorted((REPO_ROOT / "reference/skills").glob("*/tests/test_*.py"))
    assert len(modules) == 114
    assert len(skills) == len(modules) + 2
    expected = {f"P-{m.parts[-3]}-{m.stem}" for m in modules}
    assert {i["id"] for i in skills if not i["report_only"]} == expected
    gaps = [i for i in skills if i["report_only"]]
    assert sorted(i["id"] for i in gaps) == ["P-cad-review-dfm", "P-cad-review-mech"]
    assert {i["source"]["ref"] for i in gaps} == set(GAP_SKILLS)


def test_sources_the_register_count_equals_the_ids_in_the_register() -> None:
    register = (REPO_ROOT / "docs/migration/issue-register.yaml").read_text(encoding="utf-8")
    ids = re.findall(r"^  - id: (IR-\d+)$", register, re.MULTILINE)
    items = [i for i in committed()["items"] if i["source"]["kind"] == "register"]
    assert len(items) == len(ids) == 247
    assert [i["id"] for i in items] == [f"R-{i}" for i in ids]


def plan_table() -> dict[str, list[int]]:
    plan = (REPO_ROOT / "specs/017-release-eval-fuzz/plan.md").read_text(encoding="utf-8")
    rows = re.findall(r"^\| (\d{3}) [^|]+((?:\| \d+ ){5})\|", plan, re.MULTILINE)
    return {number: [int(n) for n in counts.split("|") if n.strip()] for number, counts in rows}


def unchanged_since_table_commit(number: str) -> bool:
    git = ["git", "-C", str(REPO_ROOT)]
    if subprocess.run([*git, "cat-file", "-e", PLAN_TABLE_COMMIT], capture_output=True).returncode != 0:
        pytest.skip(f"{PLAN_TABLE_COMMIT} is not in this clone; CI fetches the full history")
    diff = subprocess.run([*git, "diff", "--quiet", PLAN_TABLE_COMMIT, "--", f"specs/{number}-*/spec.md"])
    return diff.returncode == 0


def test_sources_per_spec_counts_equal_the_plan_table_where_the_spec_is_unchanged() -> None:
    table = plan_table()
    assert sorted(table) == [f"{n:03d}" for n in range(1, 17)]
    summary = committed()["summary"]["specs"]
    compared = [n for n in table if unchanged_since_table_commit(n)]
    assert compared  # at least one spec is compared; the set shrinks as specs are amended
    for number in compared:
        counts = summary[number]
        got = [counts[k] for k in ("stories", "scenarios", "edge_cases", "frs", "scs")]
        assert got == table[number], number


def test_sources_no_path_outside_the_checkout_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    read: list[Path] = []
    original = Path.read_text

    def recording(self: Path, *args: object, **kwargs: object) -> str:
        read.append(self.resolve())
        return original(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setenv("BENCHHAND_REFERENCE_DIR", "/nonexistent/prototype")
    monkeypatch.setattr(Path, "read_text", recording)
    data = build_inventory(REPO_ROOT)
    root = REPO_ROOT.resolve()
    assert read
    assert all(path.is_relative_to(root) for path in read)
    files = {i["source"]["file"] for i in data["items"] if i["source"]["file"]}
    assert all((root / f).is_file() and not f.startswith(("/", "..")) for f in files)
