# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Kernel drift in a build: ``drift_accepted`` against the attached build of the version's previous version
(design-v8.7 §11, design-v4 §11's rules; §14 M4.4, bead bhn-hdcaj.4).

The builds are the saved lamp-fdm built by the real ``build_version`` on the in-process kernel of
``kernel/test_build_lock.py``, keyed by the preflight accessor of ``kernel/test_build_reuse.py``, and attached by the
real :func:`~benchhand_core.kernel.attach.attach`. The drift each build judges is the real
:func:`~benchhand_core.kernel.drift_base.drift_of`, whose base is read back from ``<P>/builds/<previous>``. A faked
runtime is a new environment key for ``kernel-cadquery`` in both the accessor and the launch record, so every part
misses the part cache and is built again. A perturbed STEP is the stand-in kernel writing other bytes for LMP-0004;
the stand-in's ``inspect`` measures a STEP's x extent by its file name."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.provider.protocol_schema import KernelPartRequest
from benchhand_core.kernel import build_job
from benchhand_core.kernel.attach import attach
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.drift import Baseline, Drift
from benchhand_core.kernel.drift_base import baseline_of, drift_of
from benchhand_core.kernel.process_stage import Processes
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.project.job import Job
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers.calls import HookOutcome
from project.save_support import World, saved, world

from kernel import test_build_reuse as reuse
from kernel.test_build_lock import LAUNCHED, Launching, launched
from kernel.test_build_reuse import KEYS, Accessor

LAMP = ("LMP-0001", "LMP-0003", "LMP-0004", "LMP-0008", "LMP-0009", "LMP-0010")
FAKED = "f" * 64
"""The faked runtime: another environment key of ``kernel-cadquery``, which builds every lamp part."""


@pytest.fixture
def lamp(tmp_path: Path) -> World:
    return world(tmp_path, lamp=True)


def _kernel(runtime: str | None = None, **options: Any) -> Launching:
    environments = dict(LAUNCHED)
    if runtime is not None:
        environments["kernel-cadquery"] = launched(runtime)
    return Launching(environments=environments, **options)


def _accessor(runtime: str | None = None) -> Accessor:
    return Accessor(keys={**KEYS, "kernel-cadquery": runtime} if runtime is not None else dict(KEYS))


def _build(  # noqa: PLR0913 - the build's own options, each its own argument
    project: World,
    version: str,
    runtime: str | None = None,
    kernel: Launching | None = None,
    drift: Callable[[Launching], Drift] | None = None,
    keyed: bool = True,
) -> tuple[BuildDone, Launching]:
    kernel = _kernel(runtime) if kernel is None else kernel
    judged = drift(kernel) if drift is not None else drift_of(project.open(), kernel, lambda: False)
    call = BuildCall(
        version, new_ulid(), processes=Processes(ProcessRegistry.of(FdmPlugin()), kernel), drift=judged
    )
    done = build_version(project.open(), kernel, call, _accessor(runtime) if keyed else None)
    assert isinstance(done, BuildDone), done
    return done, kernel


def _attached(project: World, version: str, *, keyed: bool = True) -> BuildDone:
    done, _ = _build(project, version, keyed=keyed)
    outcome = attach(project.open(), done)
    assert getattr(outcome, "outcome", None) == "attached", outcome
    return done


def _edit(project: World, relative: str, old: str, new: str) -> None:
    path = project.folder / relative
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new, 1))


def _second(project: World) -> str:
    """Save the lamp again with only its spec's text changed, which no part's source holds."""
    spec = project.folder / "spec.md"
    spec.write_text(spec.read_text() + "\nThe lamp is saved again.\n")
    return saved(project.save("the spec")).version


def _drift(done: BuildDone) -> CheckResult:
    (found,) = [each for each in done.checks if each.check == "drift_accepted"]
    return found


def _outcomes(found: CheckResult) -> dict[str, str]:
    assert found.report is not None
    return {pn: row["outcome"] for pn, row in found.report["parts"].items()}


def _drift_requests(kernel: Launching) -> list[tuple[str, str]]:
    """Each ``kernel/inspect`` request the drift sent: its operation and the folder it wrote to."""
    return [
        (asked["operation"], out_dir.name)
        for _, out_dir, asked, hook in kernel.requests
        if hook == "kernel/inspect" and out_dir.parent.name == "drift"
    ]


def _codes(done: BuildDone, code: str) -> list[str]:
    return sorted(str(each.subject) for each in done.findings if each.code == code)


