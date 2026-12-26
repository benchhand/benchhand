# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Kernel drift in a build: the result of ``drift_accepted`` (design-v8.7 §11, which keeps design-v4 §11's rules
with two fixes; §2 Release reading; M4.4, bead bhn-hdcaj.4).

The base build is the attached build of the version's ``previous`` (its manifest's line edge), read whole from
``<P>/builds/<previous>`` (:mod:`~benchhand_core.kernel.drift_base`). Drift is judged once per build, on
:data:`~benchhand_core.checks.expected.PROJECT`, as v4's one ``--accept-drift`` was: one release waiver accepts it,
and the result's ``report`` names each part and what was found of it.

- **A first build**, of a version with no ``previous``, is ``not_applicable`` with ``drift.first_build``: the pair is
  declared inapplicable before matching, so no result credits it.
- **No base build.** A ``previous`` whose build isn't attached whole is ``unknown`` with
  ``drift.baseline_unavailable``, never a first build.
- **What is compared.** A part built or reused in this build that the base build holds too, on the same kernel (the
  stage folder its files are in, ``kernel/<kernel>/parts/<PN>/``), whose source hash in this version's manifest is
  the base version's: the hash of its files under ``parts/<PN>/`` and ``lib/`` and its bound inputs (§2). The
  manifest gives it whether or not the part has a key, so a build that reuses nothing compares too. A part the base
  lacks, or whose source or kernel changed, is not compared: its change is the version's. A part either manifest
  gives no source hash of, or whose kernel isn't known, is ``unknown`` with ``drift.not_compared``. A part the base
  build's STEP can't be read of is ``unknown`` with ``drift.baseline_unavailable``.
- **How.** Two STEP files with the same bytes, or the same data section, show no drift with no kernel. Any other pair
  is measured by the current reader, the provider of the part's kernel: ``inspect`` for its solids and bounds and
  ``mass_props`` for its volume, on both files. Within v4's tolerances (bounds within 1e-3 mm on each axis, volume
  within 1e-6 of its size, solids exact) there is no measured drift, which is not shape equality; outside them the
  part drifts. A part with no usable measurement is ``unknown`` with ``drift.not_compared``, as are parts a cancel
  came before.
- **The result.** Any unknown part makes it ``unknown``, since a pass beside an unknown is never a pass (constitution
  V); else a part that drifts makes it ``warn`` with ``drift.measured``; else, with a part compared, ``pass``. With
  none compared and none unknown, the pair is declared inapplicable with ``drift.nothing_comparable``.
- **A runtime change.** A compared part whose kernel provider's environment key in this build's ``env/lock.txt``
  isn't the one in the base build's gives the warning ``kernel.runtime_changed``, whatever its geometry shows (§11:
  each part is then built again and compared). With either lock missing, no runtime is known and none is reported.

Nothing here writes outside the job directory: the base STEP files are copied below its ``drift/`` folder for the
kernel to read."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol

from benchhand_contracts import Finding
from benchhand_contracts.models.process.check_result_schema import CheckResult, CheckResultStatus
from benchhand_contracts.models.provider.protocol_schema import (
    KernelInspectPartsOutput,
    KernelMassPropsOutput,
    KernelName,
)

from benchhand_core.checks.expected import ExpectedPair, ExpectedSet
from benchhand_core.checks.matching import passed, result
from benchhand_core.checks.outputs import ENV_LOCK_ROLE
from benchhand_core.kernel.assemble_stage import PartFiles
from benchhand_core.kernel.geometry_diff import data_sha256, step_role
from benchhand_core.kernel.sweep_stage import inspection_of
from benchhand_core.project.job import Job, make_new_job_folder, publish_in_job
from benchhand_core.providers import ProviderFailure
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.record.finding import warning
from benchhand_core.storage.inside import read_regular

__all__ = [
    "BASELINE_UNAVAILABLE",
    "DRIFT_CHECK",
    "FIRST_BUILD",
    "MEASURED",
    "NOTHING_COMPARABLE",
    "NOT_COMPARED",
    "RUNTIME_CHANGED",
    "Baseline",
    "BuiltParts",
    "Drift",
    "Drifted",
    "Inspecting",
    "drift_check",
]

