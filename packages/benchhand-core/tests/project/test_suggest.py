# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The version suggester for the mainline (design-v8.7 §4; design-v4 §4; bead bhn-gp6tx.7, M2.6).

Each row of the bump table has a golden: one edit of a capture of ``lamp-fdm`` against that capture saved as 1.2.3,
and the suggestion it gives. The capture adds a made clip, LMP-0011, that no interface names, a bought LMP-0012, a
lib file, a kit line and a decision, so each row has a subject of its own. A parameter of a part an interface names
gives ``semver.interface_part_touched``. Equal source and snapshots give ``save.no_change``, and a snapshot-only
difference a patch with ``machine.changed``. An override below ``previous`` is ``save.version_order``. The
capability row reads a build receipt, which nothing attaches before M4.3, so it has no golden here."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.store.manifest_schema import (
    LineEdge,
    ManifestAuthor,
    ManifestBump,
    ManifestBumpLevel,
    ManifestBumpReason,
)
from benchhand_core.machines.resolve import ResolvedMachine, resolve
from benchhand_core.machines.snapshot import snapshot_hashes
from benchhand_core.project.manifest import (
    DerivedVersion,
    PreviousVersion,
    SaveFacts,
    derive_version,
    version_manifest,
)
from benchhand_core.project.suggest import Baseline, Suggestion, manifest_bump, suggest, version_order

LAMP_FDM = Path(__file__).resolve().parents[4] / "tests" / "fixtures" / "lamp-fdm"
COMMIT = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
H2D = {"process": "fdm", "build_volume_mm": [325, 320, 325], "nozzle_mm": [0.4], "hotend_max_c": 350}
CLIP = """title = "Cable clip"
supply = "make"
material = "petg"
process = "fdm"
model = "model.py"

[parameters]
width = 6.0

[drawing]
scale = "1:1"

[[load_case]]
id = "clip"
fixed = ["base"]
forces = []
"""
PIN = 'title = "Dowel pin"\nsupply = "buy"\nmanufacturer = "Misumi"\nmpn = "MSTM4-10"\n'
ASSEMBLY_EXTRA = """
[occurrence.clip]
pn = "LMP-0011"
parent = "base_sub"

[kit.spare-clip]
pn = "LMP-0011"
qty = 2
"""
DECISION = '+++\nid = "DR-001"\ntitle = "Print the clip"\nstatus = "proposed"\n+++\nThe clip is printed.\n'

Edit = Callable[[dict[str, bytes]], None]


def _lamp() -> dict[str, bytes]:
    files = {
        path.relative_to(LAMP_FDM).as_posix(): path.read_bytes()
        for path in LAMP_FDM.rglob("*")
        if path.is_file() and path.suffix != ".md" or path.name == "spec.md"
    }
    files["parts/LMP-0011/part.toml"] = CLIP.encode()
    files["parts/LMP-0011/model.py"] = b"WIDTH = 6.0\n"
    files["parts/LMP-0012/part.toml"] = PIN.encode()
    files["lib/clip.py"] = b"def clip():\n    return None\n"
    files["assembly.toml"] += ASSEMBLY_EXTRA.encode()
    files["decisions/DR-001-print-the-clip.md"] = DECISION.encode()
    return files


LAMP = _lamp()


def _machines(**changes: Any) -> dict[str, str]:
    machine = resolve("h2d", H2D | changes, None)
    assert isinstance(machine, ResolvedMachine), machine
    return snapshot_hashes({"fdm": machine})


MACHINES = _machines()


def _derived(capture: Mapping[str, bytes]) -> DerivedVersion:
    result = derive_version(capture)
    assert isinstance(result, DerivedVersion), result
    return result


def _baseline(version: str = "1.2.3") -> Baseline:
    derived = _derived(LAMP)
    edge = LineEdge(version="1.2.2", version_commit=COMMIT)
    facts = SaveFacts(
        project_id="01JH0000000000000000000000",
        project=".",
        version=version,
        line="main",
        message="Saved",
        author=ManifestAuthor.agent,
        created_at="2026-12-23T10:00:00Z",
        machines=MACHINES,
        previous=PreviousVersion(edge, {}),
        bump=ManifestBump(suggested=ManifestBumpLevel.patch, chosen=ManifestBumpLevel.patch, reasons=[]),
    )
    return Baseline.of(version_manifest(derived, facts), derived.documents)


BASELINE = _baseline()


