# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build judges ``readback``, ``mass_target``, ``features_present`` and ``no_interference`` (design-v8.7 §2 Expected
set, §14 M3.3b and M3.6; bead bhn-isgpj).

A saved ``lamp-fdm`` is built by the real ``build_version`` and each result is read from the ``checks.json`` it wrote.
The kernel is ``test_build_document``'s ``MeasuringKernel``: its build record of each part is a valid one that reads
back whole, measures 1,500 mm³ and names the part's STEP, unless a test replaces it. Its ``interference`` reply
passes every pair with no overlap, unless a test gives components. The lamp's two made parts are LMP-0001 (PETG,
1.27 g/cm³, ``mass_target_g = 313``) and LMP-0004 (``mass_target_g = 62``), and the flow's tolerance is 10 %."""

from __future__ import annotations

import hashlib
import json
import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Finding, violations
from benchhand_contracts.models.process.check_result_schema import CheckResult, CheckResultStatus
from benchhand_contracts.models.provider.protocol_schema import KernelInterferenceInput, KernelName
from benchhand_core.kernel import build_job, core_checks
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.interference_stage import KernelInterference, interference_of
from benchhand_core.project.load import REQUIREMENTS, judge
from benchhand_core.project.ulid import new_ulid
from benchhand_core.record.finding import error
from benchhand_core.release.requirements import by_pair, requirements_met
from project.save_support import World, saved, saving_failed_checks, world

from kernel.test_build_document import MeasuringKernel, record_of
from kernel.test_build_job import LAMP_PAIRS, interference_reply, late_lost
from kernel.test_build_reuse import _build as _build_reuse
from kernel.test_build_reuse import _edit, _lamp, _save, _states
from kernel.test_build_sweep import STALLED_NOTE, passed_deadline_advice, passed_deadline_report, timed_out

REQUEST = "https://benchhand.dev/contracts/provider/protocol.schema.json#/$defs/KernelInterferenceInput"
BOX = {"min": [0.0, 0.0, 0.0], "max": [1.0, 1.0, 1.0]}
OVERLAP = {"volume_mm3": 10.0, "bbox": BOX}
PETG = 1.27
"""The density of the lamp's PETG in g/cm³ (``tests/fixtures/lamp-fdm/materials.toml``)."""


@pytest.fixture(scope="module")
def lamp(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str]:
    found = world(tmp_path_factory.mktemp("lamp"), lamp=True)
    return found, saved(found.save("the lamp")).version


def _build(
    project: World, version: str, kernel: MeasuringKernel, parts: list[str] | None = None
) -> BuildDone:
    done = build_version(project.open(), kernel, BuildCall(version, new_ulid(), parts))
    assert isinstance(done, BuildDone), done
    return done


def _results(done: BuildDone, check: str) -> dict[str, dict[str, Any]]:
    """The results of ``check`` in the ``checks.json`` the build wrote, by subject."""
    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    return {each["subject"]: each for each in checks if each["check"] == check}


def _outcome(result: dict[str, Any]) -> tuple[str, str | None]:
    return result["status"], result.get("reason")


def _surfaces(done: BuildDone) -> tuple[dict[tuple[str, str], Any], dict[tuple[str, str], Any]]:
    """The outcome of each result by (check, subject): in the ``checks.json`` the build wrote, and in its own
    checks."""
    written = {
        (each["check"], each["subject"]): _outcome(each)
        for each in json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    }
    returned = {(each.check, each.subject): (each.status.value, each.reason) for each in done.checks}
    return written, returned


def _after_checks(monkeypatch: pytest.MonkeyPatch, remove: Any) -> None:
    """Run ``remove`` on the job's folder just after the build publishes ``checks.json``: the seam is
    ``test_build_motion``'s."""
    publish = build_job.publish_in_job

    def then_remove(job: Any, relative: str, data: bytes) -> Any:
        published = publish(job, relative, data)
        if relative == build_job.CHECKS_FILE:
            remove(job.folder)
        return published

    monkeypatch.setattr(build_job, "publish_in_job", then_remove)


def _record(pn: str, **changes: Any) -> bytes:
    """The valid record of ``pn`` with the ``readback`` and ``metrics`` members ``changes`` sets."""
    record = json.loads(record_of(pn))
    for key, value in changes.items():
        record["metrics" if key == "volume_mm3" else "readback"][key] = value
    return json.dumps(record).encode()


def _features(**held: list[str]) -> Any:
    """A features document of each part, naming the features ``held`` gives it, by part number with ``_`` for ``-``."""
    patch = {"point_mm": [0.0, 0.0, 0.0], "normal": [1.0, 0.0, 0.0], "support_type": "plane"}
    feature = {"kind": "plane_face", "source": "drawing_features", "locator": {"patches": [patch]}}

    def document(pn: str) -> bytes:
        names = held.get(pn.replace("-", "_"), [])
        body = {"features": dict.fromkeys(names, feature)}
        return json.dumps({"format": "benchhand.features/1", "parts": {pn: body}}).encode()

    return document


