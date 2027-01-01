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
- **What is compared.** A part this build asked for whose kernel gave it a STEP, or that the base build holds, is
  surveyed. One built or reused in this build that the base build holds too, on the same kernel (the stage folder
  its files are in, ``kernel/<kernel>/parts/<PN>/``), whose source hash in this version's manifest is the base
  version's, is compared: the hash of its files under ``parts/<PN>/`` and ``lib/`` and its bound inputs (§2). The
  manifest gives it whether or not the part has a key, so a build that reuses nothing compares too. A part the base
  version lacks, or whose source or kernel changed, is not compared: its change is the version's. A part the base
  version holds with this source but whose row its build lacks is ``unknown`` with ``drift.baseline_unavailable``:
  the base version's manifest, not the base build's receipt, says which parts exist. A part that otherwise qualifies
  but that this build holds no verified STEP of, such as one whose STEP was lost before the final measurement, is
  ``unknown`` with ``drift.not_compared``. A part either manifest gives no source hash of, or whose kernel isn't
  known, is ``unknown`` with ``drift.not_compared``. A part the base build's STEP can't be read of is ``unknown``
  with ``drift.baseline_unavailable``.
- **How.** Two STEP files with the same bytes, or the same data section, show no drift with no kernel. Any other pair
  is measured by the current reader, the provider of the part's kernel: ``inspect`` for its solids and bounds and
  ``mass_props`` for its volume, on both files. Within v4's tolerances (bounds within 1e-3 mm on each axis, volume
  within 1e-6 of its size, solids exact) there is no measured drift, which is not shape equality; outside them the
  part drifts. A part with no usable measurement is ``unknown`` with ``drift.not_compared``, as are parts a cancel
  came before and a part the current reader marks ``valid: false`` on either side.
- **The result.** Any unknown part makes it ``unknown``, since a pass beside an unknown is never a pass (constitution
  V); else a part that drifts makes it ``warn`` with ``drift.measured``; else, with a part compared, ``pass``. With
  none compared and none unknown, the pair is declared inapplicable with ``drift.nothing_comparable``.
- **A runtime.** A part is compared only when both builds' ``env/lock.txt`` give one environment key of its kernel
  provider: one section of it, with one 64-hex key. This build's lock is read only as the bytes the build
  published. Without such a key on either side the part is ``unknown`` with ``drift.not_compared``. A compared
  part whose key differs gives the warning ``kernel.runtime_changed``, whatever its geometry shows (§11: each part
  is then built again and compared).