def test_a_first_build_gives_not_applicable_with_drift_first_build(lamp: World) -> None:
    version = saved(lamp.save("the lamp")).version

    done, kernel = _build(lamp, version)

    found = _drift(done)
    assert (found.status.value, found.reason) == ("not_applicable", "drift.first_build")
    assert _drift_requests(kernel) == []
    assert _codes(done, "kernel.runtime_changed") == []


def test_a_faked_runtime_gives_kernel_runtime_changed_and_its_identical_steps_show_no_drift(
    lamp: World,
) -> None:
    _attached(lamp, saved(lamp.save("the lamp")).version)
    version = _second(lamp)

    done, kernel = _build(lamp, version, FAKED)

    assert _codes(done, "kernel.runtime_changed") == sorted(LAMP)
    assert {row["pn"]: row["state"] for row in done.rows} == dict.fromkeys(LAMP, "built")  # every key missed
    found = _drift(done)
    assert (found.status.value, found.reason) == ("pass", None)
    assert _outcomes(found) == dict.fromkeys(LAMP, "same")
    assert found.report is not None and found.report["runtime_changed"] == sorted(LAMP)
    assert _drift_requests(kernel) == []  # the same bytes need no kernel


def _perturbed(monkeypatch: pytest.MonkeyPatch, pn: str) -> None:
    real = reuse.step_of

    def step_of(part: KernelPartRequest) -> bytes:
        return real(part) + (b"perturbed\n" if part.pn == pn else b"")

    monkeypatch.setattr(reuse, "step_of", step_of)


