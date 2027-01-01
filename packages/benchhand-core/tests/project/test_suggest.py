# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The version suggester for the mainline (design-v8.7 §4; design-v4 §4; bead bhn-gp6tx.7, M2.6).

Each row of the bump table has a golden: one edit of a capture of ``lamp-fdm`` against that capture saved as 1.2.3,
and the suggestion it gives. The capture adds a made clip, LMP-0011, that no interface names, a bought LMP-0012, a
lib file, a kit line and a decision, so each row has a subject of its own. A parameter of a part an interface names
gives ``semver.interface_part_touched``. Equal source and snapshots give ``save.no_change``, and a snapshot-only
difference a patch with ``machine.changed``. An override below ``previous`` is ``save.version_order``. The
capability row reads a build receipt, which nothing attaches before M4.3, so each suggestion carries a
``semver.capability_not_assessed`` note in its place.

A regroup is judged by what it moves, without matching one side's instances to the other's: a ``parent`` change is
a patch when every occurrence's world poses and roles and every interface end's poses stay as they were, a minor
when the count of a role changes, a minor the agent confirms when a role moves among an occurrence's placements,
and ``semver.interface_fit_moved`` when an interface end's poses change, even when its relative poses don't.
``previous`` is read bounded, its numbers as the writer held them and its envelopes against their paths, and a
damaged one is ``save.previous_damaged``; one whose bump would pass the version cap is
``save.version_too_long``."""

from __future__ import annotations

import tomllib
from collections.abc import Callable, Mapping
from typing import Any

import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.config.benchhand_schema import GitSettings
from benchhand_contracts.models.store.manifest_schema import (
    LineEdge,
    ManifestAuthor,
    ManifestBump,
    ManifestBumpLevel,
    ManifestBumpReason,
)
from benchhand_core.machines.resolve import ResolvedMachine, resolve
from benchhand_core.machines.snapshot import snapshot_hashes
from benchhand_core.project import placement
from benchhand_core.project.manifest import (
    DerivedVersion,
    PreviousVersion,
    SaveFacts,
    derive_version,
    version_manifest,
)
from benchhand_core.project.suggest import (
    DOCUMENT_CAP_BYTES,
    TAG_NAME_MAX,
    VERSION_CAP,
    VERSION_NAME_MAX,
    Baseline,
    Suggestion,
    manifest_bump,
    suggest,
    version_order,
)
from repo_support import CHECKOUT

LAMP_FDM = CHECKOUT / "tests" / "fixtures" / "lamp-fdm"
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


def _baseline(version: str = "1.2.3", capture: Mapping[str, bytes] = LAMP) -> Baseline:
    derived = _derived(capture)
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


def _suggest(
    edit: Edit,
    machines: Mapping[str, str] = MACHINES,
    baseline: Baseline = BASELINE,
    capture: Mapping[str, bytes] = LAMP,
) -> Suggestion:
    capture = dict(capture)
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


def edited(*edits: Edit) -> dict[str, bytes]:
    """``LAMP`` with ``edits`` applied, as the capture a baseline of its own is saved from."""
    capture = dict(LAMP)
    for each in edits:
        each(capture)
    return capture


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
    (
        "requirement-removed",
        replace(
            "requirements.toml",
            '[REQ-006]\ntext = "User-accessible edges shall not have sharp burrs."\n'
            'rationale = "Prevent injury during assembly and adjustment."\npriority = "should"\n'
            'criteria = "Inspect and deburr every user-accessible edge."\n',
            "",
        ),
        "2.0.0",
        [major("semver.requirement_removed", "REQ-006")],
    ),
    (
        "requirement-priority",
        replace(
            "requirements.toml",
            'priority = "should"\ncriteria = "Inspect mounting',
            'priority = "must"\ncriteria = "Inspect mounting',
        ),
        "2.0.0",
        [major("semver.requirement_changed", "REQ-005")],
    ),
    (
        "requirement-criteria",
        replace("requirements.toml", "Inspect and deburr every user-accessible edge.", "Inspect every edge."),
        "2.0.0",
        [major("semver.requirement_changed", "REQ-006")],
    ),
    # v4: Interface added or removed, or any of its fields changed: major
    (
        "interface-field",
        replace("interfaces.toml", "clearance_mm = 0.2", "clearance_mm = 0.3"),
        "2.0.0",
        [major("semver.interface_changed", "IF-006")],
    ),
    (
        "interface-removed",
        replace(
            "interfaces.toml",
            '[IF-005]\nkind = "fit"\na = { occ = "head", feature = "insert_hole" }\n'
            'b = { occ = "head-insert", feature = "knurl" }\n',
            "",
        ),
        "2.0.0",
        [major("semver.interface_removed", "IF-005")],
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
    (
        "parameter-removed",
        replace("parts/LMP-0011/part.toml", "width = 6.0\n", ""),
        "1.3.0",
        [minor("semver.parameter_removed", "LMP-0011/width")],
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
    (
        "joint-removed",
        replace(
            "assembly.toml",
            '[joint.j-009]\ntype = "fixed"\nparent = "head"\nchild = "head-insert"\naxis = [0, 0, 1]\n'
            "origin = [430, 0, 50]\nnominal = 0\nrange = [0, 0]\n",
            "",
        ),
        "1.3.0",
        [minor("semver.joint_removed", "j-009")],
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
        "occurrence-rot",
        replace(
            "assembly.toml",
            '[occurrence.clip]\npn = "LMP-0011"\n',
            '[occurrence.clip]\npn = "LMP-0011"\nrot = { axis = [0, 0, 1], deg = 90 }\n',
        ),
        "1.2.4",
        [patch("semver.occurrence_changed", "clip")],
    ),
    # v4 (ambiguous cases): a regroup is classified by world transforms, so a pure regroup is a patch
    (
        "occurrence-regroup",
        replace(
            "assembly.toml",
            '[occurrence.clip]\npn = "LMP-0011"\nparent = "base_sub"',
            '[occurrence.clip]\npn = "LMP-0011"\nparent = "arm_sub"',
        ),
        "1.2.4",
        [patch("semver.occurrence_changed", "clip")],
    ),
    (
        "subassembly-regroup",
        replace("assembly.toml", "[subassembly.arm_sub]\n", '[subassembly.arm_sub]\nparent = "base_sub"\n'),
        "1.2.4",
        [patch("semver.subassembly_changed", "arm_sub")],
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
    (
        "kit-line-removed",
        replace("assembly.toml", '\n[kit.spare-clip]\npn = "LMP-0011"\nqty = 2\n', ""),
        "1.3.0",
        [minor("semver.kit_line_removed", "spare-clip")],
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
        [patch("semver.operation_changed", "place-clip")],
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


BUMPS = {"2.0.0": ManifestBumpLevel.major, "1.3.0": ManifestBumpLevel.minor, "1.2.4": ManifestBumpLevel.patch}
"""The bump each golden's suggestion after 1.2.3 names."""