ALL_FEATURES = {
    "LMP_0001": ["seat"],
    "LMP_0003": ["head_clevis"],
    "LMP_0004": ["seat", "insert_hole", "knuckle_seating_face"],
    "LMP_0008": ["knurl"],
    "LMP_0009": ["knurl"],
    "LMP_0010": ["knurl"],
}
"""The features the lamp's interfaces name, on the part each end resolves to."""


# readback


def test_each_made_part_whose_record_reads_back_whole_passes_readback(lamp: tuple[World, str]) -> None:
    done = _build(*lamp, MeasuringKernel())

    assert {pn: _outcome(each) for pn, each in _results(done, "readback").items()} == {
        "LMP-0001": ("pass", None),
        "LMP-0004": ("pass", None),
    }


def test_a_part_whose_shape_reads_back_invalid_fails_readback_and_the_other_still_passes(
    lamp: tuple[World, str],
) -> None:
    done = _build(*lamp, MeasuringKernel(records={"LMP-0001": _record("LMP-0001", valid=False)}))

    assert {pn: _outcome(each) for pn, each in _results(done, "readback").items()} == {
        "LMP-0001": ("fail", "readback.invalid"),
        "LMP-0004": ("pass", None),
    }


def test_a_part_whose_solid_count_differs_from_its_request_fails_readback(lamp: tuple[World, str]) -> None:
    done = _build(*lamp, MeasuringKernel(records={"LMP-0004": _record("LMP-0004", solids_match=False)}))

    assert _outcome(_results(done, "readback")["LMP-0004"]) == ("fail", "readback.solids_mismatch")


def test_a_glb_whose_agreement_abstained_is_unknown_never_a_pass(lamp: tuple[World, str]) -> None:
    done = _build(*lamp, MeasuringKernel(records={"LMP-0004": _record("LMP-0004", agreement="unknown")}))

    assert _outcome(_results(done, "readback")["LMP-0004"]) == ("unknown", "readback.agreement_unknown")


def test_a_record_that_names_another_step_than_the_one_the_build_verified_is_unknown(
    lamp: tuple[World, str],
) -> None:
    done = _build(*lamp, MeasuringKernel(records={"LMP-0001": record_of("LMP-0001", step="e" * 64)}))

    assert _outcome(_results(done, "readback")["LMP-0001"]) == ("unknown", "readback.record_unread")


# mass_target


def test_mass_target_judges_the_measured_volume_times_the_density_against_the_target_and_the_flow_s_tolerance(
    lamp: tuple[World, str],
) -> None:
    """The lamp's parts state no infill, so each nominal solid mass is only an upper bound (bead bhn-b8h6v): one
    within the band can't show the printed part is, and one below it fails, as the print weighs less still."""
    records = {
        "LMP-0001": _record("LMP-0001", volume_mm3=250000.0),  # 317.5 g, where the target is 313 g
        "LMP-0004": _record("LMP-0004", volume_mm3=10000.0),  # 12.7 g, where the target is 62 g
    }

    done = _build(*lamp, MeasuringKernel(records=records))

    found = _results(done, "mass_target")
    assert {pn: _outcome(each) for pn, each in found.items()} == {
        "LMP-0001": ("unknown", "mass.upper_bound"),
        "LMP-0004": ("fail", None),
    }
    assert found["LMP-0001"]["measured"]["value"] == pytest.approx(250000.0 * PETG / 1000)
    assert (found["LMP-0001"]["measured"]["quantity"], found["LMP-0001"]["measured"]["unit"]) == ("mass", "g")
    assert found["LMP-0004"]["measured"]["value"] == pytest.approx(12.7)