DRIFT_CHECK = "drift_accepted"
FIRST_BUILD = "drift.first_build"
BASELINE_UNAVAILABLE = "drift.baseline_unavailable"
NOTHING_COMPARABLE = "drift.nothing_comparable"
MEASURED = "drift.measured"
NOT_COMPARED = "drift.not_compared"
RUNTIME_CHANGED = "kernel.runtime_changed"
BOUNDS_MM = 1e-3
"""v4's tolerance of a bound, per axis, in mm."""
VOLUME_RELATIVE = 1e-6
"""v4's tolerance of a volume, relative to the larger of the two."""
STEP_CAP = 1 << 30
"""The most bytes of one STEP file read, the kernel's bound of one file."""
DRIFT_OUT = "drift"
_INSPECT = "kernel/inspect"
_DONE = frozenset({"built", "reused"})
_STAGED = re.compile(r"^kernel/(?P<kernel>[a-z0-9]+)/parts/(?P<pn>[^/]+)/")
_PROVIDER, _KEY = "# provider: ", "# environment-key: "
_LOCK_CAP = 1 << 20


def _never() -> bool:
    return False


def _nothing(_role: str) -> bytes | None:
    return None


@dataclass(frozen=True)
class Baseline:
    """The base a build's drift is judged against: ``previous``, the version's previous version and its commit,
    None for a first build; ``sources``, each part's source hash in that version's manifest; the attached
    ``build_commit`` and ``receipt`` of that version, None when no whole build of it is attached, with ``why``; and
    ``read``, the bytes of an output of that build by role, None when they can't be read as its receipt lists
    them."""

    previous: tuple[str, str] | None
    sources: Mapping[str, str] = field(default_factory=dict)
    build_commit: str | None = None
    receipt: Mapping[str, Any] | None = None
    why: str = ""
    read: Callable[[str], bytes | None] = _nothing


class Inspecting(Protocol):
    """The way a build reaches a kernel provider's ``kernel/inspect`` hook: one request on the provider ``name``."""

    def request(
        self, name: str, out_dir: Path, stage: Mapping[str, Any], hook: str = "kernel/build"
    ) -> HookOutcome | ProviderFailure:
        """One ``hook`` request of ``stage`` on ``name``, writing below ``out_dir``."""
        ...


@dataclass(frozen=True)
class Drift:
    """What a build judges drift with: ``baseline`` gives the base of the job's version, ``kernel`` measures, and
    ``cancelled`` says whether the job accepted a cancel, after which nothing is sent."""

    baseline: Callable[[Job], Baseline]
    kernel: Inspecting
    cancelled: Callable[[], bool] = _never


@dataclass(frozen=True)
class BuiltParts:
    """What the build holds of its parts: each part's state, its receipt row, the role and sha256 of its STEP and
    its verified geometry, by part number."""

    job: Job
    states: Mapping[str, Mapping[str, Any]]
    parts: Mapping[str, Mapping[str, Any]]
    steps: Mapping[str, tuple[str, str]]
    geometry: Mapping[str, PartFiles]


@dataclass(frozen=True)
class Drifted:
    """The expected set, with ``drift_accepted`` built or declared inapplicable, its result, and the warnings."""

    expected: ExpectedSet
    results: tuple[CheckResult, ...] = ()
    findings: tuple[Finding, ...] = ()


@dataclass(frozen=True)
class _Part:
    """What was found of one part: ``kind`` is ``same``, ``within``, ``drift``, ``changed``, ``new`` or
    ``unknown``, the last with its ``code``."""

    kind: str
    message: str
    code: str | None = None
    detail: Mapping[str, Any] = field(default_factory=dict)

    def report(self) -> dict[str, Any]:
        found: dict[str, Any] = {"outcome": self.kind, "message": self.message, **self.detail}
        if self.code is not None:
            found["code"] = self.code
        return found


@dataclass(frozen=True)
class _Pending:
    """A part to measure: its kernel, the base STEP's bytes and sha256, and this build's STEP."""

    pn: str
    kernel: str
    base: bytes
    base_sha256: str
    new: PartFiles


@dataclass
class _Survey:
    parts: dict[str, _Part] = field(default_factory=dict)
    pending: list[_Pending] = field(default_factory=list)
    runtime: list[Finding] = field(default_factory=list)


def _pair(expected: ExpectedSet) -> ExpectedPair | None:
    found = [pair for pair in expected.pairs if pair.check == DRIFT_CHECK]
    return found[0] if len(found) == 1 else None


def _declared(expected: ExpectedSet, reason: str) -> ExpectedSet:
    """``expected`` with ``drift_accepted`` declared inapplicable for ``reason``: matching records it
    ``not_applicable`` with that reason, and no result can stand for it."""
    return ExpectedSet(
        tuple(
            replace(pair, inapplicable=reason, gap=None) if pair.check == DRIFT_CHECK else pair
            for pair in expected.pairs
        )
    )