@pytest.mark.parametrize(
    ("edit", "suggested", "expected"), [row[1:] for row in ROWS], ids=[row[0] for row in ROWS]
)
def test_each_row_of_the_bump_table_gives_its_golden(
    edit: Edit, suggested: str, expected: list[dict[str, Any]]
) -> None:
    suggestion = _suggest(edit)

    assert (suggestion.previous, suggestion.suggested, suggestion.bump, reasons(suggestion)) == (
        "1.2.3",
        suggested,
        BUMPS[suggested],
        expected,
    )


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


def test_a_bend_table_change_is_a_patch_with_machine_changed() -> None:
    brake = tomllib.loads((LAMP_FDM.parent / "sheet-bracket" / "machines.toml").read_text())["brake-a"]
    recut = brake | {"bends": [brake["bends"][0] | {"k": 0.8}]}
    saved = {"fdm": MACHINES["fdm"], "sheet": _sheet_hash(brake)}
    baseline = Baseline(BASELINE.version, BASELINE.source, BASELINE.inputs, saved, BASELINE.documents)

    changed = suggest(_derived(dict(LAMP)), {**saved, "sheet": _sheet_hash(recut)}, baseline)

    assert isinstance(changed, Suggestion)
    assert (changed.suggested, changed.bump, reasons(changed)) == (
        "1.2.4",
        ManifestBumpLevel.patch,
        [patch("machine.changed", "sheet", ambiguous=True)],
    )


def _sheet_hash(entry: dict[str, Any]) -> str:
    machine = resolve("brake-a", entry, None)
    assert isinstance(machine, ResolvedMachine), machine
    return snapshot_hashes({"sheet": machine})["sheet"]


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