def test_a_mass_target_result_that_keeps_its_limit_and_loses_its_measured_value_publishes_nothing(
    lamp: tuple[World, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review r1 of PR #1579 (bead bhn-po3d4): the contract refuses a ``limit`` with no ``measured`` value, and the
    generated model doesn't, so the build is stopped at ``_checks_bytes``: the real ``mass_target`` result of
    LMP-0004 is stripped of its ``measured`` as the sweep hands it over, and the build stops with
    ``build.checks_invalid`` at that result. No ``checks.json`` and no ``receipt.json`` is in its job directory, which
    is, so nothing is attached and the build gets no credit."""
    project, version = lamp
    mass_target = core_checks.mass.mass_target

    def without_measured(pn: str, *args: Any) -> CheckResult:
        made = mass_target(pn, *args)
        return made.model_copy(update={"measured": None}) if pn == "LMP-0004" else made

    monkeypatch.setattr(core_checks.mass, "mass_target", without_measured)
    job_id = new_ulid()

    done = build_version(project.open(), MeasuringKernel(), BuildCall(version, job_id, None))

    assert isinstance(done, Finding), done
    assert (done.code, done.path) == ("build.checks_invalid", "checks.json")
    assert done.pointer is not None and done.pointer.startswith("/checks/")
    assert done.message == (
        f"the build's checks break their contract at {done.pointer}: dependentRequired isn't met"
    )
    job = project.folder / ".benchhand" / "tmp" / f"job-{job_id}"
    assert (job / "owner.json").is_file()
    assert not (job / "checks.json").exists()
    assert not (job / "receipt.json").exists()


def _saved(
    factory: pytest.TempPathFactory, name: str, *, density: str, target: str, tolerance: str
) -> tuple[World, str]:
    """The lamp with PETG at ``density`` g/cm³, LMP-0004 printed solid with its target at ``target`` g, and the flow's
    tolerance at ``tolerance`` %. Solid, its nominal mass is its mass, not an upper bound."""
    found = world(factory.mktemp(name), lamp=True)
    _edit(found.folder / "parts/LMP-0004/part.toml", "[hints.fdm]\n", "[hints.fdm]\ninfill_pct = 100\n")
    _edit(found.folder / "materials.toml", "density_g_cm3 = 1.27", f"density_g_cm3 = {density}")
    _edit(found.folder / "parts/LMP-0004/part.toml", "mass_target_g = 62", f"mass_target_g = {target}")
    _edit(found.folder / "flow.toml", "tolerance_pct = 10", f"tolerance_pct = {tolerance}")
    return found, saved(found.save(name)).version


@pytest.fixture(scope="module")
def unit_density(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str]:
    """The lamp with PETG at 1 g/cm³, LMP-0004's target at 10 g and the flow's tolerance at 90 %, so its band is 1 g
    to 19 g and a volume of 1,000 mm³ is its lower bound."""
    return _saved(tmp_path_factory, "unit", density="1", target="10", tolerance="90")


@pytest.mark.parametrize(
    ("volume_mm3", "status"),
    [(999.9999999999999, "fail"), (1000.0, "pass")],
    ids=["a hair below the lower bound", "on the lower bound"],
)
def test_mass_target_compares_the_mass_with_both_bounds_exactly_and_includes_them(
    unit_density: tuple[World, str], volume_mm3: float, status: str
) -> None:
    """Review r1 of PR #1440: ``0.9999999999999999 - 10`` rounds to ``-9.0`` in binary floating point, so a rounded
    comparison passed a mass below the 1 g lower bound."""
    done = _build(
        *unit_density, MeasuringKernel(records={"LMP-0004": _record("LMP-0004", volume_mm3=volume_mm3)})
    )

    assert _outcome(_results(done, "mass_target")["LMP-0004"]) == (status, None)


_AT_MOST_1_G = """
[REQ-101]
text = "The head weighs at most 1 g"
priority = "must"
quantity = "mass"
limit = { max = 1, unit = "g" }
verified_by = [{ check = "mass_target", subject = "LMP-0004" }]
"""


def test_a_mass_a_hair_above_a_limit_is_never_credited_by_the_float_it_rounds_to(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    """PR #1440 delta review, P0: the next float above 1000/17 mm³ at 17 g/cm³ is a mass above 1 g that rounds to
    1.0; ``mass_target`` passes it within 1 g +/- 1 %, and the release gate compares the exact mass the result
    carries, so a requirement of at most 1 g isn't met."""
    project = _saved(tmp_path_factory, "hair", density="17", target="1", tolerance="1")
    volume = math.nextafter(1000 / 17, math.inf)

    done = _build(*project, MeasuringKernel(records={"LMP-0004": _record("LMP-0004", volume_mm3=volume)}))

    found = _results(done, "mass_target")["LMP-0004"]
    assert (_outcome(found), found["measured"]["value"]) == (("pass", None), 1.0)
    loaded = judge("requirements.toml", _AT_MOST_1_G, REQUIREMENTS)
    assert loaded.model is not None, loaded.findings
    results = [CheckResult.model_validate(found)]
    (met,) = requirements_met(loaded.model, by_pair(results), {})
    assert (met.status, met.reason) == (CheckResultStatus.fail, "requirement.not_met")


def test_a_part_whose_record_can_t_be_read_has_no_mass_to_judge(lamp: tuple[World, str]) -> None:
    done = _build(*lamp, MeasuringKernel(records={"LMP-0001": record_of("LMP-0001", step="e" * 64)}))

    assert _outcome(_results(done, "mass_target")["LMP-0001"]) == ("unknown", "measurement.missing")


# features_present


def test_features_present_passes_when_every_feature_an_interface_names_is_in_its_part_s_document(
    lamp: tuple[World, str],
) -> None:
    done = _build(*lamp, MeasuringKernel(features=_features(**ALL_FEATURES)))

    found = _results(done, "features_present")["project"]
    assert _outcome(found) == ("pass", None)
    assert [
        (each["interface"], each["pn"], each["feature"], each["status"])
        for each in found["report"]["features"]
    ][:4] == [
        ("IF-001", "LMP-0001", "seat", "present"),
        ("IF-001", "LMP-0008", "knurl", "present"),
        ("IF-003", "LMP-0004", "seat", "present"),
        ("IF-003", "LMP-0009", "knurl", "present"),
    ]


def test_features_present_fails_naming_a_feature_its_part_s_document_lacks(lamp: tuple[World, str]) -> None:
    held = {**ALL_FEATURES, "LMP_0004": ["seat", "knuckle_seating_face"]}  # no insert_hole

    done = _build(*lamp, MeasuringKernel(features=_features(**held)))

    found = _results(done, "features_present")["project"]
    assert _outcome(found) == ("fail", "features.missing")
    assert "insert_hole of LMP-0004 (IF-005)" in found["message"]


def test_features_present_is_unknown_when_a_part_has_no_document_that_can_be_read(
    lamp: tuple[World, str],
) -> None:
    """The stand-in's default features document is text, not a ``benchhand.features/1`` document."""
    done = _build(*lamp, MeasuringKernel())

    assert _outcome(_results(done, "features_present")["project"]) == ("unknown", "features.unread")


def test_a_missing_feature_is_not_turned_into_an_unknown_by_a_part_with_no_readable_document(
    lamp: tuple[World, str],
) -> None:
    held = {key: names for key, names in ALL_FEATURES.items() if key != "LMP_0009"}
    held["LMP_0004"] = ["seat", "knuckle_seating_face"]
    document = _features(**held)

    def features(pn: str) -> bytes:
        return b"not json" if pn == "LMP-0009" else document(pn)

    done = _build(*lamp, MeasuringKernel(features=features))

    assert _outcome(_results(done, "features_present")["project"]) == ("fail", "features.missing")


def test_a_build_list_that_leaves_features_present_out_still_expects_it_as_excluded(tmp_path: Path) -> None:
    """Review r1 of PR #1440: the lamp's interface ends name features, so the pair is applicable whatever the list
    says. Before, it had no applicability predicate, and leaving it out of ``[build].checks`` dropped the pair."""
    project = world(tmp_path, lamp=True)
    _edit(project.folder / "flow.toml", '  "features_present",\n', "")
    version = saved(project.save("no features_present")).version

    done = _build(project, version, MeasuringKernel(features=_features(**ALL_FEATURES)))

    assert _outcome(_results(done, "features_present")["project"]) == ("unknown", "check.excluded")
    receipt = json.loads((done.job.folder / "receipt.json").read_bytes())
    assert {"check": "features_present", "subject": "project"} in receipt["expected"]


def test_a_refused_interfaces_file_leaves_features_present_unknown_with_its_findings(tmp_path: Path) -> None:
    """Review r1 of PR #1440: a refused file was read as one that names no feature, so the pair was declared
    ``not_applicable``, which release reads as settled."""
    project = world(tmp_path, lamp=True)
    _edit(project.folder / "interfaces.toml", 'kind = "fit"', 'kind = "glued-ish"')
    with saving_failed_checks():  # a version an older benchhand saved over its failed save checks
        version = saved(project.save("a refused interfaces file")).version

    done = _build(project, version, MeasuringKernel(features=_features(**ALL_FEATURES)))

    found = _results(done, "features_present")["project"]
    assert _outcome(found) == ("unknown", "features.unread")
    assert "interfaces file is refused" in found["message"]
    assert found["report"]["interfaces"], "the file's findings are kept"


# no_interference


def test_one_interference_request_names_every_pair_of_the_scene_and_each_gets_a_result(
    lamp: tuple[World, str],
) -> None:
    kernel = MeasuringKernel()

    done = _build(*lamp, kernel)

    ((name, out_dir, request),) = kernel.interferences
    assert (name, out_dir) == (KernelName.cadquery, done.job.folder / "interference")
    asked = request.model_dump(mode="json", by_alias=True, exclude_none=True)
    assert violations(REQUEST, asked) == []
    sent = ["+".join(sorted(pair.split("+"))) for pair in LAMP_PAIRS]  # each pair's occurrences sorted
    assert [f"{each['a']}+{each['b']}" for each in asked["pairs"]] == sent
    assert {(each["occurrence"], each["pn"]) for each in asked["occurrences"]} == {
        ("base", "LMP-0001"),
        ("base-bushing", "LMP-0008"),
        ("upper-link", "LMP-0003"),
        ("head", "LMP-0004"),
        ("head-bushing", "LMP-0009"),
        ("head-insert", "LMP-0010"),
    }
    found = _results(done, "no_interference")
    assert list(found) == LAMP_PAIRS
    assert {_outcome(each) for each in found.values()} == {("pass", None)}


ASSEMBLY_ROLES = (
    "assemble/models/assembly/scene.step",
    "assemble/models/assembly/scene.glb",
    "step/product.step",
    "viewer/product.glb",
)
"""The four files of the assemble stage, each the scene the interference request was built from."""


@pytest.mark.parametrize("role", ASSEMBLY_ROLES)
def test_a_file_of_the_assembly_removed_after_checks_json_withdraws_each_interference_pass(
    lamp: tuple[World, str], monkeypatch: pytest.MonkeyPatch, role: str
) -> None:
    """PR #1903 review r1 (P1): the interference was measured over the scene the assemble stage wrote. A file of that
    stage removed just after ``checks.json`` leaves the build with no receipt and each pair that passed unknown with
    ``build.output_changed`` in ``checks.json`` and the build's checks. The old map judged the pairs only from the
    parts' files, so they stayed passing."""
    _after_checks(monkeypatch, lambda folder: (folder / role).unlink())

    done = _build(*lamp, MeasuringKernel())

    assert not (done.job.folder / "receipt.json").exists()
    written, returned = _surfaces(done)
    for surface in (written, returned):
        pairs = {
            subject: outcome for (check, subject), outcome in surface.items() if check == "no_interference"
        }
        assert pairs == dict.fromkeys(LAMP_PAIRS, ("unknown", "build.output_changed"))


@pytest.mark.parametrize("role", ["assemble/models/assembly/scene.step", "step/product.step"])
def test_a_file_of_the_assembly_lost_before_the_measurement_withdraws_each_interference_pass(
    lamp: tuple[World, str], monkeypatch: pytest.MonkeyPatch, role: str
) -> None:
    """PR #1903 review r1 (P2): the same file removed just before the measurement fails the assembly, and each pair
    that passed reads unknown with ``build.output_changed`` in ``checks.json`` and the build's checks. The old code
    credited them as measured, since the measurement withdrew only results judged from a failed part."""
    measure = build_job._measured  # noqa: SLF001

    def lost(job: Any, plan: Any) -> Any:
        (job.folder / role).unlink()
        return measure(job, plan)

    monkeypatch.setattr(build_job, "_measured", lost)

    done = _build(*lamp, MeasuringKernel())

    assert done.failed
    assert not (done.job.folder / "receipt.json").exists()
    written, returned = _surfaces(done)
    for surface in (written, returned):
        pairs = {
            subject: outcome for (check, subject), outcome in surface.items() if check == "no_interference"
        }
        assert pairs == dict.fromkeys(LAMP_PAIRS, ("unknown", "build.output_changed"))


PRESS_LIMITS = (
    'b = { occ = "base-bushing", feature = "knurl" }\n'
    'fit = { hole = "a", limits = { a = { size_mm = 5.0, lower_mm = 0.0, upper_mm = 0.012 }, '
    "b = { size_mm = 5.6, lower_mm = -0.05, upper_mm = 0.05 } } }"
)
"""IF-001 as a press fit: base's seat holds the bushing's knurl, with limits on both sides and no region."""


def test_a_press_fit_is_sent_with_its_features_and_a_file_of_both_parts_entries(tmp_path: Path) -> None:
    project = world(tmp_path, lamp=True)
    _edit(project.folder / "interfaces.toml", 'b = { occ = "base-bushing", feature = "knurl" }', PRESS_LIMITS)
    version = saved(project.save("IF-001 states its limits")).version
    kernel = MeasuringKernel(features=_features(**ALL_FEATURES))

    done = _build(project, version, kernel)

    ((_, out_dir, request),) = kernel.interferences
    assert {_outcome(each) for each in _results(done, "no_interference").values()} == {("pass", None)}
    asked = request.model_dump(mode="json", by_alias=True, exclude_none=True)
    assert violations(REQUEST, asked) == []
    fits = {f"{each['a']}+{each['b']}": each["fits"] for each in asked["pairs"] if "fits" in each}
    assert fits == {
        "base+base-bushing": [
            {
                "id": "IF-001",
                "hole": "base",
                "hole_feature": "seat",
                "shaft_feature": "knurl",
                "hole_diameter_mm": {"min": 5.0, "max": 5.012},
            }
        ]
    }
    path = Path(asked["features"]["path"])
    assert path == done.job.folder / "inspect-inputs" / "interference" / "features.json"
    assert not path.is_relative_to(out_dir)  # bead bhn-wbvdk: the host refuses a reply whose outDir holds it
    assert hashlib.sha256(path.read_bytes()).hexdigest() == asked["features"]["sha256"]
    document = json.loads(path.read_bytes())
    assert {pn: sorted(entry["features"]) for pn, entry in document["parts"].items()} == {
        "LMP-0001": ["seat"],
        "LMP-0008": ["knurl"],
    }


def test_a_features_document_a_press_fit_sweep_resolved_removed_after_checks_json_withdraws_its_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1903 review r1 (P1): the joint sweep resolved IF-001's press fit from the fresh features documents of
    LMP-0001 and LMP-0008. LMP-0001's is removed just after ``checks.json``: the build has no receipt, and each sweep
    row that passed reads unknown with ``build.output_changed`` in ``checks.json``, the build's checks and the report,
    while a declared exemption stays. The old map held no features document, so they stayed passing."""
    project = world(tmp_path, lamp=True)
    _edit(project.folder / "interfaces.toml", 'b = { occ = "base-bushing", feature = "knurl" }', PRESS_LIMITS)
    version = saved(project.save("IF-001 states its limits")).version
    kernel = MeasuringKernel(features=_features(**ALL_FEATURES))
    _after_checks(
        monkeypatch, lambda folder: next(folder.glob("kernel/*/parts/LMP-0001/features.json")).unlink()
    )

    done = _build(project, version, kernel)

    ((_, request),) = kernel.sweeps
    assert request.features is not None, "the sweep resolved a press fit"
    assert not (done.job.folder / "receipt.json").exists()
    found = late_lost(done, "joint_sweep")
    assert {(status, reason) for _, _, status, reason in found} == {
        ("unknown", "build.output_changed"),
        ("not_applicable", "joint.fixed"),
    }, found
    withdrawn = [each for each in found if each[3] == "build.output_changed"]
    assert {surface for surface, *_ in withdrawn} == {"checks", "checks.json", "report"}
    assert {subject for _, subject, *_ in withdrawn} == {"j-003/low", "j-003/high"}


def _overlapping(overlaps: dict[tuple[str, str], list[dict[str, Any]]]) -> MeasuringKernel:
    return MeasuringKernel(
        interfered=lambda request: KernelInterference(
            "kernel-cadquery", interference_reply(request, overlaps)
        )
    )


def test_an_overlap_no_fit_declares_fails_and_one_of_a_fit_with_no_region_is_unknown(
    lamp: tuple[World, str],
) -> None:
    """``base`` and ``base-bushing`` meet at IF-001 and ``upper-link`` and ``head`` at IF-006, fits that state no
    region; ``base`` and ``head`` have no interface."""
    kernel = _overlapping(
        {
            ("base", "base-bushing"): [OVERLAP],
            ("base", "head"): [OVERLAP],
            ("upper-link", "head"): [OVERLAP],
            ("head", "head-bushing"): [],
        }
    )

    done = _build(*lamp, kernel)

    found = _results(done, "no_interference")
    assert _outcome(found["base+base-bushing"]) == ("unknown", "interference.fit_unlocalized")
    assert _outcome(found["base+head"]) == ("fail", None)
    assert _outcome(found["head+head-bushing"]) == ("pass", None)
    assert found["base+head"]["report"]["components"][0]["verdict"] == "unintended"
    assert found["upper-link+head"]["report"]["declared_not_assessed"] == [
        {"interface": "IF-006", "declared": {"clearance_mm": 0.2}, "status": "declared, not assessed"}
    ]


def test_a_pair_the_reply_holds_no_row_for_is_not_credited(lamp: tuple[World, str]) -> None:
    def dropped(request: KernelInterferenceInput) -> KernelInterference:
        reply = interference_reply(request)
        reply.values.pairs[:] = [each for each in reply.values.pairs if (each.a, each.b) != ("base", "head")]
        return KernelInterference("kernel-cadquery", reply)

    done = _build(*lamp, MeasuringKernel(interfered=dropped))

    found = _results(done, "no_interference")
    assert _outcome(found["base+head"]) == ("unknown", "interference.not_run")
    assert _outcome(found["base+upper-link"]) == ("pass", None)


def test_a_failed_interference_call_leaves_every_pair_unknown_with_not_run(lamp: tuple[World, str]) -> None:
    failed = error("kernel.query_invalid", "kernel-cadquery", "no collision model")
    kernel = MeasuringKernel(interfered=lambda _request: KernelInterference("kernel-cadquery", None, failed))

    done = _build(*lamp, kernel)

    found = _results(done, "no_interference")
    assert {_outcome(each) for each in found.values()} == {("unknown", "interference.not_run")}
    assert list(found) == LAMP_PAIRS
    assert "no collision model" in found["base+head"]["message"]


def test_an_interference_the_host_stopped_at_its_deadline_is_a_timeout_naming_the_operation_and_the_deadline(
    lamp: tuple[World, str],
) -> None:
    """Bead bhn-yxku6: the host's own timeout of the ``interference`` request, at the 300 s default, leaves every pair
    ``interference.timeout``, never ``interference.not_run``: the message names the operation, the hook, the
    deadline and the setting to raise, and ends with the tail of the provider's standard error; the report holds the
    same facts."""
    stopped = interference_of("kernel-cadquery", timed_out("kernel-cadquery"))
    kernel = MeasuringKernel(interfered=lambda _request: stopped)

    done = _build(*lamp, kernel)

    found = _results(done, "no_interference")
    assert list(found) == LAMP_PAIRS
    assert {_outcome(each) for each in found.values()} == {("unknown", "interference.timeout")}
    assert found["base+head"]["report"] == passed_deadline_report("kernel-cadquery", "interference")
    message = found["base+head"]["message"]
    assert message == (
        "base+head has no interference measurement, so it isn't judged: "
        + passed_deadline_advice("kernel-cadquery", "interference")
        + "kernel-cadquery gave no interference"
        + STALLED_NOTE
    )


def test_a_build_of_some_parts_has_no_scene_so_each_pair_is_not_run_and_none_is_asked(
    lamp: tuple[World, str],
) -> None:
    kernel = MeasuringKernel()

    done = _build(*lamp, kernel, parts=["LMP-0001"])

    assert kernel.interferences == []
    found = _results(done, "no_interference")
    assert {_outcome(each) for each in found.values()} == {("unknown", "interference.not_run")}


# the final measurement


@dataclass
class ReplacingKernel(MeasuringKernel):
    """Replaces the published STEP of LMP-0004 while the interference is measured: after the checks were judged from
    it and before the build's final measurement."""

    def interference(
        self, kernel: KernelName, out_dir: Path, request: KernelInterferenceInput
    ) -> KernelInterference:
        job = out_dir.parent
        (step,) = [
            each
            for each in job.rglob("LMP-0004*.step")
            if each.relative_to(job).parts[0] not in {"kernel", "source"}
        ]
        os.chmod(step, 0o644)
        step.write_bytes(b"another step")
        return super().interference(kernel, out_dir, request)


def test_a_part_whose_published_step_changes_after_it_was_judged_is_withdrawn_from_every_check_that_read_it(
    lamp: tuple[World, str],
) -> None:
    done = _build(*lamp, ReplacingKernel(features=_features(**ALL_FEATURES)))

    changed = ("unknown", "build.output_changed")
    assert _outcome(_results(done, "readback")["LMP-0004"]) == changed
    assert _outcome(_results(done, "mass_target")["LMP-0004"]) == changed
    assert _outcome(_results(done, "readback")["LMP-0001"]) == ("pass", None)
    assert _outcome(_results(done, "features_present")["project"]) == changed
    assert {_outcome(each) for each in _results(done, "no_interference").values()} == {changed}


def test_a_step_removed_after_checks_json_is_published_withdraws_every_core_pass_judged_from_its_part(
    lamp: tuple[World, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review r1 of PR #1440: the recheck before the receipt finds LMP-0004's published STEP removed and withholds
    the receipt, but ``checks.json`` and the build's own checks kept the core passes judged from it. LMP-0004's
    ``mass_target`` failure stays the failure it is (PR #1489 review r1, P0). The seam is ``test_build_motion``'s."""
    _after_checks(monkeypatch, lambda folder: (folder / "step" / "LMP-0004.step").unlink())

    done = _build(*lamp, MeasuringKernel(features=_features(**ALL_FEATURES)))

    assert [finding.code for finding in done.errors] == ["build.output_changed"]
    assert not (done.job.folder / "receipt.json").exists()
    changed = ("unknown", "build.output_changed")
    dependent = [
        ("readback", "LMP-0004"),
        ("features_present", "project"),
        *(("no_interference", pair) for pair in LAMP_PAIRS),
    ]
    for surface in _surfaces(done):
        assert {key: surface[key] for key in dependent} == dict.fromkeys(dependent, changed)
        assert surface[("mass_target", "LMP-0004")] == ("fail", None)
        assert surface[("readback", "LMP-0001")] == ("pass", None), "a part whose files stand keeps its pass"
    assert [each.name for each in done.job.folder.iterdir() if each.name.endswith(".tmp")] == []


def _fresh_glb(folder: Path) -> None:
    (glb,) = (folder / "kernel").rglob("parts/LMP-0004/part.glb")
    glb.unlink()


def test_a_fresh_glb_removed_after_checks_json_is_published_withdraws_its_part_s_readback_and_the_receipt(
    lamp: tuple[World, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1440 delta review, P0: ``readback`` credits the agreement of the GLB the build verified, but a built
    part's GLB wasn't measured with the plan, so its loss after ``checks.json`` left the pass and a receipt that
    didn't name it."""
    _after_checks(monkeypatch, _fresh_glb)

    done = _build(*lamp, MeasuringKernel(features=_features(**ALL_FEATURES)))

    assert [finding.code for finding in done.errors] == ["build.output_changed"]
    assert not (done.job.folder / "receipt.json").exists()
    for surface in _surfaces(done):
        assert surface[("readback", "LMP-0004")] == ("unknown", "build.output_changed")
        assert surface[("readback", "LMP-0001")] == ("pass", None)


def test_a_whole_build_s_receipt_names_each_built_part_s_glb(lamp: tuple[World, str]) -> None:
    done = _build(*lamp, MeasuringKernel(features=_features(**ALL_FEATURES)))

    roles = {row["role"] for row in json.loads((done.job.folder / "receipt.json").read_bytes())["outputs"]}
    assert {f"kernel/cadquery/parts/{pn}/part.glb" for pn in ("LMP-0001", "LMP-0004")} <= roles


def test_a_build_that_already_failed_withdraws_the_passes_of_a_part_whose_step_is_removed_after_checks_json(
    lamp: tuple[World, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1440 delta review, P0: LMP-0001 fails, so no receipt is due and no recheck of the parts' files ran;
    LMP-0004's passes stood after its published STEP was removed. Its ``mass_target`` failure stays one (PR #1489
    review r1, P0)."""
    _after_checks(monkeypatch, lambda folder: (folder / "step" / "LMP-0004.step").unlink())

    done = _build(*lamp, MeasuringKernel(failing={"LMP-0001"}, features=_features(**ALL_FEATURES)))

    assert "build.output_changed" in [finding.code for finding in done.errors]
    changed = ("unknown", "build.output_changed")
    for surface in _surfaces(done):
        assert surface[("readback", "LMP-0004")] == changed
        assert surface[("mass_target", "LMP-0004")] == ("fail", None)


# a part reused from the part cache


def test_a_reused_part_is_judged_from_its_entry_s_record_and_the_built_part_from_its_own(
    tmp_path: Path,
) -> None:
    """The first build stores LMP-0001 with a 250,000 mm³ record whose GLB agreement abstained; the second changes
    LMP-0004 alone, so LMP-0001 is reused: its ``readback`` and ``mass_target`` are those of the entry's record, the
    built part's those of its own fresh one (1,200 mm³)."""

    def tamper(pn: str, record: dict[str, Any]) -> None:
        if pn == "LMP-0001":
            record["metrics"]["volume_mm3"] = 250000.0
            record["readback"]["agreement"] = "unknown"

    project = _lamp(tmp_path)
    _build_reuse(project, _save(project, "0.1.0"), tamper=tamper)
    _edit(project.folder / "parts/LMP-0004/part.toml", "cap_wall = 3.0", "cap_wall = 3.2")

    done, _ = _build_reuse(project, _save(project, "0.2.0"))

    assert _states(done)["LMP-0001"] == "reused"
    assert _states(done)["LMP-0004"] == "built"
    assert {pn: _outcome(each) for pn, each in _results(done, "readback").items()} == {
        "LMP-0001": ("unknown", "readback.agreement_unknown"),
        "LMP-0004": ("pass", None),
    }
    masses = _results(done, "mass_target")
    assert _outcome(masses["LMP-0001"]) == ("unknown", "mass.upper_bound")  # an infilled print: bhn-b8h6v
    assert masses["LMP-0001"]["measured"]["value"] == pytest.approx(317.5)
    assert _outcome(masses["LMP-0004"]) == ("fail", None)
    assert masses["LMP-0004"]["measured"]["value"] == pytest.approx(1.524)  # 1,200 mm³ at 1.27 g/cm³


def _feature_evidence(made_holds: list[str]) -> core_checks.Evidence:
    """A modelled part HEAD-0001, whose document holds ``made_holds``, joined by a fit to a STEP part BRG-0001, whose
    build gives an empty document, as a STEP import's does: no drawing_features hook runs for it."""
    import hashlib

    from benchhand_contracts.models.project.interfaces_schema import ProjectInterface
    from benchhand_contracts.models.project.part_schema import PartFile
    from benchhand_core.providers.artifacts import VerifiedArtifact

    documents = _features(HEAD_0001=made_holds)

    def document(pn: str) -> VerifiedArtifact:
        data = documents(pn)
        digest = hashlib.sha256(data).hexdigest()
        return VerifiedArtifact(
            f"parts/{pn}/features.json", "application/json", "features", len(data), digest, data
        )

    parts = {
        "HEAD-0001": PartFile.model_validate(
            {"title": "Head", "supply": "make", "material": "petg", "process": "fdm", "model": "model.py"}
        ),
        "BRG-0001": PartFile.model_validate({"title": "Bearing", "supply": "buy", "step": "BRG-0001.step"}),
    }
    fit = ProjectInterface.model_validate(
        {
            "kind": "fit",
            "a": {"occ": "HEAD-0001", "feature": "seat"},
            "b": {"occ": "BRG-0001", "feature": "bore"},
        }
    )
    return core_checks.Evidence(
        parts=parts,
        assembly=None,
        interfaces={"IF-001": fit},
        flow=None,
        done=set(parts),
        records={},
        steps={},
        glbs={},
        densities={},
        features={"HEAD-0001": document("HEAD-0001"), "BRG-0001": document("BRG-0001")},
    )


def test_a_feature_named_on_a_step_part_is_unread_not_missing_and_a_modelled_part_s_missing_one_still_fails() -> (
    None
):
    """A STEP part has no model, so nothing emits its features and its document is empty: a feature an interface
    names on it can't be looked up, which is ``unknown`` with ``features.unread``, never ``fail`` (M4.R, on the
    owner's gate-test record, all STEP parts). A modelled part's missing feature still fails (C-09)."""
    from benchhand_core.checks.expected import ExpectedPair, ExpectedSet

    expected = ExpectedSet((ExpectedPair("features_present", "project"),))

    (found,) = core_checks.judge_features(_feature_evidence(["seat"]), expected)
    assert (found.result.status, found.result.reason) == (CheckResultStatus.unknown, "features.unread")
    assert "bore of BRG-0001 (IF-001)" in found.result.message
    rows = {row["pn"]: row["status"] for row in (found.result.report or {})["features"]}
    assert rows == {"HEAD-0001": "present", "BRG-0001": "unread"}

    (missing,) = core_checks.judge_features(_feature_evidence([]), expected)
    assert (missing.result.status, missing.result.reason) == (CheckResultStatus.fail, "features.missing")
    assert "seat of HEAD-0001 (IF-001)" in missing.result.message