def drift_check(drift: Drift | None, expected: ExpectedSet, built: BuiltParts) -> Drifted:
    """The ``drift_accepted`` result of the build ``built`` against its base (the module's rules), with the expected
    set it is matched against. A build given no ``drift``, or whose expected set holds no ``drift_accepted`` or
    leaves it out of its list, judges nothing and keeps the set as it is."""
    pair = _pair(expected)
    if drift is None or pair is None or pair.excluded:
        return Drifted(expected)
    baseline = drift.baseline(built.job)
    if baseline.previous is None:
        return Drifted(_declared(expected, FIRST_BUILD))
    expected = expected.built(DRIFT_CHECK)
    base = _base_report(baseline)
    if baseline.receipt is None:
        message = f"the base build, of {baseline.previous[0]}, can't be read: {baseline.why}"
        found = result(pair, CheckResultStatus.unknown, BASELINE_UNAVAILABLE, message, {"base": base})
        return Drifted(expected, (found,))
    survey = _survey(baseline, baseline.receipt, built)
    _measure(drift, built.job, survey)
    findings = tuple(survey.runtime)
    if survey.parts and all(each.kind in ("changed", "new") for each in survey.parts.values()):
        return Drifted(_declared(expected, NOTHING_COMPARABLE), (), findings)
    if not survey.parts:
        message = "no part of this build was built or reused, so none is compared with the base build"
        found = result(pair, CheckResultStatus.unknown, NOT_COMPARED, message, {"base": base})
        return Drifted(expected, (found,), findings)
    report = {
        "base": base,
        "parts": {pn: each.report() for pn, each in sorted(survey.parts.items())},
        "runtime_changed": sorted(str(each.subject) for each in survey.runtime),
    }
    return Drifted(expected, (_judged(pair, baseline.previous[0], survey.parts, report),), findings)


def _base_report(baseline: Baseline) -> dict[str, Any]:
    version, commit = baseline.previous or ("", "")
    found = {"version": version, "version_commit": commit}
    return found | ({"build_commit": baseline.build_commit} if baseline.build_commit else {})


def _judged(
    pair: ExpectedPair, version: str, parts: Mapping[str, _Part], report: dict[str, Any]
) -> CheckResult:
    unknown = sorted(pn for pn, each in parts.items() if each.kind == "unknown")
    drifted = sorted(pn for pn, each in parts.items() if each.kind == "drift")
    compared = sorted(pn for pn, each in parts.items() if each.kind in ("same", "within", "drift"))
    if unknown:
        codes = {parts[pn].code for pn in unknown}
        code = BASELINE_UNAVAILABLE if BASELINE_UNAVAILABLE in codes else NOT_COMPARED
        also = f"; {', '.join(drifted)} drifted" if drifted else ""
        message = f"drift against {version} isn't known for {', '.join(unknown)}{also}"
        return result(pair, CheckResultStatus.unknown, code, message, report)
    if drifted:
        message = f"{', '.join(drifted)} drifted from the build of {version} outside v4's tolerances"
        return result(pair, CheckResultStatus.warn, MEASURED, message, report)
    message = (
        f"no measured drift from the build of {version} on {', '.join(compared)}, which isn't shape equality"
    )
    return passed(pair, message, report)


def _survey(baseline: Baseline, receipt: Mapping[str, Any], built: BuiltParts) -> _Survey:
    """What each part of this build is against the base: settled, or to measure."""
    base_rows = {row["pn"]: row for row in receipt.get("parts", [])}
    runtimes = (_runtimes(baseline.read(ENV_LOCK_ROLE)), _runtimes(_lock_bytes(built.job)))
    survey = _Survey()
    for pn in sorted(built.steps):
        if built.states.get(pn, {}).get("state") not in _DONE:
            continue
        if pn not in base_rows:
            survey.parts[pn] = _Part("new", f"the base build has no {pn}")
            continue
        survey.parts[pn] = _part(pn, (receipt, baseline, runtimes), built, survey)
    return survey