LONG = "1" * 4301 + ".0.0"
"""A version whose major has more digits than Python converts by default, which the manifest's pattern allows."""


def _version_of(length: int) -> str:
    """A valid semver of ``length`` characters, above 1.2.3."""
    return "2.0." + "9" * (length - len("2.0."))


@pytest.mark.parametrize(
    ("chosen", "code"),
    [(_version_of(VERSION_NAME_MAX), None), (_version_of(VERSION_NAME_MAX + 1), "save.version_order")],
    ids=["at-the-name-limit", "one-past-it"],
)
def test_an_override_of_the_most_a_version_name_holds_is_taken_and_one_more_is_refused(
    chosen: str, code: str | None
) -> None:
    refusal = version_order(chosen, "1.2.3")

    assert (refusal.code if refusal is not None else None) == code


def test_a_version_past_the_name_limit_is_refused_naming_its_length_and_the_limit() -> None:
    refusal = version_order(_version_of(VERSION_NAME_MAX + 1), "1.2.3")

    assert refusal is not None
    assert f"{VERSION_NAME_MAX + 1} characters, past the {VERSION_NAME_MAX}" in refusal.message


def test_a_previous_of_the_read_cap_is_still_read_though_no_save_makes_a_name_that_long() -> None:
    """Reading is tolerant: a tag another clone or an older save made, up to ``VERSION_CAP``, is still a version."""
    assert version_order("3.0.0", _version_of(VERSION_CAP)) is None
    assert version_order("3.0.0", _version_of(VERSION_CAP + 1)) is not None


def test_a_tag_prefix_and_a_version_name_of_their_largest_make_the_largest_tag_git_writes() -> None:
    """The prefix bound of ``[git] tag_prefix`` in the contract is what ``TAG_NAME_MAX`` leaves for it."""
    field = GitSettings.model_fields["tag_prefix"]
    (bound,) = (each.max_length for each in field.metadata if hasattr(each, "max_length"))

    assert bound + VERSION_NAME_MAX == TAG_NAME_MAX


@pytest.mark.parametrize(
    ("chosen", "previous", "subject"),
    [("", "1.2.3", None), (LONG, "1.2.3", "1" * 64 + "…"), ("2.0.0", LONG, "2.0.0")],
    ids=["empty", "long-override", "long-previous"],
)
def test_an_empty_or_overlong_override_is_refused_not_raised(
    chosen: str, previous: str, subject: str | None
) -> None:
    refusal = version_order(chosen, previous)

    assert refusal is not None
    assert (refusal.code, refusal.subject, len(refusal.message) < 200) == (
        "save.version_order",
        subject,
        True,
    )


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


# The P1 regressions of review round 1: each change under-bumped or lost its confirmation before.

BUSHING = '[occurrence.base-bushing]\npn = "LMP-0008"\nparent = "base_sub"\n'
CLIP_IN_BASE = '[occurrence.clip]\npn = "LMP-0011"\nparent = "base_sub"\n'
FRAMES = """
[subassembly.context_sub]
title = "Context"
role = "context"

[subassembly.shift_sub]
title = "Shifted frame"

[occurrence.shift]
sub = "shift_sub"
parent = "base_sub"
at = [10, 0, 0]

[subassembly.pair_sub]
title = "Pair"

[occurrence.pair-l]
sub = "pair_sub"

[occurrence.pair-r]
sub = "pair_sub"
at = [0, 100, 0]
"""
"""Frames no occurrence of ``LAMP`` sits in: a ``context`` subassembly, one placed 10 mm along x, and one placed
twice."""
FRAMED = edited(append("assembly.toml", FRAMES))
FRAMED_BASELINE = _baseline(capture=FRAMED)


@pytest.mark.parametrize(
    "named_by",
    [lambda capture: None, replace("interfaces.toml", 'occ = "base-bushing"', 'occ = "LMP-0008"')],
    ids=["by-occurrence", "by-pn"],
)
def test_removing_a_part_an_interface_names_is_a_major(named_by: Edit) -> None:
    capture = edited(named_by)

    suggestion = _suggest(
        remove("parts/LMP-0008/part.toml"), baseline=_baseline(capture=capture), capture=capture
    )

    assert (suggestion.suggested, suggestion.bump, reasons(suggestion)) == (
        "2.0.0",
        ManifestBumpLevel.major,
        [
            major("semver.part_removed", "LMP-0008"),
            minor("semver.interface_part_touched", "LMP-0008", ambiguous=True),
            *(
                minor("semver.parameter_removed", f"LMP-0008/{name}")
                for name in ("axis", "bore_d", "face_offset", "knurl_d", "length", "origin")
            ),
        ],
    )


