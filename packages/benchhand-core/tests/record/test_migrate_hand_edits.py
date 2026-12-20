# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The dry run on the test project's forms that record version 3 can't read as written (bead bhn-k9lv): a
deprecated decision, `limits_mm` fit keys, bench and place steps, and `instructions` keys. Each test overlays a
trimmed fixture of the form on a copy of the lamp-arm prototype record and reads the service's own findings."""

from __future__ import annotations

import errno
import os
import re
import shutil
import tempfile
from pathlib import Path

import pytest
from benchhand_core.record.finding import Severity
from benchhand_core.record.formats import FormatError, parse_yaml
from benchhand_core.record.migrate import RULES, MigrationStatus, migrate, service
from benchhand_core.record.migrate import inventory as scanning

from .conftest import LAMP_ARM_HW

FIXTURES = Path(__file__).parent / "migrate_fixtures"
DECISION = "DR-005-print-the-petg-parts-in-house-on-a-bambu-lab-h2d.md"
RUNNING_FIT = "running_fit: {fit: 5 f7, hole: {PN: LMP-0008, feature: bore}"
WITH_LIMITS = (
    "running_fit: {fit: 5 f7, limits_mm: {hole: [5.05, 5.15], shaft: [4.97, 4.99], decision: DR-004}, "
    "hole: {PN: LMP-0008, feature: bore}"
)
NOTE_END = "diametral clearance 0.060/0.172 (cad-fits STK-101, DR-004)"
LIMITS_NOTE = "limits_mm hole 5.05 to 5.15, shaft 4.97 to 4.99, decision DR-004"


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    shutil.copytree(LAMP_ARM_HW, root / "hw")
    return root


def _with_operations(root: Path, operations: str) -> Path:
    """The project's assembly.yaml with its `operations:` section replaced by `operations`, which starts at the
    `operations:` line; every other section of the assembly reads as it did, so the file's own schema errors are
    the forms the test puts in."""
    assembly = root / "hw" / "assembly.yaml"
    head = assembly.read_text(encoding="utf-8").split("\noperations:\n")[0]
    assembly.write_text(f"{head}\n{operations[operations.index('operations:') :]}", encoding="utf-8")
    return assembly


def _overlay(root: Path, rule_id: str, name: str) -> list[str]:
    """Put the rule's trimmed `before/` file over the project's (an assembly's operations over the project's
    own assembly); the findings its fixture lists."""
    source = (FIXTURES / rule_id / "before" / "hw" / name).read_text(encoding="utf-8")
    if name == "assembly.yaml":
        _with_operations(root, source)
    else:
        (root / "hw" / name).write_text(source, encoding="utf-8")
    return (FIXTURES / rule_id / "findings.txt").read_text(encoding="utf-8").splitlines()


def _refusals(root: Path) -> list[str]:
    result = migrate(root)
    assert result.status == MigrationStatus.refused
    # the rule's finding stands for the file's own schema errors: nothing else refuses
    assert all(finding.severity != "error" for finding in result.remaining)
    assert all(finding.action for finding in result.refusals)
    return [f"error {f.code} {f.path} {f.pointer or ''}".rstrip() for f in result.refusals]


@pytest.mark.parametrize(
    ("rule_id", "name"),
    [
        ("fit-limits-mm", "interfaces.yaml"),
        ("assembly-bench-sub-build", "assembly.yaml"),
        ("assembly-place-retained-by", "assembly.yaml"),
    ],
)
def test_a_form_v3_cant_read_is_refused_with_one_finding_per_item(
    rule_id: str, name: str, tmp_path: Path
) -> None:
    root = _project(tmp_path)
    expected = _overlay(root, rule_id, name)
    assert _refusals(root) == expected