Nothing here writes outside the job directory: the base STEP files are copied below its ``drift/`` folder for the
kernel to read, and this build's files are read below the job folder with no link followed."""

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
from benchhand_core.storage.inside import read_regular_below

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
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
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
    its verified geometry, by part number, and the sha256 and size of the ``env/lock.txt`` it published, None for
    none."""

    job: Job
    states: Mapping[str, Mapping[str, Any]]
    parts: Mapping[str, Mapping[str, Any]]
    steps: Mapping[str, tuple[str, str]]
    geometry: Mapping[str, PartFiles]
    lock: tuple[str, int] | None = None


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


def _declared(expected: ExpectedSet, code: str) -> ExpectedSet:
    """``expected`` with ``drift_accepted`` declared inapplicable for the reason ``code``: matching records it
    ``not_applicable`` with that reason, and no result can stand for it."""
    return ExpectedSet(
        tuple(
            replace(pair, inapplicable=code, gap=None) if pair.check == DRIFT_CHECK else pair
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
        message = (
            f"drift isn't judged: the build of the previous version, {baseline.previous[0]}, can't be read "
            f"({baseline.why}). Build {baseline.previous[0]} again, or waive drift_accepted at release"
        )
        found = result(pair, CheckResultStatus.unknown, BASELINE_UNAVAILABLE, message, {"base": base})
        return Drifted(expected, (found,))
    survey = _survey(baseline, baseline.receipt, built)
    _measure(drift, built.job, survey)
    findings = tuple(survey.runtime)
    if survey.parts and all(each.kind in ("changed", "new") for each in survey.parts.values()):
        return Drifted(_declared(expected, NOTHING_COMPARABLE), (), findings)
    if not survey.parts:
        message = (
            "no part was built or reused in this build, so none is compared with the previous version's build"
        )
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
        message = f"whether {', '.join(unknown)} changed shape since {version} isn't known{also}"
        return result(pair, CheckResultStatus.unknown, code, message, report)
    if drifted:
        message = (
            f"{', '.join(drifted)} changed shape since the build of {version}: the solids, size or volume differ by "
            "more than the drift tolerance, though the source didn't change. Check the part, then waive "
            "drift_accepted at release if the change is expected"
        )
        return result(pair, CheckResultStatus.warn, MEASURED, message, report)
    message = (
        f"{', '.join(compared)} keep the solids, size and volume of the build of {version}, within the drift "
        "tolerance"
    )
    return passed(pair, message, report)


def _survey(baseline: Baseline, receipt: Mapping[str, Any], built: BuiltParts) -> _Survey:
    """What each part of this build is against the base: settled, or to measure. A part this build asked for that
    the base build holds is surveyed whatever its state, so one that lost its STEP is never left out. The base
    holds a part when its receipt has a row of it or its version's manifest lists it: a receipt that omits a part
    the manifest holds doesn't let the part's loss go unnamed."""
    base_rows = {row["pn"]: row for row in receipt.get("parts", [])}
    runtimes = (_runtimes(baseline.read(ENV_LOCK_ROLE)), _runtimes(_lock_bytes(built.job, built.lock)))
    survey = _Survey()
    held = {*base_rows, *baseline.sources}
    for pn in sorted({*built.steps, *(pn for pn in built.states if pn in held)}):
        done = built.states.get(pn, {}).get("state") in _DONE
        if pn not in base_rows:
            if done:
                survey.parts[pn] = _absent(pn, baseline, built)
            elif pn in baseline.sources:
                survey.parts[pn] = _lost(pn, baseline, built)
            continue
        if not done:
            survey.parts[pn] = _lost(pn, baseline, built)
            continue
        survey.parts[pn] = _part(pn, (receipt, baseline, runtimes), built, survey)
    return survey


def _source_changed(pn: str, baseline: Baseline, built: BuiltParts) -> bool | None:
    """Whether ``pn``'s source hash in this version's manifest isn't the base version's; None when either gives
    none."""
    revision = built.job.revisions.get(pn)
    source = baseline.sources.get(pn)
    return None if revision is None or source is None else revision.source_sha256 != source


def _absent(pn: str, baseline: Baseline, built: BuiltParts) -> _Part:
    """A part of this build whose row the base build's receipt lacks: ``new`` when the base version's manifest
    lacks it too, else what its manifest says, never ``new`` on the receipt's word alone."""
    if pn not in baseline.sources:
        return _Part("new", f"the base version has no {pn}")
    changed = _source_changed(pn, baseline, built)
    if changed:
        return _Part("changed", f"{pn}'s source or bound inputs changed since the base version")
    if changed is None:
        return _Part("unknown", f"the manifest of this version has no source hash of {pn}", NOT_COMPARED)
    message = f"the base build has no row of {pn}, which the base version holds with the same source"
    return _Part("unknown", message, BASELINE_UNAVAILABLE)


def _lost(pn: str, baseline: Baseline, built: BuiltParts) -> _Part:
    """A part the base build holds that this build didn't build or reuse, or failed later, such as one whose STEP
    isn't its kernel's verified bytes at the final measurement."""
    if _source_changed(pn, baseline, built):
        return _Part("changed", f"{pn}'s source or bound inputs changed since the base version")
    state = built.states.get(pn, {}).get("state")
    return _Part("unknown", f"this build holds no verified STEP of {pn}, which is {state}", NOT_COMPARED)


def _part(
    pn: str,
    base: tuple[Mapping[str, Any], Baseline, tuple[Mapping[str, str], Mapping[str, str]]],
    built: BuiltParts,
    survey: _Survey,
) -> _Part:
    receipt, baseline, runtimes = base
    kernel = _kernel_of([row["role"] for row in receipt.get("outputs", []) if row.get("subject") == pn], pn)
    files = built.geometry.get(pn)
    ours = _kernel_of([_relative(files.step, built.job.folder)], pn) if files is not None else None
    if kernel is None or ours is None:
        return _Part("unknown", f"the kernel of {pn} in this build or the base's isn't known", NOT_COMPARED)
    if kernel != ours:
        return _Part("changed", f"{pn} was built on {kernel} in the base build and on {ours} in this one")
    changed = _source_changed(pn, baseline, built)
    if changed is None:
        return _Part(
            "unknown", f"the manifest of this version or the base's has no source hash of {pn}", NOT_COMPARED
        )
    if changed:
        return _Part("changed", f"{pn}'s source or bound inputs changed since the base version")
    unlocked = _runtime(pn, kernel, runtimes, survey)
    if unlocked is not None:
        return unlocked
    role = step_role(receipt.get("outputs", []), pn)
    data = baseline.read(role) if role is not None else None
    if data is None:
        return _Part("unknown", f"the base build's STEP of {pn} can't be read", BASELINE_UNAVAILABLE)
    return _settled(pn, kernel, data, built, survey)