def test_a_regroup_into_a_context_subassembly_is_a_minor_role_change() -> None:
    to_context = replace("assembly.toml", BUSHING, BUSHING.replace("base_sub", "context_sub"))

    suggestion = _suggest(to_context, baseline=FRAMED_BASELINE, capture=FRAMED)

    assert (suggestion.suggested, suggestion.bump, reasons(suggestion)) == (
        "1.3.0",
        ManifestBumpLevel.minor,
        [minor("semver.occurrence_changed", "base-bushing")],
    )


def test_a_regroup_into_a_subassembly_placed_twice_is_a_minor() -> None:
    to_pair = replace("assembly.toml", CLIP_IN_BASE, CLIP_IN_BASE.replace("base_sub", "pair_sub"))

    suggestion = _suggest(to_pair, baseline=FRAMED_BASELINE, capture=FRAMED)

    assert reasons(suggestion) == [minor("semver.occurrence_changed", "clip")]


def test_a_regroup_that_moves_one_end_of_a_fit_asks_about_the_fit() -> None:
    to_shifted = replace("assembly.toml", BUSHING, BUSHING.replace("base_sub", "shift_sub"))

    suggestion = _suggest(to_shifted, baseline=FRAMED_BASELINE, capture=FRAMED)

    assert (suggestion.suggested, reasons(suggestion)) == (
        "1.2.4",
        [
            patch("semver.interface_fit_moved", "IF-001", ambiguous=True),
            patch("semver.occurrence_changed", "base-bushing"),
        ],
    )


def test_a_regroup_to_the_same_world_pose_and_role_is_a_plain_patch() -> None:
    same_pose = replace(
        "assembly.toml", BUSHING, BUSHING.replace("base_sub", "shift_sub") + "at = [-10, 0, 0]\n"
    )

    suggestion = _suggest(same_pose, baseline=FRAMED_BASELINE, capture=FRAMED)

    assert (suggestion.suggested, reasons(suggestion)) == (
        "1.2.4",
        [patch("semver.occurrence_changed", "base-bushing")],
    )


def test_a_parameter_that_changes_type_alone_is_a_parameter_change() -> None:
    numeric = edited(replace("parts/LMP-0001/part.toml", "[parameters]\n", "[parameters]\nseat_mode = 1\n"))

    suggestion = _suggest(
        replace("parts/LMP-0001/part.toml", "seat_mode = 1\n", "seat_mode = true\n"),
        baseline=_baseline(capture=numeric),
        capture=numeric,
    )

    assert (suggestion.suggested, reasons(suggestion)) == (
        "1.2.4",
        [
            patch("semver.interface_part_touched", "LMP-0001", ambiguous=True),
            patch("semver.parameter_changed", "LMP-0001/seat_mode"),
        ],
    )


def test_a_model_declared_as_a_build_input_is_still_its_parts_model() -> None:
    declared = edited(
        replace(
            "benchhand.toml", "[build.inputs]\n", '[build.inputs]\nseat_model = "parts/LMP-0001/model.py"\n'
        )
    )

    suggestion = _suggest(
        append("parts/LMP-0001/model.py", "\n# deeper seat\n"),
        baseline=_baseline(capture=declared),
        capture=declared,
    )

    assert (suggestion.suggested, reasons(suggestion)) == (
        "1.3.0",
        [
            minor("semver.input_changed", "seat_model"),
            minor("semver.interface_part_touched", "LMP-0001", ambiguous=True),
            minor("semver.model_changed", "LMP-0001"),
        ],
    )


# The P2 regressions: refusals and bounds.


def test_an_interface_kind_its_schema_refuses_is_still_a_major_interface_change() -> None:
    capture = dict(LAMP)
    replace(
        "interfaces.toml", 'kind = "fit"\na = { occ = "upper-link"', 'kind = []\na = { occ = "upper-link"'
    )(capture)
    derived = _derived(capture)

    suggestion = suggest(derived, MACHINES, BASELINE)

    assert isinstance(suggestion, Suggestion)
    assert reasons(suggestion) == [major("semver.interface_changed", "IF-006")]
    assert [(each.code, each.path) for each in derived.findings if each.path == "interfaces.toml"] == [
        ("record.schema", "interfaces.toml")
    ]