def test_limits_mm_is_refused_by_a_finding_that_names_the_hand_edit(tmp_path: Path) -> None:
    root = _project(tmp_path)
    interfaces = root / "hw" / "interfaces.yaml"
    interfaces.write_text(interfaces.read_text(encoding="utf-8").replace(RUNNING_FIT, WITH_LIMITS, 1))
    [refusal] = migrate(root).refusals
    assert (refusal.code, refusal.path, refusal.pointer, refusal.subject) == (
        "migrate.fit_limits_mm",
        "hw/interfaces.yaml",
        "/interfaces/0/limits/running_fit/limits_mm",
        "IF-001",
    )
    assert refusal.action == (
        "Set this fit's note to \"pin journal 5 f7 in the SPIROL CL8000 bore 5.05/5.15 (vendor limits, not ISO 286): "
        "diametral clearance 0.060/0.172 (cad-fits STK-101, DR-004); limits_mm hole 5.05/5.15, shaft 4.97/4.99 "
        '(DR-004)", which holds its limits and decision after any note it had, then delete the limits_mm key; the '
        "fit keeps its fit text. A sealed version that holds this fit reads it with that note. Then migrate again."
    )
    # the documented hand edit: the limits and the decision id go into the fit's note, limits_mm is deleted
    edited = interfaces.read_text(encoding="utf-8").replace(WITH_LIMITS, RUNNING_FIT, 1)
    assert NOTE_END in edited
    interfaces.write_text(edited.replace(NOTE_END, f"{NOTE_END}; {LIMITS_NOTE}", 1), encoding="utf-8")
    assert migrate(root).status == MigrationStatus.ready  # the documented hand edit clears the refusal
    fit = parse_yaml(interfaces.read_text(encoding="utf-8"))["interfaces"][0]["limits"]["running_fit"]
    assert "limits_mm" not in fit
    assert fit["fit"] == "5 f7"
    assert fit["note"].endswith(f"{NOTE_END}; {LIMITS_NOTE}")
    assert all(kept in fit["note"] for kept in ("5.05", "5.15", "4.97", "4.99", "DR-004"))


def test_limits_mm_in_an_extension_field_of_limits_is_no_fit_and_migrates_as_it_is(tmp_path: Path) -> None:
    """Only press_fit, running_fit and locating_fit are fits (contracts/record/interfaces.tsp): an extension field
    of limits is held as it is written, so the rule neither refuses it nor asks for a note."""
    root = _project(tmp_path)
    interfaces = root / "hw" / "interfaces.yaml"
    text = interfaces.read_text(encoding="utf-8")
    rotation = "      rotation_deg: [-10, 80]\n"
    assert text.count(rotation) == 1
    interfaces.write_text(
        text.replace(rotation, f"{rotation}      inspection: {{limits_mm: {{hole: [5.05, 5.15]}}}}\n"),
        encoding="utf-8",
    )
    result = migrate(root)
    assert (result.status, result.refusals) == (MigrationStatus.ready, ())


def test_a_bench_step_without_sub_build_is_refused_and_one_with_it_is_not(tmp_path: Path) -> None:
    root = _project(tmp_path)
    _overlay(root, "assembly-bench-sub-build", "assembly.yaml")
    refusals = migrate(root).refusals
    assert [(f.code, f.pointer, f.subject) for f in refusals] == [
        ("migrate.bench_sub_build", "/operations/0", "arm-bench"),
        ("migrate.bench_sub_build", "/operations/2", "pin-bench"),
    ]
    assert "Add sub_build: <id> to this step" in (refusals[0].action or "")


def test_a_scalar_retained_by_is_refused_with_its_list_form(tmp_path: Path) -> None:
    root = _project(tmp_path)
    _overlay(root, "assembly-place-retained-by", "assembly.yaml")
    [refusal] = migrate(root).refusals
    assert (refusal.code, refusal.pointer, refusal.subject) == (
        "migrate.retained_by_scalar",
        "/operations/0/retained_by",
        "place-pin",
    )
    assert refusal.action == (
        "Wrap the existing retained_by value in brackets, unchanged, to make it a list of one step id: "
        "retained_by: [<the value>]. Then migrate again."
    )


LONG_ID = "place-the-pin-before-the-ring-so-that-the-ring-seats-on-the-pin-journal"