def _runtime(
    pn: str, kernel: str, runtimes: tuple[Mapping[str, str], Mapping[str, str]], survey: _Survey
) -> _Part | None:
    """None once both locks give one environment key of ``kernel``'s provider, with ``kernel.runtime_changed``
    kept when they differ; else the part is ``unknown``: no runtime is known, so no pass can stand on it."""
    provider = f"kernel-{kernel}"
    was, now = (each.get(provider) for each in runtimes)
    if was is None or now is None:
        message = (
            f"the env/lock.txt of this build or the base's gives no one environment key of {provider}, so the "
            f"runtime {pn} was built in isn't known"
        )
        return _Part("unknown", message, NOT_COMPARED)
    if was != now:
        survey.runtime.append(_runtime_changed(pn, kernel, (was, now)))
    return None


def _relative(path: Path, folder: Path) -> str:
    """``path`` below ``folder``, ``/``-separated, or empty when it isn't below it."""
    return path.relative_to(folder).as_posix() if path.is_relative_to(folder) else ""


def _kernel_of(roles: Sequence[str], pn: str) -> str | None:
    """The one kernel whose stage folder, ``kernel/<kernel>/parts/<PN>/``, holds a file of ``pn`` among ``roles``,
    else None."""
    found = {match["kernel"] for role in roles if (match := _STAGED.match(role)) and match["pn"] == pn}
    return found.pop() if len(found) == 1 else None


def _below(folder: Path, path: Path, cap: int) -> bytes | None:
    """The bytes of the regular file ``path`` below ``folder``, at most ``cap``, with no link followed; None when
    it isn't below it or can't be read."""
    relative = _relative(path, folder)
    if not relative:
        return None
    try:
        return read_regular_below(folder, relative.split("/"), cap)
    except (OSError, ValueError):
        return None


def _lock_bytes(job: Job, lock: tuple[str, int] | None) -> bytes | None:
    """This build's ``env/lock.txt``, only as the bytes the build published: None for a build that published
    none, or for one gone or other than them."""
    if lock is None:
        return None
    data = _below(job.folder, job.folder / ENV_LOCK_ROLE, _LOCK_CAP)
    if data is None or (hashlib.sha256(data).hexdigest(), len(data)) != lock:
        return None
    return data


def _runtimes(lock: bytes | None) -> dict[str, str]:
    """The environment key of each provider of an ``env/lock.txt`` that gives exactly one: one section of it, with
    one key line of 64 hex digits. A provider with two sections, none or two keys, or a blank one is left out, as is
    every provider of a lock that isn't UTF-8."""
    try:
        text = (lock or b"").decode("utf-8")
    except UnicodeDecodeError:
        return {}
    keys: dict[str, list[str]] = {}
    sections: dict[str, int] = {}
    provider: str | None = None
    for line in text.splitlines():
        if line.startswith(_PROVIDER):
            provider = line[len(_PROVIDER) :].strip()
            sections[provider] = sections.get(provider, 0) + 1
            keys.setdefault(provider, [])
        elif line.startswith(_KEY) and provider is not None:
            keys[provider].append(line[len(_KEY) :].strip())
    return {
        name: found[0]
        for name, found in keys.items()
        if sections[name] == 1 and len(found) == 1 and _DIGEST.fullmatch(found[0])
    }


def _settled(pn: str, kernel: str, base: bytes, built: BuiltParts, survey: _Survey) -> _Part:
    files = built.geometry.get(pn)
    new = _step_bytes(built.job.folder, files.step, built.steps[pn][1]) if files is not None else None
    if files is None or new is None:
        return _Part("unknown", f"this build's STEP of {pn} isn't its verified bytes", NOT_COMPARED)
    base_sha = hashlib.sha256(base).hexdigest()
    base_data = data_sha256(base)
    if base_sha == built.steps[pn][1] or (base_data is not None and base_data == data_sha256(new)):
        return _Part("same", f"{pn}'s STEP data is the base build's")
    survey.pending.append(_Pending(pn, kernel, base, base_sha, files))
    return _Part("unknown", f"{pn} wasn't measured", NOT_COMPARED)


def _step_bytes(folder: Path, path: Path, sha256: str) -> bytes | None:
    data = _below(folder, path, STEP_CAP)
    return data if data is not None and hashlib.sha256(data).hexdigest() == sha256 else None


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
    invalid = [
        side
        for side, found in (("the base build", base), ("this build", new))
        if found.get("valid") is not True
    ]
    if invalid:
        message = f"the current reader marks {pn}'s geometry in {' and '.join(invalid)} invalid"
        return _Part("unknown", message, NOT_COMPARED)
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