def _damaged(path: str, data: bytes) -> Baseline:
    return Baseline(
        BASELINE.version,
        BASELINE.source,
        BASELINE.inputs,
        BASELINE.machines,
        {**BASELINE.documents, path: data},
    )


REQ = ".benchhand/version/entities/requirement/REQ-001.json"


@pytest.mark.parametrize(
    "data",
    [
        b"{not json",
        b'{"key": "REQ-001", "schema": "benchhand.requirement/1"}',
        b'{"key":"REQ-001","schema":"benchhand.requirement/1","limit":' + b"9" * 5000 + b"}",
        b'{"key":"REQ-001","schema":"benchhand.requirement/1","x":' + b"[" * 300 + b"]" * 300 + b"}",
        b'{"key":"REQ-001","schema":"benchhand.requirement/1","x":' + b"[" * 5000 + b"]" * 5000 + b"}",
        b"[]",
        b'{"text":"no key or schema"}',
        b" " * (DOCUMENT_CAP_BYTES + 1),
    ],
    ids=[
        "bad-json",
        "not-canonical",
        "long-integer",
        "deep",
        "deeper-than-python",
        "array",
        "no-envelope",
        "too-big",
    ],
)
def test_a_damaged_entity_document_of_previous_is_refused_not_compared(data: bytes) -> None:
    result = suggest(_derived(dict(LAMP)), MACHINES, _damaged(REQ, data))

    assert isinstance(result, Finding)
    assert (result.code, result.severity.value, result.subject) == ("save.previous_damaged", "error", REQ)


def test_a_previous_version_past_the_bound_is_refused_not_raised() -> None:
    baseline = Baseline(LONG, BASELINE.source, BASELINE.inputs, BASELINE.machines, BASELINE.documents)

    result = suggest(_derived(dict(LAMP)), MACHINES, baseline)

    assert isinstance(result, Finding)
    assert (result.code, len(result.message) < 200) == ("save.previous_damaged", True)


def test_a_suggestion_notes_that_no_build_capability_was_assessed() -> None:
    suggestion = _suggest(replace("parts/LMP-0011/part.toml", "width = 6.0", "width = 6.5"))

    assert [(note.code, note.severity.value, note.subject) for note in suggestion.notes] == [
        ("semver.capability_not_assessed", "info", "1.2.3")
    ]


# Review round 2: when the suggester can't tell, it asks, and never suggests the smaller bump.


def chain(*edits: Edit) -> Edit:
    def edit(capture: dict[str, bytes]) -> None:
        for each in edits:
            each(capture)

    return edit


def move(source: str, target: str) -> Edit:
    def edit(capture: dict[str, bytes]) -> None:
        capture[target] = capture.pop(source)

    return edit


def test_removing_a_part_an_interface_fastens_with_is_a_major() -> None:
    fastened = edited(
        replace(
            "interfaces.toml",
            'b = { occ = "base-bushing", feature = "knurl" }\n',
            'b = { occ = "base-bushing", feature = "knurl" }\nfasteners = ["clip"]\n',
        )
    )

    suggestion = _suggest(
        remove("parts/LMP-0011/part.toml"), baseline=_baseline(capture=fastened), capture=fastened
    )

    assert (suggestion.suggested, suggestion.bump, reasons(suggestion)) == (
        "2.0.0",
        ManifestBumpLevel.major,
        [
            major("semver.part_removed", "LMP-0011"),
            minor("semver.interface_part_touched", "LMP-0011", ambiguous=True),
            minor("semver.parameter_removed", "LMP-0011/width"),
            patch("semver.drawing_changed", "LMP-0011/drawing"),
            patch("semver.load_case_changed", "LMP-0011/clip"),
        ],
    )


STATIONS = """
[subassembly.station_sub]
title = "Station"

[occurrence.station-clip]
pn = "LMP-0011"
parent = "station_sub"

[occurrence.station-pin]
pn = "LMP-0012"
parent = "station_sub"

[subassembly.far_sub]
title = "Far frame"

[occurrence.far]
sub = "far_sub"
at = [20, 0, 0]

[occurrence.st-1]
sub = "station_sub"

[occurrence.st-2]
sub = "station_sub"
at = [10, 0, 0]

[occurrence.st-3]
sub = "station_sub"
at = [20, 0, 0]

[occurrence.st-4]
sub = "station_sub"
at = [40, 0, 0]
"""
"""A station of a clip and its pin, placed at x = 0, 10, 20 and 40, and a frame placed 20 mm along x."""
STATION_FIT = '\n[IF-007]\nkind = "fit"\na = { occ = "station-clip", feature = "slot" }\nb = { occ = "station-pin", feature = "shank" }\n'
STATIONED = edited(append("assembly.toml", STATIONS), append("interfaces.toml", STATION_FIT))