def test_a_scalar_retained_by_names_no_id_and_is_refused_on_a_place_step_only(tmp_path: Path) -> None:
    """The advice copies no id (a long id was cut at 60 characters, `on` read as a bool once unquoted), and a
    kind that carries no retained_by gets no list advice."""
    root = _project(tmp_path)
    _overlay(root, "assembly-place-retained-by", "assembly.yaml")
    assembly = root / "hw" / "assembly.yaml"
    text = assembly.read_text(encoding="utf-8")
    assert len(LONG_ID) > 60
    edited = text.replace("retained_by: ring-base", f"retained_by: {LONG_ID}", 1)
    edited = edited.replace(
        '    instructions: ["Seat the ring in its groove."]', f"    retained_by: {LONG_ID}", 1
    )
    assert edited.count(f"retained_by: {LONG_ID}") == 2
    assembly.write_text(edited, encoding="utf-8")
    result = migrate(root)
    [refusal] = [f for f in result.refusals if f.code == "migrate.retained_by_scalar"]
    assert (refusal.code, refusal.pointer, refusal.subject) == (
        "migrate.retained_by_scalar",
        "/operations/0/retained_by",
        "place-pin",
    )
    assert LONG_ID not in (refusal.action or "")
    assert "[<the value>]" in (refusal.action or "")
    # the rule's finding stands for the scalar only: the illegal retained_by on the ring step is a schema error of its own
    assert [(f.code, f.path, f.pointer) for f in result.refusals] == [
        ("migrate.retained_by_scalar", "hw/assembly.yaml", "/operations/0/retained_by"),
        ("record.schema", "design/assembly.yaml", "/operations/3/kind"),
    ]


def _with_block(root: Path, block: str) -> tuple[Path, str]:
    """The retained-by fixture with the scalar of its first place step written as `block`."""
    _overlay(root, "assembly-place-retained-by", "assembly.yaml")
    assembly = root / "hw" / "assembly.yaml"
    text = assembly.read_text(encoding="utf-8").replace("    retained_by: ring-base\n", block, 1)
    assert block in text
    assembly.write_text(text, encoding="utf-8")
    return assembly, text


def test_a_block_scalar_retained_by_gets_advice_that_keeps_its_id(tmp_path: Path) -> None:
    """Brackets can't wrap `>-` and its id, so the advice for a block scalar rewrites it as a quoted flow scalar
    inside brackets, and the decoded string stays as it is."""
    root = _project(tmp_path)
    block = "    retained_by: >-\n      ring-base\n"
    assembly, text = _with_block(root, block)
    [refusal] = migrate(root).refusals
    assert refusal.code == "migrate.retained_by_scalar"
    action = refusal.action or ""
    assert "block scalar" in action
    assert 'retained_by: ["<the decoded string>"]' in action
    assert "[<the value>]" not in action
    assert "not a valid step id" not in f"{refusal.message} {action}"  # ring-base is one
    with pytest.raises(FormatError):  # the bracket-only advice, followed literally, is not YAML
        parse_yaml(text.replace(block, "    retained_by: [>-\n      ring-base]\n"))
    assembly.write_text(text.replace(block, '    retained_by: ["ring-base"]\n'), encoding="utf-8")
    assert "migrate.retained_by_scalar" not in {f.code for f in migrate(root).refusals}
    assert parse_yaml(assembly.read_text(encoding="utf-8"))["operations"][0]["retained_by"] == ["ring-base"]


def test_a_block_scalar_that_keeps_its_line_break_is_named_no_step_id_and_not_trimmed(tmp_path: Path) -> None:
    """`|` keeps the line break, so the decoded value is `ring-base` and a newline. The advice keeps that string,
    escaped, and the finding says that it is no step id; it never tells the user to drop a character."""
    root = _project(tmp_path)
    block = "    retained_by: |\n      ring-base\n"
    assembly, text = _with_block(root, block)
    assert parse_yaml(text)["operations"][0]["retained_by"] == "ring-base\n"
    [refusal] = [f for f in migrate(root).refusals if f.code == "migrate.retained_by_scalar"]
    action = refusal.action or ""
    assert "not a valid step id" in refusal.message
    assert "not a valid step id" in action
    assert "double-quoted flow scalar with YAML escapes" in action
    assert not any(word in action for word in ("without the line break", "trim", "remove"))
    # the advice followed literally keeps the decoded string, which the schema then judges
    kept = text.replace(block, '    retained_by: ["ring-base\\n"]\n')
    assert parse_yaml(kept)["operations"][0]["retained_by"] == ["ring-base\n"]
    assembly.write_text(kept, encoding="utf-8")
    assert [(f.code, f.pointer) for f in migrate(root).refusals] == [
        ("record.schema", "/operations/0/retained_by/0")
    ]