def _suggest(edit: Edit, machines: Mapping[str, str] = MACHINES, baseline: Baseline = BASELINE) -> Suggestion:
    capture = dict(LAMP)
    edit(capture)
    result = suggest(_derived(capture), machines, baseline)
    assert isinstance(result, Suggestion), result
    return result


def replace(path: str, old: str, new: str) -> Edit:
    def edit(capture: dict[str, bytes]) -> None:
        text = capture[path].decode()
        assert text.count(old) == 1, (path, old)
        capture[path] = text.replace(old, new).encode()

    return edit


def append(path: str, text: str) -> Edit:
    def edit(capture: dict[str, bytes]) -> None:
        capture[path] = capture.get(path, b"") + text.encode()

    return edit


def remove(path: str) -> Edit:
    def edit(capture: dict[str, bytes]) -> None:
        del capture[path]

    return edit


def reasons(suggestion: Suggestion) -> list[dict[str, Any]]:
    return [reason.model_dump(mode="json", exclude_none=True) for reason in suggestion.reasons]


def major(code: str, subject: str) -> dict[str, Any]:
    return {"code": code, "bump": "major", "subject": subject}


def minor(code: str, subject: str, **ambiguous: bool) -> dict[str, Any]:
    return {"code": code, "bump": "minor", "subject": subject, **ambiguous}


def patch(code: str, subject: str, **ambiguous: bool) -> dict[str, Any]:
    return {"code": code, "bump": "patch", "subject": subject, **ambiguous}