def test_a_regroup_that_keeps_a_repeated_fits_relative_poses_but_moves_an_end_asks_about_the_fit() -> None:
    """The clips at x = {0, 10, 20, 40} move to {0, 20, 30, 40}: every clip-to-pin offset occurs as often as
    before, so only the ends' world poses tell the fit apart."""
    into_far = replace(
        "assembly.toml",
        '[occurrence.st-2]\nsub = "station_sub"\n',
        '[occurrence.st-2]\nsub = "station_sub"\nparent = "far_sub"\n',
    )

    suggestion = _suggest(into_far, baseline=_baseline(capture=STATIONED), capture=STATIONED)

    assert (suggestion.suggested, reasons(suggestion)) == (
        "1.2.4",
        [
            patch("semver.interface_fit_moved", "IF-007", ambiguous=True),
            patch("semver.occurrence_changed", "st-2"),
        ],
    )


PAIRED = """
[subassembly.ctx_sub]
title = "Context"
role = "context"

[subassembly.ship_sub]
title = "Shipped"

[subassembly.pins_sub]
title = "Pin"

[occurrence.pins-pin]
pn = "LMP-0012"
parent = "pins_sub"

[occurrence.left]
sub = "pins_sub"
parent = "ctx_sub"

[occurrence.right]
sub = "pins_sub"
parent = "ship_sub"
at = [0, 50, 0]
"""
"""A pin placed twice, its left instance in a ``context`` frame and its right one in a shipped frame."""


def test_a_regroup_that_swaps_which_placement_ships_is_a_minor_the_agent_confirms() -> None:
    capture = edited(append("assembly.toml", PAIRED))
    swap = chain(
        replace(
            "assembly.toml", 'sub = "pins_sub"\nparent = "ctx_sub"', 'sub = "pins_sub"\nparent = "ship_sub"'
        ),
        replace(
            "assembly.toml",
            'sub = "pins_sub"\nparent = "ship_sub"\nat',
            'sub = "pins_sub"\nparent = "ctx_sub"\nat',
        ),
    )

    suggestion = _suggest(swap, baseline=_baseline(capture=capture), capture=capture)

    assert (suggestion.suggested, suggestion.bump, reasons(suggestion)) == (
        "1.3.0",
        ManifestBumpLevel.minor,
        [
            minor("semver.occurrence_changed", "pins-pin", ambiguous=True),
            patch("semver.occurrence_changed", "left"),
            patch("semver.occurrence_changed", "right"),
        ],
    )