def _part(
    pn: str,
    base: tuple[Mapping[str, Any], Baseline, tuple[Mapping[str, str], Mapping[str, str]]],
    built: BuiltParts,
    survey: _Survey,
) -> _Part:
    receipt, baseline, (was, now) = base
    kernel = _kernel_of([row["role"] for row in receipt.get("outputs", []) if row.get("subject") == pn], pn)
    files = built.geometry.get(pn)
    ours = _kernel_of([_relative(files.step, built.job.folder)], pn) if files is not None else None
    if kernel is None or ours is None:
        return _Part("unknown", f"the kernel of {pn} in this build or the base's isn't known", NOT_COMPARED)
    if kernel != ours:
        return _Part("changed", f"{pn} was built on {kernel} in the base build and on {ours} in this one")
    revision = built.job.revisions.get(pn)
    source = baseline.sources.get(pn)
    if revision is None or source is None:
        return _Part(
            "unknown", f"the manifest of this version or the base's has no source hash of {pn}", NOT_COMPARED
        )
    if revision.source_sha256 != source:
        return _Part("changed", f"{pn}'s source or bound inputs changed since the base version")
    provider = f"kernel-{kernel}"
    if provider in was and provider in now and was[provider] != now[provider]:
        survey.runtime.append(_runtime_changed(pn, kernel, (was[provider], now[provider])))
    role = step_role(receipt.get("outputs", []), pn)
    data = baseline.read(role) if role is not None else None
    if data is None:
        return _Part("unknown", f"the base build's STEP of {pn} can't be read", BASELINE_UNAVAILABLE)
    return _settled(pn, kernel, data, built, survey)


def _relative(path: Path, folder: Path) -> str:
    """``path`` below ``folder``, ``/``-separated, or empty when it isn't below it."""
    return path.relative_to(folder).as_posix() if path.is_relative_to(folder) else ""


def _kernel_of(roles: Sequence[str], pn: str) -> str | None:
    """The one kernel whose stage folder, ``kernel/<kernel>/parts/<PN>/``, holds a file of ``pn`` among ``roles``,
    else None."""
    found = {match["kernel"] for role in roles if (match := _STAGED.match(role)) and match["pn"] == pn}
    return found.pop() if len(found) == 1 else None


def _lock_bytes(job: Job) -> bytes | None:
    try:
        return read_regular(job.folder / ENV_LOCK_ROLE, _LOCK_CAP)
    except (OSError, ValueError):
        return None


def _runtimes(lock: bytes | None) -> dict[str, str]:
    """The environment key of each provider section of an ``env/lock.txt``, by provider; none without one."""
    found: dict[str, str] = {}
    provider: str | None = None
    for line in (lock or b"").decode("utf-8", "replace").splitlines():
        if line.startswith(_PROVIDER):
            provider = line[len(_PROVIDER) :].strip()
        elif line.startswith(_KEY) and provider is not None:
            found[provider] = line[len(_KEY) :].strip()
    return found


def _settled(pn: str, kernel: str, base: bytes, built: BuiltParts, survey: _Survey) -> _Part:
    files = built.geometry.get(pn)
    new = _step_bytes(files.step, built.steps[pn][1]) if files is not None else None
    if files is None or new is None:
        return _Part("unknown", f"this build's STEP of {pn} isn't its verified bytes", NOT_COMPARED)
    base_sha = hashlib.sha256(base).hexdigest()
    base_data = data_sha256(base)
    if base_sha == built.steps[pn][1] or (base_data is not None and base_data == data_sha256(new)):
        return _Part("same", f"{pn}'s STEP data is the base build's")
    survey.pending.append(_Pending(pn, kernel, base, base_sha, files))
    return _Part("unknown", f"{pn} wasn't measured", NOT_COMPARED)


def _step_bytes(path: Path, sha256: str) -> bytes | None:
    try:
        data = read_regular(path, STEP_CAP)
    except (OSError, ValueError):
        return None
    return data if hashlib.sha256(data).hexdigest() == sha256 else None


def _runtime_changed(pn: str, kernel: str, keys: tuple[str, str]) -> Finding:
    was, now = keys
    message = (
        f"{pn} was built on {kernel} in runtime {now[:12]}, and in {was[:12]} in the base build, so its geometry is "
        "compared with the base build's"
    )
    return warning(RUNTIME_CHANGED, ENV_LOCK_ROLE, message, subject=pn)


# Measuring


def _measure(drift: Drift, job: Job, survey: _Survey) -> None:
    """Measure each pending part on both sides and settle it."""
    if not survey.pending:
        return
    if drift.cancelled():
        _unmeasured(survey, survey.pending, "the build was cancelled before it was measured")
        return
    folder = make_new_job_folder(job, DRIFT_OUT)
    if isinstance(folder, Finding):
        _unmeasured(survey, survey.pending, folder.message)
        return
    by_kernel: dict[str, list[_Pending]] = {}
    for each in survey.pending:
        by_kernel.setdefault(each.kernel, []).append(each)
    for kernel, pending in sorted(by_kernel.items()):
        found = _measured(drift, job, kernel, pending)
        if isinstance(found, str):
            _unmeasured(survey, pending, found)
            continue
        for each in pending:
            survey.parts[each.pn] = _compared(each.pn, found[0].get(each.pn), found[1].get(each.pn))


