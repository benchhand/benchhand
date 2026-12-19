# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The dry run on the test project's forms that record version 3 can't read as written (bead bhn-k9lv): a
deprecated decision, `limits_mm` fit keys, bench and place steps, and `instructions` keys. Each test overlays a
trimmed fixture of the form on a copy of the lamp-arm prototype record and reads the service's own findings."""

from __future__ import annotations

import errno
import re
import shutil
import tempfile
from pathlib import Path

import pytest
from benchhand_core.record.formats import FormatError, parse_yaml
from benchhand_core.record.migrate import RULES, MigrationStatus, migrate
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
        "Copy the hole and shaft limits and the decision id from limits_mm into this fit's note, then delete "
        "the limits_mm key; the fit keeps its fit text. Then migrate again."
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


def test_a_block_scalar_retained_by_gets_advice_that_keeps_its_id(tmp_path: Path) -> None:
    """Brackets can't wrap `>-` and its id, so the advice for a block scalar rewrites it as a quoted flow scalar
    inside brackets, and the id's characters stay as written."""
    root = _project(tmp_path)
    _overlay(root, "assembly-place-retained-by", "assembly.yaml")
    assembly = root / "hw" / "assembly.yaml"
    block = "    retained_by: >-\n      ring-base\n"
    text = assembly.read_text(encoding="utf-8").replace("    retained_by: ring-base\n", block, 1)
    assert block in text
    assembly.write_text(text, encoding="utf-8")
    [refusal] = migrate(root).refusals
    assert refusal.code == "migrate.retained_by_scalar"
    action = refusal.action or ""
    assert "block scalar" in action
    assert 'retained_by: ["<the id>"]' in action
    assert "[<the value>]" not in action
    with pytest.raises(FormatError):  # the bracket-only advice, followed literally, is not YAML
        parse_yaml(text.replace(block, "    retained_by: [>-\n      ring-base]\n"))
    assembly.write_text(text.replace(block, '    retained_by: ["ring-base"]\n'), encoding="utf-8")
    assert "migrate.retained_by_scalar" not in {f.code for f in migrate(root).refusals}
    assert parse_yaml(assembly.read_text(encoding="utf-8"))["operations"][0]["retained_by"] == ["ring-base"]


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
    assert "No space left on device" in failure.message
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


def _snapshot_project(tmp_path: Path) -> Path:
    """The test project's snapshot in one record: a decision with status deprecated, limits_mm fits, a bench step
    with no sub_build that opens a unit whose install is a place with no retained_by, a scalar retained_by, and
    place steps with no retained_by (the lamp arm's own press fits and heat sets, written as place steps)."""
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