def test_a_plain_scalar_retained_by_keeps_the_bracket_advice(tmp_path: Path) -> None:
    root = _project(tmp_path)
    _overlay(root, "assembly-place-retained-by", "assembly.yaml")
    [refusal] = migrate(root).refusals
    assert "[<the value>]" in (refusal.action or "")
    assert "block scalar" not in (refusal.action or "")


def _fail_mkdtemp(*_args: object, **_kwargs: object) -> str:
    raise OSError(errno.ENOSPC, "No space left on device")


def _fail_copy(*_args: object, **_kwargs: object) -> None:
    raise OSError(errno.ENOSPC, "No space left on device")


@pytest.mark.parametrize(
    ("target", "replacement"),
    [(tempfile, _fail_mkdtemp), (scanning, _fail_copy)],
    ids=["mkdtemp", "copy"],
)
def test_a_copy_failure_is_reported_beside_the_refusals_already_known(
    target: object, replacement: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    _overlay(root, "fit-limits-mm", "interfaces.yaml")
    monkeypatch.setattr(target, "mkdtemp" if target is tempfile else "copy_for_validation", replacement)
    result = migrate(root)
    assert result.status == MigrationStatus.refused
    assert [(f.code, f.path) for f in result.refusals] == [
        ("migrate.fit_limits_mm", "hw/interfaces.yaml"),
        ("migrate.fit_limits_mm", "hw/interfaces.yaml"),
        ("migrate.copy_failed", "hw"),
    ]
    failure = result.refusals[-1]
    assert "ENOSPC" in failure.message
    assert failure.action


def test_one_dry_run_reports_a_rule_refusal_and_every_unretained_place_step(tmp_path: Path) -> None:
    """The test project's two forms at once: limits_mm in interfaces.yaml, and place steps with no
    retained_by in an assembly that reads."""
    root = _project(tmp_path)
    _overlay(root, "fit-limits-mm", "interfaces.yaml")
    assembly = root / "hw" / "assembly.yaml"
    text = assembly.read_text(encoding="utf-8").replace("kind: press_fit", "kind: place")
    assembly.write_text(text.replace("kind: heat_set", "kind: place"), encoding="utf-8")
    result = migrate(root)
    assert result.status == MigrationStatus.refused
    assert [(f.code, f.path, f.pointer) for f in result.refusals] == [
        ("migrate.fit_limits_mm", "hw/interfaces.yaml", "/interfaces/0/limits/running_fit/limits_mm"),
        ("migrate.fit_limits_mm", "hw/interfaces.yaml", "/interfaces/1/limits/locating_fit/limits_mm"),
        *(
            ("assembly.place_unretained", "design/assembly.yaml", f"/operations/{n}")
            for n in (0, 1, 2, 3, 5, 7)
        ),
    ]


def _snapshot_project(tmp_path: Path, *, keyed: bool = True) -> Path:
    """The test project's snapshot in one record: a decision with status deprecated, limits_mm fits, a bench step
    with no sub_build that opens a unit whose install is a place with no retained_by, a scalar retained_by, and
    place steps with no retained_by (the lamp arm's own press fits and heat sets, written as place steps). With
    `keyed` False the file is not keyed by hand: the bench step is one `assembly-bench-unit` would convert, but
    the lamp arm's `base_sub` lists its parts as a flow sequence, which the row can't edit."""
    root = _project(tmp_path)
    _overlay(root, "fit-limits-mm", "interfaces.yaml")
    source = (
        FIXTURES / "decision-deprecated" / "before" / "hw" / "decisions" / "DR-001-glue-the-pivot-pins.md"
    )
    shutil.copy(source, root / "hw" / "decisions" / DECISION)
    assembly = root / "hw" / "assembly.yaml"
    text = assembly.read_text(encoding="utf-8").replace("kind: press_fit", "kind: place")
    text = text.replace("kind: heat_set", "kind: place")
    text = text.replace(  # one bench step opens the unit that the first place step installs
        "operations:\n  - id: heat_set_base_bushing",
        "operations:\n  - id: bushing-bench\n    kind: bench\n    part: LMP-0008\n  - id: heat_set_base_bushing",
    )
    # the base pin is retained by the ring step that follows it, written as the prototype wrote it: one id
    text = text.replace(
        "    acceptance: {kind: standoff, features: [head_underside, hub_top_face]}\n",
        (
            "    acceptance: {kind: standoff, features: [head_underside, hub_top_face]}\n    retained_by: ring_base\n"
        ),
        1,
    )
    # a bench step that is already keyed: the file is keyed partly by hand, so `assembly-bench-unit` leaves it alone
    # and the first bench step is the refusal `migrate.bench_sub_build`, as the hand edit names it
    if keyed:
        text += "  - id: arm-bench\n    kind: bench\n    part: LMP-0002\n    sub_build: arm_sub\n"
    assembly.write_text(text, encoding="utf-8")
    return root


def test_one_dry_run_of_the_snapshot_reports_every_refusal_and_every_unretained_place_step(
    tmp_path: Path,
) -> None:
    """The snapshot's forms at once, so no one refusal hides another form's findings: a deprecated decision, two
    limits_mm fits, a bench step with no sub_build, a scalar retained_by, and the place steps with no retained_by
    (the unit's install by the unit rule, the lamp arm's parts by the product role)."""
    result = migrate(_snapshot_project(tmp_path))
    assert result.status == MigrationStatus.refused
    assert sorted((f.code, f.path, f.pointer) for f in result.refusals) == sorted(
        [
            ("migrate.deprecated_status", f"hw/decisions/{DECISION}", "/status"),
            ("migrate.fit_limits_mm", "hw/interfaces.yaml", "/interfaces/0/limits/running_fit/limits_mm"),
            ("migrate.fit_limits_mm", "hw/interfaces.yaml", "/interfaces/1/limits/locating_fit/limits_mm"),
            ("migrate.bench_sub_build", "hw/assembly.yaml", "/operations/0"),
            ("migrate.retained_by_scalar", "hw/assembly.yaml", "/operations/4/retained_by"),
            *(
                ("assembly.place_unretained", "design/assembly.yaml", f"/operations/{n}")
                for n in (1, 2, 3, 6, 8)
            ),
        ]
    )


def test_a_bench_layout_refusal_does_not_hide_the_unretained_place_steps(tmp_path: Path) -> None:
    """The snapshot with its bench step unkeyed: `assembly-bench-unit` refuses the flow sequence of `base_sub`'s
    parts (`migrate.unsupported_layout`), and the dry run still validates the assembly as the hand edits would
    leave it, so the independent `assembly.place_unretained` errors are reported beside the refusals."""
    result = migrate(_snapshot_project(tmp_path, keyed=False))
    assert result.status == MigrationStatus.refused
    assert sorted((f.code, f.path, f.pointer) for f in result.refusals) == sorted(
        [
            ("migrate.deprecated_status", f"hw/decisions/{DECISION}", "/status"),
            ("migrate.fit_limits_mm", "hw/interfaces.yaml", "/interfaces/0/limits/running_fit/limits_mm"),
            ("migrate.fit_limits_mm", "hw/interfaces.yaml", "/interfaces/1/limits/locating_fit/limits_mm"),
            ("migrate.unsupported_layout", "hw/assembly.yaml", "/subassemblies/0/parts"),
            ("migrate.retained_by_scalar", "hw/assembly.yaml", "/operations/4/retained_by"),
            *(
                ("assembly.place_unretained", "design/assembly.yaml", f"/operations/{n}")
                for n in (1, 2, 3, 6, 8)
            ),
        ]
    )


def test_a_deprecated_decision_without_a_replacement_is_refused_naming_the_statuses_to_pick(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    source = FIXTURES / "decision-deprecated" / "before" / "hw" / "decisions"
    shutil.copy(source / "DR-001-glue-the-pivot-pins.md", root / "hw" / "decisions" / DECISION)
    [refusal] = migrate(root).refusals
    assert (refusal.code, refusal.path, refusal.pointer) == (
        "migrate.deprecated_status",
        f"hw/decisions/{DECISION}",
        "/status",
    )
    assert refusal.action == (
        "Set status to accepted, rejected, or superseded with superseded-by: [DR-###] naming its "
        "replacement, then migrate again."
    )


def test_instructions_on_every_step_migrate_with_no_finding(tmp_path: Path) -> None:
    root = _project(tmp_path)
    assembly = root / "hw" / "assembly.yaml"
    head, tail = assembly.read_text(encoding="utf-8").split("\noperations:\n")
    tail, count = re.subn(
        r"^(    kind: .*\n)", r'\1    instructions: ["Do this step by hand."]\n', tail, flags=re.M
    )
    assert count == len(re.findall(r"^  - id: ", tail, flags=re.M)) == 9
    text = f"{head}\noperations:\n{tail}"
    assembly.write_text(text, encoding="utf-8")
    result = migrate(root)
    assert (result.status, result.findings, result.remaining) == (MigrationStatus.ready, (), ())


def test_every_hand_edit_rule_leaves_the_text_as_it_was() -> None:
    """These rows convert nothing (migrate is deprecated, 003-Q4): a refused file keeps its bytes."""
    ids = {"fit-limits-mm", "assembly-bench-sub-build", "assembly-place-retained-by"}
    rules = [rule for rule in RULES if rule.id in ids]
    assert len(rules) == 3
    for rule in rules:
        name = Path(rule.documents[0]).name
        text = (FIXTURES / rule.id / "before" / "hw" / name).read_text(encoding="utf-8")
        rewrite = rule.run(f"hw/{name}", text)
        assert rewrite.text == text
        assert rewrite.findings


def test_a_dry_run_leaves_a_linked_assembly_and_its_target_as_they_were(tmp_path: Path) -> None:
    """hw/assembly.yaml is a link to another file of the record, and the assembly holds a scalar retained_by, so
    the dry run writes a probe assembly into its copy. The copy holds no link, so that write reaches neither the
    link nor the file it points to."""
    root = _project(tmp_path)
    assembly = _with_operations(
        root,
        (FIXTURES / "assembly-place-retained-by" / "before" / "hw" / "assembly.yaml").read_text(
            encoding="utf-8"
        ),
    )
    target = root / "hw" / "sources" / "assembly.yaml"
    target.parent.mkdir()
    shutil.move(assembly, target)
    assembly.symlink_to(Path("sources") / "assembly.yaml")
    before, link = target.read_bytes(), os.readlink(assembly)
    result = migrate(root)
    assert "migrate.retained_by_scalar" in {f.code for f in result.refusals}
    assert target.read_bytes() == before
    assert assembly.is_symlink()
    assert os.readlink(assembly) == link


def _both_faults(root: Path, *, ring_fault: bool) -> None:
    """The lamp arm's press fits and heat sets written as place steps with no retained_by, one of them with a
    scalar retained_by, and, when `ring_fault`, a retained_by on a ring step that no hand edit names, so that the
    assembly still doesn't read once the hand edits are made."""
    assembly = root / "hw" / "assembly.yaml"
    text = assembly.read_text(encoding="utf-8").replace("kind: press_fit", "kind: place")
    text = text.replace("kind: heat_set", "kind: place")
    pin = "    acceptance: {kind: standoff, features: [head_underside, hub_top_face]}\n"
    assert text.count(pin) == 1
    text = text.replace(pin, f"{pin}    retained_by: ring_base\n")
    if ring_fault:
        ring = "  - id: ring_head\n    kind: retaining_ring\n"
        assert text.count(ring) == 1
        text = text.replace(ring, f"{ring}    retained_by: [press_head_pin]\n")
    assembly.write_text(text, encoding="utf-8")


def test_an_assembly_that_still_doesnt_read_once_edited_says_its_place_steps_went_unchecked(
    tmp_path: Path,
) -> None:
    """Without the ring step's fault the probe reports the unretained place steps; with it, the probe's assembly
    doesn't read, so the dry run says that it checked no place step and why, and keeps the first copy's
    findings."""
    scalar = ("migrate.retained_by_scalar", "hw/assembly.yaml", "/operations/3/retained_by")
    alone = _project(tmp_path / "alone")
    _both_faults(alone, ring_fault=False)
    result = migrate(alone)
    assert [(f.code, f.path, f.pointer) for f in result.refusals] == [
        scalar,
        *(("assembly.place_unretained", "design/assembly.yaml", f"/operations/{n}") for n in (0, 1, 2, 5, 7)),
    ]
    assert "migrate.placement_unchecked" not in {f.code for f in result.findings}
    root = _project(tmp_path / "both")
    _both_faults(root, ring_fault=True)
    result = migrate(root)
    assert result.status == MigrationStatus.refused
    [schema] = [f for f in result.refusals if f.code == "record.schema"]
    assert [(f.code, f.path, f.pointer) for f in result.refusals] == [
        scalar,
        ("record.schema", "design/assembly.yaml", schema.pointer),
    ]
    assert (schema.pointer or "").startswith("/operations/8")
    [note] = [f for f in result.findings if f.code == "migrate.placement_unchecked"]
    assert (note.severity, note.path) == (Severity.info, "hw/assembly.yaml")
    assert "not checked" in note.message
    assert f"record.schema at {schema.pointer}" in note.message


def test_a_lone_surrogate_in_the_assembly_says_its_place_steps_went_unchecked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An escaped lone surrogate reads, but the probe can't write it as UTF-8: the dry run skips the probe with a
    note, keeps the first copy's schema error for the surrogate, and leaves no temporary directory."""
    temporary = tmp_path / "tmp"
    temporary.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temporary))
    root = _project(tmp_path)
    _overlay(root, "assembly-place-retained-by", "assembly.yaml")
    assembly = root / "hw" / "assembly.yaml"
    text = assembly.read_text(encoding="utf-8")
    assembly.write_text(text.replace('["Seat the ring in its groove."]', '["\\ud800"]', 1), encoding="utf-8")
    assert parse_yaml(assembly.read_text(encoding="utf-8"))["operations"][3]["instructions"] == ["\ud800"]
    result = migrate(root)
    assert result.status == MigrationStatus.refused
    assert [(f.code, f.path, f.pointer) for f in result.refusals] == [
        ("migrate.retained_by_scalar", "hw/assembly.yaml", "/operations/0/retained_by"),
        ("record.schema", "design/assembly.yaml", "/operations/3/instructions/0"),
    ]
    [note] = [f for f in result.findings if f.code == "migrate.placement_unchecked"]
    assert note.severity == Severity.info
    assert "surrogate" in note.message
    assert list(temporary.iterdir()) == []