def _unmeasured(survey: _Survey, pending: Sequence[_Pending], why: str) -> None:
    for each in pending:
        survey.parts[each.pn] = _Part("unknown", f"{each.pn} wasn't measured: {why}", NOT_COMPARED)


Metrics = dict[str, dict[str, Any]]


def _measured(
    drift: Drift, job: Job, kernel: str, pending: Sequence[_Pending]
) -> tuple[Metrics, Metrics] | str:
    """The metrics of each pending part of ``kernel``, in the base build and in this one, or why there are none."""
    try:
        provider = f"kernel-{KernelName(kernel).value}"
    except ValueError:
        return f"its kernel request names no kernel ({kernel!r})"
    sides: list[Metrics] = []
    for side in ("base", "new"):
        geometry = _geometry(job, kernel, side, pending)
        if isinstance(geometry, str):
            return geometry
        found = _side(drift, job, (provider, f"{kernel}-{side}"), geometry)
        if isinstance(found, str):
            return found
        sides.append(found)
    return sides[0], sides[1]


def _geometry(job: Job, kernel: str, side: str, pending: Sequence[_Pending]) -> list[dict[str, Any]] | str:
    """The ``PartGeometry`` of each pending part on ``side``. A base STEP is copied into the job's ``drift/``
    folder; the kernel reads no GLB for these operations, so a base part names its STEP for both."""
    geometry = []
    for each in pending:
        if side == "new":
            step = {"path": str(each.new.step), "sha256": each.new.step_sha256}
            glb = {"path": str(each.new.glb), "sha256": each.new.glb_sha256}
        else:
            written = publish_in_job(job, f"{DRIFT_OUT}/{kernel}-{each.pn}.step", each.base)
            if isinstance(written, Finding):
                return written.message
            step = glb = {"path": str(written), "sha256": each.base_sha256}
        geometry.append({"pn": each.pn, "step": step, "glb": glb, "source": "built"})
    return geometry


def _side(drift: Drift, job: Job, named: tuple[str, str], geometry: list[dict[str, Any]]) -> Metrics | str:
    """Each part's solids, bounds and volume on one side: an ``inspect`` and a ``mass_props`` request."""
    provider, label = named
    pns = [each["pn"] for each in geometry]
    metrics: Metrics = {pn: {} for pn in pns}
    for operation, model in (("inspect", KernelInspectPartsOutput), ("mass_props", KernelMassPropsOutput)):
        out = make_new_job_folder(job, f"{DRIFT_OUT}/{label}-{operation}")
        if isinstance(out, Finding):
            return out.message
        asked = {"operation": operation, "geometry": geometry, "parts": pns}
        output, finding, _ = inspection_of(
            provider, drift.kernel.request(provider, out, asked, _INSPECT), operation, model
        )
        if output is None:
            return f"{provider} gave no {operation}" + (f": {finding.message}" if finding is not None else "")
        rows = [row.model_dump(mode="json") for row in output.values.parts]
        if sorted(row["pn"] for row in rows) != sorted(pns):
            return f"{provider}'s {operation} doesn't answer for exactly the parts asked"
        for row in rows:
            metrics[row["pn"]] |= row
    return metrics


def _compared(pn: str, base: Mapping[str, Any] | None, new: Mapping[str, Any] | None) -> _Part:
    """v4's comparison of one part's two measurements."""
    if not base or not new:
        return _Part("unknown", f"{pn} has no measurement on one side", NOT_COMPARED)
    detail = {
        "base": {key: base[key] for key in ("solids", "bounds_mm", "volume_mm3")},
        "new": {key: new[key] for key in ("solids", "bounds_mm", "volume_mm3")},
    }
    outside = _outside(base, new)
    if outside:
        return _Part("drift", f"{pn} drifted: {'; '.join(outside)}", None, detail)
    return _Part("within", f"{pn} is within v4's tolerances of the base build", None, detail)


def _outside(base: Mapping[str, Any], new: Mapping[str, Any]) -> list[str]:
    found = []
    if base["solids"] != new["solids"]:
        found.append(f"solids {base['solids']} against {new['solids']}")
    for end in ("min", "max"):
        for axis, (was, now) in zip(
            "xyz", zip(base["bounds_mm"][end], new["bounds_mm"][end], strict=True), strict=True
        ):
            if abs(was - now) > BOUNDS_MM:
                found.append(f"{end} {axis} {was} against {now} mm")
    was, now = base["volume_mm3"], new["volume_mm3"]
    if abs(was - now) > VOLUME_RELATIVE * max(abs(was), abs(now)):
        found.append(f"volume {was} against {now} mm3")
    return found