ROWS: list[tuple[str, Edit, str, list[dict[str, Any]]]] = [
    # v4: Requirement added or removed; text, priority or criteria changed; status → waived: major
    (
        "requirement-text",
        replace("requirements.toml", "through at least 45 degrees", "through at least 60 degrees"),
        "2.0.0",
        [major("semver.requirement_changed", "REQ-001")],
    ),
    (
        "requirement-added",
        append(
            "requirements.toml", '\n[REQ-008]\ntext = "The clip shall hold the cable."\npriority = "may"\n'
        ),
        "2.0.0",
        [major("semver.requirement_added", "REQ-008")],
    ),
    (
        "requirement-waived",
        append("requirements.toml", 'status = "waived"\n'),
        "2.0.0",
        [major("semver.requirement_changed", "REQ-007")],
    ),
    # v4: Interface added or removed, or any of its fields changed: major
    (
        "interface-field",
        replace("interfaces.toml", "clearance_mm = 0.2", "clearance_mm = 0.3"),
        "2.0.0",
        [major("semver.interface_changed", "IF-006")],
    ),
    # v4: Part added (made or bought), or removed: minor
    (
        "part-added",
        append("parts/LMP-0013/part.toml", PIN),
        "1.3.0",
        [minor("semver.part_added", "LMP-0013")],
    ),
    (
        "part-removed",
        remove("parts/LMP-0012/part.toml"),
        "1.3.0",
        [minor("semver.part_removed", "LMP-0012", ambiguous=True)],
    ),
    # v4: Part material, process, make_buy (supply), model or origin changed; any byte of model.py, lib/**, assets/**
    (
        "part-material",
        replace("parts/LMP-0011/part.toml", 'material = "petg"', 'material = "aluminium"'),
        "1.3.0",
        [minor("semver.part_changed", "LMP-0011")],
    ),
    (
        "model-py",
        append("parts/LMP-0011/model.py", "DEPTH = 2.0\n"),
        "1.3.0",
        [minor("semver.model_changed", "LMP-0011")],
    ),
    ("lib", append("lib/clip.py", "# tidied\n"), "1.3.0", [minor("semver.lib_changed", "lib/clip.py")]),
    (
        "assets",
        append("assets/logo.svg", "<svg/>\n"),
        "1.3.0",
        [minor("semver.asset_changed", "assets/logo.svg")],
    ),
    # v4: Parameter added or removed: minor
    (
        "parameter-added",
        replace("parts/LMP-0011/part.toml", "width = 6.0\n", "width = 6.0\ndepth = 2.0\n"),
        "1.3.0",
        [minor("semver.parameter_added", "LMP-0011/depth")],
    ),
    # v4: Subassembly, occurrence, joint or BOM line added or removed; joint type, axis, parent or child: minor
    (
        "subassembly-added",
        append("assembly.toml", '\n[subassembly.clip_sub]\ntitle = "Clip"\n'),
        "1.3.0",
        [minor("semver.subassembly_added", "clip_sub")],
    ),
    (
        "occurrence-added",
        append("assembly.toml", '\n[occurrence.clip-2]\npn = "LMP-0011"\n'),
        "1.3.0",
        [minor("semver.occurrence_added", "clip-2")],
    ),
    (
        "joint-added",
        append(
            "assembly.toml",
            '\n[joint.j-010]\ntype = "fixed"\nparent = "base"\nchild = "clip"\naxis = [0, 0, 1]\n'
            "origin = [0, 0, 0]\nnominal = 0\nrange = [0, 0]\n",
        ),
        "1.3.0",
        [minor("semver.joint_added", "j-010")],
    ),
    (
        "joint-type",
        replace("assembly.toml", 'type = "fixed"\nparent = "base"', 'type = "revolute"\nparent = "base"'),
        "1.3.0",
        [minor("semver.joint_changed", "j-007")],
    ),
    # v4: Parameter value, min or max changed: patch
    (
        "parameter-value",
        replace("parts/LMP-0011/part.toml", "width = 6.0", "width = 6.5"),
        "1.2.4",
        [patch("semver.parameter_changed", "LMP-0011/width")],
    ),
    # v4: Occurrence at or rot, joint origin or range, BOM qty changed: patch
    (
        "occurrence-at",
        replace(
            "assembly.toml",
            '[occurrence.clip]\npn = "LMP-0011"\n',
            '[occurrence.clip]\npn = "LMP-0011"\nat = [10, 0, 0]\n',
        ),
        "1.2.4",
        [patch("semver.occurrence_changed", "clip")],
    ),
    (
        "joint-origin",
        replace(
            "assembly.toml",
            'child = "head"\naxis = [0, 1, 0]\norigin = [360, 0, 40]',
            'child = "head"\naxis = [0, 1, 0]\norigin = [360, 0, 41]',
        ),
        "1.2.4",
        [patch("semver.joint_changed", "j-003")],
    ),
    # v4: Part title, finish, mass_target_g, density_g_cm3, supplier, mpn: patch
    (
        "part-title",
        replace("parts/LMP-0011/part.toml", 'title = "Cable clip"', 'title = "Cable clip, short"'),
        "1.2.4",
        [patch("semver.part_changed", "LMP-0011")],
    ),
    (
        "part-mpn",
        replace("parts/LMP-0012/part.toml", "MSTM4-10", "MSTM4-12"),
        "1.2.4",
        [patch("semver.part_changed", "LMP-0012")],
    ),
    # v4: Material added or any material property changed: patch
    (
        "material-added",
        append("materials.toml", '\n[nylon]\nname = "PA12"\ndensity_g_cm3 = 1.01\n'),
        "1.2.4",
        [patch("semver.material_changed", "nylon")],
    ),
    (
        "material-property",
        replace("materials.toml", "density_g_cm3 = 1.27", "density_g_cm3 = 1.28"),
        "1.2.4",
        [patch("semver.material_changed", "petg")],
    ),
    # v4: Decision added, removed or changed: patch, which the agent confirms
    (
        "decision",
        append("decisions/DR-001-print-the-clip.md", "It needs no support.\n"),
        "1.2.4",
        [patch("semver.decision_changed", "DR-001", ambiguous=True)],
    ),
    # v4: Requirement rationale or another status; spec.md, benchhand.toml: patch
    (
        "requirement-rationale",
        replace("requirements.toml", "toward the work surface", "onto the work surface"),
        "1.2.4",
        [patch("semver.requirement_changed", "REQ-001")],
    ),
    (
        "requirement-status",
        append("requirements.toml", 'status = "met"\n'),
        "1.2.4",
        [patch("semver.requirement_changed", "REQ-007")],
    ),
    ("spec", append("spec.md", "\nIt clips a cable.\n"), "1.2.4", [patch("semver.spec_changed", "spec.md")]),
    (
        "settings",
        replace("benchhand.toml", 'title = "Lamp arm"', 'title = "Desk lamp arm"'),
        "1.2.4",
        [patch("semver.settings_changed", "benchhand.toml")],
    ),
    # v8.7: Occurrence role changed, or a part's supply changed: minor
    (
        "occurrence-role",
        replace(
            "assembly.toml",
            '[occurrence.clip]\npn = "LMP-0011"\n',
            '[occurrence.clip]\npn = "LMP-0011"\nrole = "kit"\n',
        ),
        "1.3.0",
        [minor("semver.occurrence_changed", "clip")],
    ),
    (
        "part-supply",
        replace("parts/LMP-0011/part.toml", 'supply = "make"', 'supply = "buy"'),
        "1.3.0",
        [minor("semver.part_changed", "LMP-0011")],
    ),
    # v8.7: Kit line added or removed: minor
    (
        "kit-line-added",
        append("assembly.toml", '\n[kit.spare-pin]\npn = "LMP-0012"\nqty = 1\n'),
        "1.3.0",
        [minor("semver.kit_line_added", "spare-pin")],
    ),
    # v8.7: Bytes of a [build.inputs] file changed: minor; LMP-0001, which binds it, is a fitted part
    (
        "input-bytes",
        append("assets/fonts/base-engraving.ttf", "\0"),
        "1.3.0",
        [
            minor("semver.input_changed", "font"),
            minor("semver.interface_part_touched", "LMP-0001", ambiguous=True),
        ],
    ),
    # v8.7: Kit line qty changed: patch
    (
        "kit-line-qty",
        replace("assembly.toml", "qty = 2", "qty = 3"),
        "1.2.4",
        [patch("semver.kit_line_changed", "spare-clip")],
    ),
    # v8.7: Joint nominal, range or mount changed: patch
    (
        "joint-nominal",
        replace("assembly.toml", "nominal = 0\nrange = [-45, 45]", "nominal = 10\nrange = [-45, 45]"),
        "1.2.4",
        [patch("semver.joint_changed", "j-003")],
    ),
    (
        "joint-range",
        replace("assembly.toml", "range = [-45, 45]", "range = [-50, 50]"),
        "1.2.4",
        [patch("semver.joint_changed", "j-003")],
    ),
    (
        "joint-mount",
        replace(
            "assembly.toml",
            'child = "base-bushing"\naxis = [0, 0, 1]\n',
            'child = "base-bushing"\nmount = { point = [0, 0, 40] }\naxis = [0, 0, 1]\n',
        ),
        "1.2.4",
        [patch("semver.joint_changed", "j-007")],
    ),
    # v8.7: [hints.<process>] changed: patch
    (
        "hints",
        replace("parts/LMP-0001/part.toml", 'orientation = "as-modelled"', 'orientation = "flipped"'),
        "1.2.4",
        [patch("semver.hints_changed", "LMP-0001/fdm")],
    ),
    # v8.7: [drawing] changed: patch
    (
        "drawing",
        replace("parts/LMP-0011/part.toml", 'scale = "1:1"', 'scale = "2:1"'),
        "1.2.4",
        [patch("semver.drawing_changed", "LMP-0011/drawing")],
    ),
    # v8.7: [[load_case]] or [<id>.mechanical] changed: patch
    (
        "load-case",
        replace("parts/LMP-0011/part.toml", 'fixed = ["base"]', 'fixed = ["base", "lip"]'),
        "1.2.4",
        [patch("semver.load_case_changed", "LMP-0011/clip")],
    ),
    (
        "mechanical",
        append("materials.toml", "\n[aluminium.mechanical]\ne_mpa = 69000\n"),
        "1.2.4",
        [patch("semver.material_changed", "aluminium")],
    ),
    # v8.7: Assembly operation added, removed, reordered or changed: patch
    (
        "operation",
        append("assembly.toml", '\n[[operation]]\nid = "place-clip"\nkind = "place"\npart = "LMP-0011"\n'),
        "1.2.4",
        [patch("semver.operation_changed", "operation")],
    ),
    # v8.7: [flow] stage or flow.toml changed: patch
    (
        "flow-stage",
        append("benchhand.toml", '\n[flow]\nstage = "concept"\n'),
        "1.2.4",
        [patch("semver.settings_changed", "benchhand.toml")],
    ),
    (
        "flow-toml",
        replace("flow.toml", "tolerance_pct = 10", "tolerance_pct = 12"),
        "1.2.4",
        [patch("semver.flow_changed", "args")],
    ),
]