def test_the_validation_copy_is_removed_when_its_validation_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    temporary = tmp_path / "tmp"
    temporary.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temporary))

    def broken(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("the validator broke")

    monkeypatch.setattr(service, "validate", broken)
    with pytest.raises(RuntimeError, match="the validator broke"):
        migrate(_project(tmp_path))
    assert list(temporary.iterdir()) == []


def test_a_fit_with_another_undeclared_key_beside_limits_mm_keeps_its_schema_error(tmp_path: Path) -> None:
    """The schema error names the fit, not its keys, so the limits_mm refusal stands for it only when limits_mm is
    the fit's one undeclared key."""
    root = _project(tmp_path)
    interfaces = root / "hw" / "interfaces.yaml"
    other = WITH_LIMITS.replace("hole: {PN", "tolerance_class: m, hole: {PN", 1)
    interfaces.write_text(
        interfaces.read_text(encoding="utf-8").replace(RUNNING_FIT, other, 1), encoding="utf-8"
    )
    assert [(f.code, f.path, f.pointer) for f in migrate(root).refusals] == [
        ("migrate.fit_limits_mm", "hw/interfaces.yaml", "/interfaces/0/limits/running_fit/limits_mm"),
        ("record.schema", "design/interfaces.yaml", "/interfaces/0/limits/running_fit"),
    ]


def test_a_readable_decision_that_shares_a_deprecated_decisions_id_keeps_its_reference_finding(
    tmp_path: Path,
) -> None:
    """The deprecated DR-005 stands only for the references that find no readable DR-005. A readable DR-005 that
    names itself is another fault, and its finding stays."""
    root = _project(tmp_path)
    decisions = root / "hw" / "decisions"
    readable = decisions / DECISION
    text = readable.read_text(encoding="utf-8")
    readable.write_text(
        text.replace("status: accepted\n", "status: superseded\nsuperseded-by:\n- DR-005\n", 1),
        encoding="utf-8",
    )
    source = (
        FIXTURES / "decision-deprecated" / "before" / "hw" / "decisions" / "DR-001-glue-the-pivot-pins.md"
    )
    shutil.copy(source, decisions / "DR-005-glue-the-pivot-pins.md")
    assert [(f.code, f.path, f.pointer, f.message) for f in migrate(root).refusals] == [
        (
            "migrate.deprecated_status",
            "hw/decisions/DR-005-glue-the-pivot-pins.md",
            "/status",
            ("status deprecated has no record version 3 counterpart, and the file names no superseded-by"),
        ),
        ("decision.reference", f"design/decisions/{DECISION}", "/superseded_by/0", "DR-005 names itself"),
    ]