def test_a_perturbed_step_warns_drift_measured_naming_the_part_and_both_measurements(
    lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _attached(lamp, saved(lamp.save("the lamp")).version)
    version = _second(lamp)
    _perturbed(monkeypatch, "LMP-0004")
    kernel = _kernel(FAKED, extents={"part.step": 99.0})  # this build's STEP measures 99 mm in x

    done, _ = _build(lamp, version, FAKED, kernel)

    found = _drift(done)
    assert (found.status.value, found.reason) == ("warn", "drift.measured")
    assert _outcomes(found) == {**dict.fromkeys(LAMP, "same"), "LMP-0004": "drift"}
    assert found.report is not None
    row = found.report["parts"]["LMP-0004"]
    assert row["base"]["bounds_mm"]["max"][0] != row["new"]["bounds_mm"]["max"][0] == 99.0  # noqa: PLR2004
    assert sorted(_drift_requests(kernel)) == [
        ("inspect", "cadquery-base-inspect"),
        ("inspect", "cadquery-new-inspect"),
        ("mass_props", "cadquery-base-mass_props"),
        ("mass_props", "cadquery-new-mass_props"),
    ]
    assert _codes(done, "kernel.runtime_changed") == sorted(LAMP)


def test_a_perturbed_step_the_current_reader_measures_within_tolerance_passes_as_no_measured_drift(
    lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _attached(lamp, saved(lamp.save("the lamp")).version)
    version = _second(lamp)
    _perturbed(monkeypatch, "LMP-0004")

    done, kernel = _build(lamp, version, FAKED)

    found = _drift(done)
    assert (found.status.value, found.reason) == ("pass", None)
    assert _outcomes(found) == {**dict.fromkeys(LAMP, "same"), "LMP-0004": "within"}
    assert "within the drift tolerance" in found.message
    assert len(_drift_requests(kernel)) == 4  # noqa: PLR2004 - inspect and mass_props on both sides


def test_a_measurement_the_kernel_doesn_t_give_is_unknown_with_drift_not_compared(
    lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _attached(lamp, saved(lamp.save("the lamp")).version)
    version = _second(lamp)
    _perturbed(monkeypatch, "LMP-0004")
    kernel = _kernel(FAKED, unknown=frozenset({"mass_props"}))

    done, _ = _build(lamp, version, FAKED, kernel)

    found = _drift(done)
    assert (found.status.value, found.reason) == ("unknown", "drift.not_compared")
    assert _outcomes(found)["LMP-0004"] == "unknown"


def test_a_previous_version_with_no_attached_build_is_unknown_and_never_a_first_build(lamp: World) -> None:
    saved(lamp.save("the lamp"))
    version = _second(lamp)

    done, _ = _build(lamp, version)

    found = _drift(done)
    assert (found.status.value, found.reason) == ("unknown", "drift.baseline_unavailable")
    assert found.report is not None and found.report["base"]["version"] == "0.1.0"


def _baseline(project: World, change: Callable[[Baseline], Baseline]) -> Callable[[Launching], Drift]:
    """The real drift of ``project``, with its baseline as ``change`` makes it."""

    def drift(kernel: Launching) -> Drift:
        def baseline(job: Job) -> Baseline:
            return change(baseline_of(project.open(), job))

        return Drift(baseline, kernel)

    return drift


def test_one_unreadable_base_step_beside_passing_parts_is_unknown_and_names_the_part(lamp: World) -> None:
    _attached(lamp, saved(lamp.save("the lamp")).version)
    version = _second(lamp)

    def unreadable(found: Baseline) -> Baseline:
        real = found.read
        return replace(found, read=lambda role: None if "LMP-0004" in role else real(role))

    done, _ = _build(lamp, version, drift=_baseline(lamp, unreadable))

    found = _drift(done)
    assert (found.status.value, found.reason) == ("unknown", "drift.baseline_unavailable")
    assert _outcomes(found) == {**dict.fromkeys(LAMP, "same"), "LMP-0004": "unknown"}
    assert "LMP-0004" in found.message


def test_a_build_with_no_part_whose_source_the_base_kept_is_not_applicable_with_drift_nothing_comparable(
    lamp: World,
) -> None:
    _attached(lamp, saved(lamp.save("the lamp")).version)
    version = _second(lamp)

    def all_changed(found: Baseline) -> Baseline:
        return replace(found, sources=dict.fromkeys(found.sources, "0" * 64))

    done, kernel = _build(lamp, version, drift=_baseline(lamp, all_changed))

    found = _drift(done)
    assert (found.status.value, found.reason) == ("not_applicable", "drift.nothing_comparable")
    assert _drift_requests(kernel) == []


def test_a_part_whose_parameter_changed_isn_t_compared_and_names_no_runtime_change(lamp: World) -> None:
    _attached(lamp, saved(lamp.save("the lamp")).version)
    _edit(lamp, "parts/LMP-0004/part.toml", "cap_wall = 3.0", "cap_wall = 3.25")
    version = saved(lamp.save("a thicker wall")).version

    done, kernel = _build(lamp, version, FAKED)

    found = _drift(done)
    assert (found.status.value, found.reason) == ("pass", None)
    assert _outcomes(found) == {**dict.fromkeys(LAMP, "same"), "LMP-0004": "changed"}
    assert _drift_requests(kernel) == []
    assert _codes(done, "kernel.runtime_changed") == sorted(set(LAMP) - {"LMP-0004"})  # compared parts alone


def test_the_baseline_is_the_previous_version_s_attached_build(lamp: World) -> None:
    first = saved(lamp.save("the lamp"))
    done = _attached(lamp, first.version)
    version = _second(lamp)
    seen: list[Baseline] = []

    def keep(found: Baseline) -> Baseline:
        seen.append(found)
        return found

    _build(lamp, version, drift=_baseline(lamp, keep))

    (found,) = seen
    assert found.previous == (first.version, str(first.version_commit))
    repo = pygit2.Repository(str(lamp.root))
    ref = next(name for name in repo.references if name.endswith(f"/builds/{first.version_commit}"))
    assert found.build_commit == str(repo.references[ref].target)
    assert found.receipt is not None and found.receipt["job_id"] == done.job_id


def test_parts_no_key_names_are_compared_by_their_manifest_source_hash(lamp: World) -> None:
    """The real host keys no part whose environment key doesn't cover its provider's code, as a checkout's kernel
    with its placeholder pins: such a build reuses nothing and its receipt names no key document, yet each part whose
    manifest source hash is the base's is still compared (found running the real kernels, M4.4)."""
    _attached(lamp, saved(lamp.save("the lamp")).version, keyed=False)
    version = _second(lamp)

    done, _ = _build(lamp, version, keyed=False)

    receipt = json.loads((done.job.folder / "receipt.json").read_bytes())
    assert [row["pn"] for row in receipt["parts"] if "key_document" not in row] == list(LAMP)
    found = _drift(done)
    assert (found.status.value, found.reason) == ("pass", None)
    assert _outcomes(found) == dict.fromkeys(LAMP, "same")


# PR #1408 r1 review: drift never passes on missing or unusable evidence

_CADQUERY = re.compile(r"\n# provider: kernel-cadquery\n.*?(?=\n# provider: |\Z)", re.DOTALL)


def _before_measurement(monkeypatch: pytest.MonkeyPatch, *roles: str) -> None:
    """Remove ``roles`` from the job directory just before the build's final measurement of its outputs."""
    real = build_job._measured

    def measured(job: Job, plan: Any) -> Any:
        for role in roles:
            (job.folder / role).unlink()
        return real(job, plan)

    monkeypatch.setattr(build_job, "_measured", measured)


def test_a_current_lock_removed_before_the_final_measurement_is_unknown_and_never_a_pass(
    lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _attached(lamp, saved(lamp.save("the lamp")).version)
    version = _second(lamp)
    _before_measurement(monkeypatch, "env/lock.txt")

    done, _ = _build(lamp, version)

    found = _drift(done)
    assert (found.status.value, found.reason) == ("unknown", "drift.not_compared")
    assert _outcomes(found) == dict.fromkeys(LAMP, "unknown")
    assert "kernel-cadquery" in found.report["parts"]["LMP-0004"]["message"]  # type: ignore[index]


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(lambda text: _CADQUERY.sub("", text), id="no kernel section"),
        pytest.param(
            lambda text: re.sub(r"(# provider: kernel-cadquery\n# environment-key: )[0-9a-f]+", r"\1", text),
            id="a blank key",
        ),
        pytest.param(
            lambda text: text + "".join(found.group(0) for found in _CADQUERY.finditer(text)),
            id="the section twice",
        ),
    ],
)
def test_a_base_lock_without_one_key_of_the_part_s_kernel_is_unknown_and_never_a_pass(
    lamp: World, change: Callable[[str], str]
) -> None:
    _attached(lamp, saved(lamp.save("the lamp")).version)
    version = _second(lamp)

    def lock(found: Baseline) -> Baseline:
        real = found.read
        before = real("env/lock.txt")
        assert before is not None and _CADQUERY.search(before.decode())
        after = change(before.decode()).encode()
        assert after != before
        return replace(found, read=lambda role: after if role == "env/lock.txt" else real(role))

    done, _ = _build(lamp, version, drift=_baseline(lamp, lock))

    found = _drift(done)
    assert (found.status.value, found.reason) == ("unknown", "drift.not_compared")
    assert set(_outcomes(found).values()) == {"unknown"}


def test_a_part_whose_step_is_lost_before_the_final_measurement_is_unknown_and_the_build_isn_t_attached(
    lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _attached(lamp, saved(lamp.save("the lamp")).version)
    version = _second(lamp)
    _before_measurement(monkeypatch, "step/LMP-0004.step")

    done, _ = _build(lamp, version)

    assert done.failed
    assert getattr(attach(lamp.open(), done), "outcome", None) != "attached"
    found = _drift(done)
    assert (found.status.value, found.reason) == ("unknown", "drift.not_compared")
    assert _outcomes(found) == {**dict.fromkeys(LAMP, "same"), "LMP-0004": "unknown"}
    assert "LMP-0004" in found.message


@dataclass
class _InvalidBase(Launching):
    """:class:`Launching` whose ``inspect`` of the base build's STEP files marks each of them invalid."""

    def request(self, name: str, out_dir: Path, stage: Any, hook: str = "kernel/build") -> HookOutcome:
        reply = super().request(name, out_dir, stage, hook)
        if hook == "kernel/inspect" and out_dir.name.endswith("-base-inspect") and reply.result is not None:
            for row in reply.result["output"]["values"]["parts"]:
                row["valid"] = False
        return reply


def test_matching_measurements_of_a_base_the_current_reader_marks_invalid_are_unknown_and_never_a_pass(
    lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _attached(lamp, saved(lamp.save("the lamp")).version)
    version = _second(lamp)
    _perturbed(monkeypatch, "LMP-0004")
    kernel = _InvalidBase(environments=_kernel(FAKED).environments)  # every part is built again

    done, _ = _build(lamp, version, FAKED, kernel)

    found = _drift(done)
    assert (found.status.value, found.reason) == ("unknown", "drift.not_compared")
    assert _outcomes(found) == {**dict.fromkeys(LAMP, "same"), "LMP-0004": "unknown"}
    assert "invalid" in found.report["parts"]["LMP-0004"]["message"]  # type: ignore[index]
    assert len(_drift_requests(kernel)) == 4  # noqa: PLR2004 - both sides were measured