@pytest.mark.parametrize(
    ("edit", "suggested", "expected"), [row[1:] for row in ROWS], ids=[row[0] for row in ROWS]
)
def test_each_row_of_the_bump_table_gives_its_golden(
    edit: Edit, suggested: str, expected: list[dict[str, Any]]
) -> None:
    suggestion = _suggest(edit)

    assert (suggestion.previous, suggestion.suggested, reasons(suggestion)) == ("1.2.3", suggested, expected)


def test_a_parameter_of_a_fitted_part_is_flagged_as_touching_its_interface() -> None:
    suggestion = _suggest(replace("parts/LMP-0001/part.toml", "seat_d = 7.77", "seat_d = 7.80"))

    assert (suggestion.suggested, suggestion.bump, reasons(suggestion)) == (
        "1.2.4",
        ManifestBumpLevel.patch,
        [
            patch("semver.interface_part_touched", "LMP-0001", ambiguous=True),
            patch("semver.parameter_changed", "LMP-0001/seat_d"),
        ],
    )


def test_the_model_of_a_part_an_interface_names_is_flagged_with_the_model_bump() -> None:
    suggestion = _suggest(append("parts/LMP-0004/model.py", "\n# deeper seat\n"))

    assert reasons(suggestion) == [
        minor("semver.interface_part_touched", "LMP-0004", ambiguous=True),
        minor("semver.model_changed", "LMP-0004"),
    ]