def test_fits_past_the_placement_budget_are_each_asked_about(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(placement, "ENDPOINT_BUDGET", 1)
    same_pose = replace(
        "assembly.toml", BUSHING, BUSHING.replace("base_sub", "shift_sub") + "at = [-10, 0, 0]\n"
    )

    suggestion = _suggest(same_pose, baseline=FRAMED_BASELINE, capture=FRAMED)

    assert (suggestion.suggested, reasons(suggestion)) == (
        "1.2.4",
        [
            *(
                patch("semver.interface_fit_moved", key, ambiguous=True)
                for key in ("IF-001", "IF-003", "IF-005", "IF-006")
            ),
            patch("semver.occurrence_changed", "base-bushing"),
        ],
    )


NESTED_MODEL = edited(
    replace("parts/LMP-0001/part.toml", 'model = "model.py"', 'model = "src/model.py"'),
    move("parts/LMP-0001/model.py", "parts/LMP-0001/src/model.py"),
)
NESTED_STEP = edited(
    replace("parts/LMP-0008/part.toml", 'model = "model.py"', 'step = "cad/bushing.step"'),
    remove("parts/LMP-0008/model.py"),
    append("parts/LMP-0008/cad/bushing.step", "ISO-10303-21;\n"),
)
NESTED_INPUT = edited(
    replace(
        "benchhand.toml", "[build.inputs]\n", '[build.inputs]\nseat_step = "parts/LMP-0001/cad/seat.step"\n'
    ),
    append("parts/LMP-0001/cad/seat.step", "ISO-10303-21;\n"),
)


@pytest.mark.parametrize(
    ("capture", "path", "expected"),
    [
        (
            NESTED_MODEL,
            "parts/LMP-0001/src/model.py",
            [
                minor("semver.interface_part_touched", "LMP-0001", ambiguous=True),
                minor("semver.model_changed", "LMP-0001"),
            ],
        ),
        (
            NESTED_STEP,
            "parts/LMP-0008/cad/bushing.step",
            [
                minor("semver.interface_part_touched", "LMP-0008", ambiguous=True),
                minor("semver.model_changed", "LMP-0008"),
            ],
        ),
        (
            NESTED_INPUT,
            "parts/LMP-0001/cad/seat.step",
            [
                minor("semver.input_changed", "seat_step"),
                minor("semver.interface_part_touched", "LMP-0001", ambiguous=True),
                minor("semver.model_changed", "LMP-0001"),
            ],
        ),
    ],
    ids=["nested-model", "nested-step", "nested-input"],
)
def test_a_file_below_a_fitted_parts_folder_at_any_depth_is_its_model(
    capture: dict[str, bytes], path: str, expected: list[dict[str, Any]]
) -> None:
    suggestion = _suggest(append(path, "ENDSEC;\n"), baseline=_baseline(capture=capture), capture=capture)

    assert (suggestion.suggested, reasons(suggestion)) == ("1.3.0", expected)


def test_a_float_rfc_8785_writes_without_a_fraction_reads_back_as_the_writer_held_it() -> None:
    large = edited(replace("parts/LMP-0011/part.toml", "width = 6.0\n", "width = 6.0\nreach = 1e16\n"))

    suggestion = _suggest(
        replace("parts/LMP-0011/part.toml", "reach = 1e16", "reach = 2e16"),
        baseline=_baseline(capture=large),
        capture=large,
    )

    assert (suggestion.suggested, reasons(suggestion)) == (
        "1.2.4",
        [patch("semver.parameter_changed", "LMP-0011/reach")],
    )


@pytest.mark.parametrize(
    "data",
    [
        b'{"key":"REQ-002","schema":"benchhand.requirement/1","text":"The arm shall reach."}',
        b'{"key":"REQ-001","schema":"benchhand.part/1","text":"The arm shall reach."}',
        b'{"key":"REQ-001","schema":"benchhand.requirement","text":"The arm shall reach."}',
    ],
    ids=["another-key", "another-kind", "no-schema-version"],
)
def test_an_entity_document_whose_envelope_isnt_its_paths_is_refused(data: bytes) -> None:
    result = suggest(_derived(dict(LAMP)), MACHINES, _damaged(REQ, data))

    assert isinstance(result, Finding)
    assert (result.code, result.subject) == ("save.previous_damaged", REQ)


NINES = "9" * (VERSION_NAME_MAX - len("1.2."))
"""The patch of ``1.2.<NINES>``, a version of exactly ``VERSION_NAME_MAX`` characters."""


@pytest.mark.parametrize(
    ("previous", "edit"),
    [
        (f"1.2.{NINES}", replace("parts/LMP-0011/part.toml", "width = 6.0", "width = 6.5")),
        (f"{NINES}.0.0", replace("interfaces.toml", "clearance_mm = 0.2", "clearance_mm = 0.3")),
    ],
    ids=["patch", "major"],
)
def test_a_previous_whose_bump_would_pass_the_version_name_limit_is_refused(
    previous: str, edit: Edit
) -> None:
    capture = dict(LAMP)
    edit(capture)

    result = suggest(_derived(capture), MACHINES, _baseline(previous))

    assert isinstance(result, Finding)
    assert (result.code, result.severity.value, result.subject, len(result.message) < 300) == (
        "save.version_too_long",
        "error",
        previous,
        True,
    )


def test_a_previous_at_the_version_name_limit_whose_bump_stays_within_it_is_suggested() -> None:
    suggestion = _suggest(
        append("parts/LMP-0011/model.py", "DEPTH = 2.0\n"), baseline=_baseline(f"{NINES}.0.0")
    )

    assert (suggestion.suggested, suggestion.bump) == (f"{NINES}.1.0", ManifestBumpLevel.minor)