def test_a_material_change_on_a_fitted_part_is_a_minor_the_agent_confirms() -> None:
    suggestion = _suggest(replace("parts/LMP-0001/part.toml", 'material = "petg"', 'material = "aluminium"'))

    assert reasons(suggestion) == [
        minor("semver.fit_material_changed", "LMP-0001", ambiguous=True),
        minor("semver.part_changed", "LMP-0001"),
    ]


def test_equal_source_and_snapshot_give_no_change() -> None:
    result = suggest(_derived(dict(LAMP)), MACHINES, BASELINE)

    assert isinstance(result, Finding)
    assert (result.code, result.severity.value) == ("save.no_change", "error")


def test_a_snapshot_only_difference_is_a_patch_with_machine_changed() -> None:
    suggestion = _suggest(lambda capture: None, machines=_machines(hotend_max_c=300))

    assert (suggestion.suggested, suggestion.bump, reasons(suggestion)) == (
        "1.2.4",
        ManifestBumpLevel.patch,
        [patch("machine.changed", "fdm", ambiguous=True)],
    )


def test_a_machine_added_after_a_save_without_one_is_a_patch_with_machine_changed() -> None:
    derived = _derived(LAMP)
    baseline = Baseline(BASELINE.version, derived.source, derived.inputs, {}, derived.documents)

    suggestion = _suggest(lambda capture: None, baseline=baseline)

    assert reasons(suggestion) == [patch("machine.changed", "fdm", ambiguous=True)]


def test_a_project_file_whose_entities_are_unchanged_is_a_format_patch() -> None:
    suggestion = _suggest(append("requirements.toml", "# reviewed\n"))

    assert (suggestion.suggested, reasons(suggestion)) == (
        "1.2.4",
        [patch("semver.format_changed", "requirements.toml")],
    )


def test_the_highest_bump_of_several_changes_names_the_version() -> None:
    def both(capture: dict[str, bytes]) -> None:
        replace("parts/LMP-0011/part.toml", "width = 6.0", "width = 6.5")(capture)
        replace("interfaces.toml", "clearance_mm = 0.2", "clearance_mm = 0.3")(capture)

    suggestion = _suggest(both)

    assert (suggestion.suggested, suggestion.bump, reasons(suggestion)) == (
        "2.0.0",
        ManifestBumpLevel.major,
        [major("semver.interface_changed", "IF-006"), patch("semver.parameter_changed", "LMP-0011/width")],
    )


def test_a_bump_in_0x_applies_literally() -> None:
    suggestion = _suggest(
        replace("interfaces.toml", "clearance_mm = 0.2", "clearance_mm = 0.3"), baseline=_baseline("0.4.2")
    )

    assert (suggestion.previous, suggestion.suggested) == ("0.4.2", "1.0.0")


def test_the_first_version_is_0_1_0() -> None:
    result = suggest(_derived(LAMP), MACHINES, None)

    assert result == Suggestion(None, "0.1.0", None, ())


@pytest.mark.parametrize("chosen", ["1.2.2", "1.2.3", "0.9.0", "1.3.0-rc.1", "v1.3.0", "1.3"])
def test_an_override_that_isnt_a_mainline_version_above_previous_is_refused(chosen: str) -> None:
    refusal = version_order(chosen, "1.2.3")

    assert refusal is not None
    assert (refusal.code, refusal.subject) == ("save.version_order", chosen)


def test_an_override_above_previous_is_taken_and_recorded_as_its_own_bump() -> None:
    suggestion = _suggest(replace("parts/LMP-0011/part.toml", "width = 6.0", "width = 6.5"))

    assert version_order("2.0.0", "1.2.3") is None
    assert manifest_bump(suggestion, "2.0.0") == ManifestBump(
        suggested=ManifestBumpLevel.patch,
        chosen=ManifestBumpLevel.major,
        reasons=[
            ManifestBumpReason(
                code="semver.parameter_changed", bump=ManifestBumpLevel.patch, subject="LMP-0011/width"
            )
        ],
    )
