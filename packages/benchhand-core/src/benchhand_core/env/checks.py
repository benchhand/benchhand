# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``CheckSource``: one owner's doctor checks (spec 009, data-model.md; FR-030), the helpers a source uses to build
a ``DoctorCheck``, and the Phase 3 sources of research R7: ``uv``, ``config``, the ``fea.solver`` gate and the
viewer bundle. Design-v8.7 §13 drops the Chromium check: no provider of this release renders in Chromium. The FreeCAD check is spec 28's, in ``freecad_check``. The
check and report shapes are the generated ``env/doctor`` models (ADR-0017).

Each source declares how it inspects (FR-066; security S6): ``probe`` is ``None`` for a passive check, which reads
a file or looks up a path, or the one named local probe it runs. Only ``uv`` (``uv --version``) and the FreeCAD
check (``<freecad> --version``, run by spec 28's lookup) run a probe; no
source uses the network or imports provider code. A check's reason and facts hold fixed text, finding codes and
the values a check owns, never a host path, a record or configuration value or the system's own text. The
reasons and fixes beyond the contract's examples are provisional (bhn-cegg)."""

from __future__ import annotations

import io
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from io import BufferedIOBase
from pathlib import Path
from typing import Literal, Protocol

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.env.doctor_schema import CheckStatus, DoctorCheck, DoctorFact
from benchhand_contracts.schema_ids import contract_id

from benchhand_core.config.limits import REGISTRY, LimitSource, ResolvedLimits
from benchhand_core.project import system_git
from benchhand_core.project.read import TOML_CAP_BYTES
from benchhand_core.providers.discovery import select_fix
from benchhand_core.providers.environments.builder import GET_UV
from benchhand_core.storage.inside import read_regular

from .probe import (
    DEFAULT_PROBE_LIMITS,
    Probe,
    ProbeLimits,
    ProbeOutcome,
    ProbeResult,
    probe_environment,
    resolve_program,
    run_probe,
)

DOCTOR_CHECK_SCHEMA_ID = contract_id("env/doctor.schema.json#/$defs/DoctorCheck")

_SEGMENT = re.compile(r"^[a-z0-9_]+$")
_NO_FIX = "Correct the file the message names, then run benchhand doctor again."


class CheckSource(Protocol):
    """One owner's doctor checks. ``id``, ``title``, ``owner`` and ``required`` name the source's own check,
    which the service reports as ``unknown`` when ``run`` raises or returns data that breaks the contract.
    ``probe`` declares how the source inspects: ``None`` for passive inspection, or its one named local probe."""

    @property
    def id(self) -> str: ...

    @property
    def title(self) -> str: ...

    @property
    def owner(self) -> str: ...

    @property
    def required(self) -> bool: ...

    @property
    def probe(self) -> Probe | None: ...

    def run(self) -> Sequence[DoctorCheck]:
        """Inspect and return the source's checks. It should not raise; the service isolates it if it does."""
        ...


class ProviderNameError(ValueError):
    """A provider name can't be a check id segment, or two names map to one segment."""


def provider_id_segment(name: str) -> str:
    """The check id segment of a provider name: its hyphens become underscores (009 Q2). Refuse a name whose
    result isn't a segment of the finding code's rule."""
    segment = name.replace("-", "_")
    if not _SEGMENT.fullmatch(segment):
        raise ProviderNameError("a provider name doesn't map to a check id segment")
    return segment


def provider_id_segments(names: Iterable[str]) -> dict[str, str]:
    """``provider_id_segment`` of each name, refusing a set of names where two map to one segment."""
    mapping: dict[str, str] = {}
    taken: set[str] = set()
    for name in names:
        segment = provider_id_segment(name)
        if segment in taken:
            raise ProviderNameError("two provider names map to one check id")
        taken.add(segment)
        mapping[name] = segment
    return mapping


_STATUS_OF_SEVERITY = {
    Severity.error: CheckStatus.fail,
    Severity.warning: CheckStatus.warn,
    Severity.info: CheckStatus.pass_,
}


def check_from_finding(finding: Finding, *, id: str, title: str, owner: str, required: bool) -> DoctorCheck:  # noqa: A002
    """A check that carries a finding through: the finding's severity gives the status, its message and code
    are facts and its ``action`` is the check's fix (FR-063: configuration findings are doctor checks)."""
    status = _STATUS_OF_SEVERITY[finding.severity]
    fix = finding.action
    if fix is None and status is not CheckStatus.pass_:
        fix = _NO_FIX
    return DoctorCheck(
        id=id,
        title=title,
        owner=owner,
        required=required,
        status=status,
        fix=fix,
        facts=[
            DoctorFact(name="code", value=finding.code),
            DoctorFact(name="message", value=finding.message),
        ],
    )


_SEVERITY_RANK = {Severity.error: 0, Severity.warning: 1, Severity.info: 2}


def check_from_findings(
    findings: Sequence[Finding],
    *,
    id: str,  # noqa: A002
    title: str,
    owner: str,
    required: bool,
) -> DoctorCheck:
    """``check_from_finding``'s status and fix from the most severe of ``findings`` (the first among equals), and
    as facts each finding's code and message, then its project-relative path and pointer where it has them, in
    that order: a record finding's message doesn't name its file."""
    if not findings:
        raise ValueError("a check from findings needs at least one finding")
    ordered = sorted(findings, key=lambda finding: _SEVERITY_RANK[finding.severity])
    check = check_from_finding(ordered[0], id=id, title=title, owner=owner, required=required)
    facts = [fact for finding in ordered for fact in _finding_facts(finding)]
    return check.model_copy(update={"facts": facts})


def _finding_facts(finding: Finding) -> list[DoctorFact]:
    named = [("code", finding.code), ("message", finding.message), ("path", finding.path)]
    named.append(("pointer", finding.pointer or None))
    return [DoctorFact(name=name, value=value) for name, value in named if value is not None]


# --- uv ------------------------------------------------------------------------------------------------------

UV_PROBE = Probe(program="uv", args=("--version",))
"""The only probe of Phase 3 (research R7): it writes nothing and uses no network."""

_UV_VERSION = re.compile(rb"\Auv ([0-9]+\.[0-9]+\.[0-9]+(?:[-+.][0-9A-Za-z.]+)?)(?:\s|\Z)")
_UV_MISSING_FIX = f"{GET_UV[0].upper()}{GET_UV[1:]}, then run benchhand setup."
_UV_BROKEN_FIX = "Reinstall uv, then run benchhand doctor again."
_UV_LIMIT_FIX = "Check that uv --version ends on its own, then run benchhand doctor again."
_UV_TIMEOUT_CODE = "doctor.uv.probe_timeout"
_UV_OUTPUT_CODE = "doctor.uv.probe_output"
_UV_REASONS = {
    ProbeOutcome.timeout: "uv --version didn't end within the probe's time limit.",
    ProbeOutcome.output: "uv --version wrote more than the probe's output cap.",
}

type ProbeRunner = Callable[[Sequence[str], ProbeLimits, Mapping[str, str]], ProbeResult]
"""How a check runs its probe: ``run_probe``, or a test's stand-in."""


class UvCheck:
    """``uv`` (required; owner ``cli``): a passive lookup on the absolute ``PATH`` entries, then ``uv --version``
    under the probe budget. ``environ`` is the caller's environment; the probe gets only ``PATH`` and ``HOME``.
    The probe it runs, with any smaller limits, is the one ``probe`` declares."""

    id = "uv"
    title = "uv"
    owner = "cli"
    required = True
    probe: Probe = UV_PROBE

    def __init__(
        self,
        environ: Mapping[str, str],
        *,
        budget: ProbeLimits = DEFAULT_PROBE_LIMITS,
        runner: ProbeRunner = run_probe,
    ) -> None:
        self._environ = dict(environ)
        self._budget = budget
        self._runner = runner

    def run(self) -> Sequence[DoctorCheck]:
        probe = self.probe
        found = resolve_program(probe.program, self._environ)
        if found is None:
            return [self._check(CheckStatus.fail, fix=_UV_MISSING_FIX)]
        result = self._runner(
            [found, *probe.args], probe.limits_within(self._budget), probe_environment(self._environ)
        )
        return [self._judged(result)]

    def _judged(self, result: ProbeResult) -> DoctorCheck:
        if result.outcome is not ProbeOutcome.done:
            code = _UV_TIMEOUT_CODE if result.outcome is ProbeOutcome.timeout else _UV_OUTPUT_CODE
            return self._check(
                CheckStatus.unknown,
                reason=_UV_REASONS[result.outcome],
                fix=_UV_LIMIT_FIX,
                facts=[DoctorFact(name="code", value=code)],
            )
        version = _UV_VERSION.match(result.output) if result.returncode == 0 else None
        if version is None:
            return self._check(CheckStatus.fail, fix=_UV_BROKEN_FIX)
        return self._check(CheckStatus.pass_, facts=[DoctorFact(name="version", value=version[1].decode())])

    def _check(
        self,
        status: CheckStatus,
        *,
        reason: str | None = None,
        fix: str | None = None,
        facts: list[DoctorFact] | None = None,
    ) -> DoctorCheck:
        return DoctorCheck(
            id=self.id,
            title=self.title,
            owner=self.owner,
            required=self.required,
            status=status,
            reason=reason,
            fix=fix,
            facts=facts,
        )


# --- git -----------------------------------------------------------------------------------------------------

GIT_PROBE = Probe(program="git", args=("--version",), limits=ProbeLimits(timeout_s=5, max_output_bytes=4096))
"""`git --version`, run through the bounded system git runner (design-v8.7 §12): 5 s and 4 KiB."""

_GIT_VERSION = re.compile(rb"\Agit version ([0-9][0-9A-Za-z._+~-]*)(?:\s|\Z)")
"""The first line of `git --version`: a version that starts with a digit, then the end of the line or a note such
as Apple's `(Apple Git-145)`. An empty version or none is not an answer."""
_GIT_FIX = "Install git, which signing a release and `benchhand gc` use, then run benchhand doctor again."
_GIT_BROKEN_FIX = "Reinstall git, then run benchhand doctor again."
_GIT_LIMIT_FIX = "Check that git --version ends on its own, then run benchhand doctor again."
type GitRunner = Callable[..., bytes]
"""How the git check runs git: `run_system_git`, or a test's stand-in. The module is imported whole, because
`project.system_git` imports `env.probe`, which loads this package."""


class GitCheck:
    """``git`` (optional; owner ``storage``): system git is used only for signing a release tag, ``benchhand gc``
    and push, so a git that is missing, can't be started or fails is a ``warn`` that names the runner's code and
    its fixed reason, never git's own text (design-v8.7 §12). A git that exits 0 without a ``git version`` line
    that holds a version is a ``warn`` too. One that doesn't end in time or writes past its output cap is
    ``unknown`` with ``doctor.git.probe_timeout`` or ``doctor.git.probe_output`` (FR-066). The check is optional,
    so no outcome changes the report's status. ``environ`` is the caller's environment."""

    id = "git"
    title = "git"
    owner = "storage"
    required = False
    probe: Probe = GIT_PROBE

    def __init__(
        self,
        environ: Mapping[str, str],
        *,
        budget: ProbeLimits = DEFAULT_PROBE_LIMITS,
        runner: GitRunner | None = None,
    ) -> None:
        self._environ = dict(environ)
        self._budget = budget
        self._runner = runner or system_git.run_system_git

    def run(self) -> Sequence[DoctorCheck]:
        try:
            output = self._runner(
                None, self.probe.args, self.probe.limits_within(self._budget), environ=self._environ
            )
        except system_git.SystemGitError as error:
            return [self._refused(error)]
        version = _GIT_VERSION.match(output)
        if version is None:
            return [self._warn("git.failed", "unrecognised_output", _GIT_BROKEN_FIX)]
        return [self._check(CheckStatus.pass_, facts=[DoctorFact(name="version", value=version[1].decode())])]

    def _refused(self, error: system_git.SystemGitError) -> DoctorCheck:
        if isinstance(error, system_git.SystemGitUnavailable):
            if error.reason is system_git.UnavailableReason.timeout:
                return self._limit(
                    "doctor.git.probe_timeout", "git --version didn't end within the probe's time limit."
                )
            if error.reason is system_git.UnavailableReason.output_too_long:
                return self._limit(
                    "doctor.git.probe_output", "git --version wrote more than the probe's output cap."
                )
        return self._warn(
            error.code, _reason_of_git(error), _GIT_FIX if _is_missing(error) else _GIT_BROKEN_FIX
        )

    def _limit(self, code: str, reason: str) -> DoctorCheck:
        return self._check(
            CheckStatus.unknown,
            reason=reason,
            fix=_GIT_LIMIT_FIX,
            facts=[DoctorFact(name="code", value=code)],
        )

    def _warn(self, code: str, reason: str, fix: str) -> DoctorCheck:
        facts = [DoctorFact(name="code", value=code), DoctorFact(name="reason", value=reason)]
        return self._check(CheckStatus.warn, fix=fix, facts=facts)

    def _check(
        self,
        status: CheckStatus,
        *,
        reason: str | None = None,
        fix: str | None = None,
        facts: list[DoctorFact] | None = None,
    ) -> DoctorCheck:
        return DoctorCheck(
            id=self.id,
            title=self.title,
            owner=self.owner,
            required=self.required,
            status=status,
            reason=reason,
            fix=fix,
            facts=facts,
        )


def _reason_of_git(error: system_git.SystemGitError) -> str:
    if isinstance(error, system_git.SystemGitFailed):
        return f"status {error.status}"
    return str(error)


def _is_missing(error: system_git.SystemGitError) -> bool:
    return str(error) == "not_installed"


# --- config --------------------------------------------------------------------------------------------------


_NO_CONFIG_FILE = "No benchhand.toml file was read, which is valid."


class ConfigCheck:
    """``config`` (required; owner ``cli``): passive. ``findings`` are the loader's (``LoadedConfig.findings``)
    and, with ``limits``, the resolver's (``ResolvedLimits.findings``): none is a pass, and otherwise the check
    carries them, failed when one is an error (FR-063, FR-073). ``limits`` also gives one fact per limit whose
    value isn't its default, named by the limit, with the value and its source: ``user``, ``project`` or ``cli``,
    and the file for the first two, shown as a finding shows it (FR-065, FR-076). A project value above the user's
    is a plain override, never a warning (FR-074; ADR-0026).

    ``files_read`` is how many configuration files the loader read, a project bound after the start included. A run
    that read none has no ``benchhand.toml`` to check: having none is valid, so the check passes and says only that
    no file was read, rather than pass as if it had read one (bead bhn-prt1e). It doesn't say the settings are
    defaults, since a ``--limit`` or a bound project's file may set one. ``None`` leaves that unsaid."""

    id = "config"
    title = "benchhand.toml"
    owner = "cli"
    required = True
    probe: Probe | None = None

    def __init__(
        self,
        findings: Iterable[Finding],
        limits: ResolvedLimits | None = None,
        *,
        files_read: int | None = None,
    ) -> None:
        self._files_read = files_read
        resolved = limits.findings if limits is not None else ()
        self._findings = tuple(finding.model_copy(deep=True) for finding in (*findings, *resolved))
        self._limit_facts = _limit_facts(limits) if limits is not None else []

    @property
    def lead(self) -> Finding | None:
        """The finding that gives the check its status, message and fix (the most severe, the first among equals),
        which says where the file is; ``None`` when the check passes."""
        ordered = sorted(self._findings, key=lambda finding: _SEVERITY_RANK[finding.severity])
        return ordered[0].model_copy(deep=True) if ordered else None

    def run(self) -> Sequence[DoctorCheck]:
        identity = {"id": self.id, "title": self.title, "owner": self.owner, "required": self.required}
        if not self._findings:
            reason = _NO_CONFIG_FILE if self._files_read == 0 else None
            facts = list(self._limit_facts) or None
            return [DoctorCheck(**identity, status=CheckStatus.pass_, reason=reason, facts=facts)]
        check = check_from_findings(self._findings, **identity)
        facts = [*(check.facts or []), *self._limit_facts]
        return [check.model_copy(update={"facts": facts})]


def _limit_facts(limits: ResolvedLimits) -> list[DoctorFact]:
    """A fact for each limit not at its default, by name: ``<value> (<source>)``, with ``, <file>`` after a file's
    source (FR-076)."""
    defaults = {entry.name: entry.default for entry in REGISTRY.entries()}
    facts = []
    for name in sorted(limits.values):
        limit = limits.values[name]
        if limit.source is LimitSource.default or limit.value == defaults.get(name):
            continue
        where = limit.source.value if limit.file is None else f"{limit.source.value}, {limit.file}"
        facts.append(DoctorFact(name=name, value=f"{limit.value} ({where})"))
    return facts


# --- fea.solver ----------------------------------------------------------------------------------------------

_FEA_NO_PROJECT = (
    "The doctor doesn't assess the FEA solver, and no project is open, so no profile enables FEA: a pass doesn't "
    "say a strength simulation can run."
)
_FEA_V8 = (
    "The doctor doesn't assess the FEA solver: the project's files have no FEA setting yet, so a pass doesn't say "
    "a strength simulation can run."
)
_FEA_AVAILABLE = "The FEA solver provider {solver} is selected"
_FEA_NOTHING_OPEN = "{available}. No project is open, so there is no load case to analyse."
_FEA_NO_LOAD_CASE = "{available}. No part of the project has a load case yet, so nothing runs."
_FEA_LOAD_CASES = (
    "{available}, and a build analyses the project's load cases. The doctor runs no solve, so a pass doesn't say a "
    "strength simulation succeeds."
)
_FEA_PART_UNREADABLE = (
    "{available}. A part file can't be read, so whether the project has a load case is unknown."
)
_FEA_UNSELECTED = "The FEA solver provider {solver} isn't selected, so a build analyses no load case."
_FEA_REFUSED = "A name collision refused the FEA solver provider {solver}, so a build analyses no load case."
_FEA_MISSING = "No FEA solver provider {solver} is found, so a build analyses no load case."


@dataclass(frozen=True)
class FeaSolver:
    """The provider FEA solves on (``kernel.fea_stage.SOLVER``) and what the host's inspection says of it:
    ``selected`` when it is runnable, ``unselected`` when ``providers.select`` leaves it out, ``refused`` when a name
    collision refused it, ``missing`` when discovery found none of that name."""

    name: str
    state: Literal["selected", "unselected", "refused", "missing"]


class FeaSolverCheck:
    """``fea.solver`` (owner ``solver-provider``): passive, and it always skips: it runs no solve. It assesses
    nothing, so it isn't required: a required check that skips counts toward ``pass``, and a report that passed on
    a check that looked at nothing read as "FEA is ready" (bead bhn-izxe2). Its reason says what a build would do
    (bead bhn-kv5q6): with ``solver``, the FEA solver provider the host reports, whether it is selected, and only for
    one ``providers.select`` leaves out the fix that selects it; for a selected one, on a
    project whether any part has a ``[[load_case]]`` (``solvers.has_load_cases``), so a skip on a project with no load
    case doesn't read as FEA missing. With no ``solver``, a run with no provider host, the reason says only that the
    doctor doesn't assess it. The old layout's ``product.yaml``, which held ``flow.profile.fea.enabled``, went with
    that layout (M5.7 slice (f2)): a folder that holds it is refused before any check runs."""

    id = "fea.solver"
    title = "FEA solver"
    owner = "solver-provider"
    required = False
    probe: Probe | None = None

    def __init__(
        self,
        project_root: Path | None,
        solver: FeaSolver | None = None,
        on_read: Callable[[str, bytes], None] | None = None,
    ) -> None:
        self._root = project_root
        self._solver = solver
        self._on_read = on_read

    def run(self) -> Sequence[DoctorCheck]:
        identity = {"id": self.id, "title": self.title, "owner": self.owner, "required": self.required}
        solver = self._solver
        if solver is None:
            reason = _FEA_NO_PROJECT if self._root is None else _FEA_V8
            return [DoctorCheck(**identity, status=CheckStatus.skip, reason=reason)]
        if solver.state == "unselected":
            reason = _FEA_UNSELECTED.format(solver=solver.name)
            return [
                DoctorCheck(**identity, status=CheckStatus.skip, reason=reason, fix=select_fix(solver.name))
            ]
        if solver.state != "selected":
            template = _FEA_REFUSED if solver.state == "refused" else _FEA_MISSING
            return [
                DoctorCheck(**identity, status=CheckStatus.skip, reason=template.format(solver=solver.name))
            ]
        return [DoctorCheck(**identity, status=CheckStatus.skip, reason=self._available(solver.name))]

    def _available(self, solver: str) -> str:
        available = _FEA_AVAILABLE.format(solver=solver)
        if self._root is None:
            return _FEA_NOTHING_OPEN.format(available=available)
        # Imported here: env.solvers reaches freecad.install through env.freecad_download, and freecad.install imports
        # the env package, whose init imports this module (bhn-gduyp).
        from benchhand_core.env.solvers import PartUnreadable, has_load_cases  # noqa: PLC0415

        try:
            cases = has_load_cases(self._root, self._opener(self._root))
        except (PartUnreadable, OSError):
            return _FEA_PART_UNREADABLE.format(available=available)
        return (_FEA_LOAD_CASES if cases else _FEA_NO_LOAD_CASE).format(available=available)

    def _opener(self, root: Path) -> Callable[[Path], BufferedIOBase]:
        """Each part file read once, as a regular file within the loader's cap, its bytes given to ``on_read`` by
        their project-relative path, so the doctor's stamp names the bytes that decided the reason (FR-058)."""

        def opened(path: Path) -> BufferedIOBase:
            data = read_regular(path, TOML_CAP_BYTES)
            if self._on_read is not None:
                self._on_read(path.relative_to(root).as_posix(), data)
            return io.BytesIO(data)

        return opened


# --- the viewer ------------------------------------------------------------------------------------------------


VIEWER_FIX = (
    "Reinstall benchhand, whose package ships the viewer: uv tool install --reinstall benchhand, or the install "
    "command you used."
)
"""The fix of a viewer whose bundle the package lacks: a damaged or partial install."""


class ViewerCheck:
    """``viewer.threejs`` (optional; owner ``viewer``): the viewer page of a build holds three.js inline, from the
    ``viewer.js`` bundle that ships in ``benchhand_core.viewer`` (design-v8.7 §10), so the check passes when the
    package holds that file as a regular, non-empty UTF-8 file, and warns, with a reinstall as its fix, when it
    doesn't: an absent, special, oversized, empty or undecodable file all fail the page the viewer writes. It reads the
    file once, capped, and runs nothing. ``bundle`` is the file to look for, the package's own by default. It replaces the
    placeholder whose fix named an upgrade, which no release could give (bhn-ph5oq, F9)."""

    id = "viewer.threejs"
    title = "Viewer three.js bundle"
    owner = "viewer"
    required = False
    probe: Probe | None = None

    def __init__(self, bundle: Path | None = None) -> None:
        self._bundle = bundle

    def run(self) -> Sequence[DoctorCheck]:
        identity = {"id": self.id, "title": self.title, "owner": self.owner, "required": self.required}
        if _usable_bundle(self._bundle if self._bundle is not None else _viewer_bundle()):
            return [DoctorCheck(**identity, status=CheckStatus.pass_)]
        reason = "The package has no usable viewer bundle, so a build's viewer page can't be written."
        return [DoctorCheck(**identity, status=CheckStatus.warn, reason=reason, fix=VIEWER_FIX)]


def _viewer_bundle() -> Path:
    from benchhand_core import viewer  # noqa: PLC0415 - the viewer package is read only when the check runs

    return Path(viewer.__file__).parent / "viewer.js"


_VIEWER_BUNDLE_CAP = 16 * 1024 * 1024
"""The most bytes the check reads of ``viewer.js``: the shipped bundle is well under 1 MiB."""


def _usable_bundle(path: Path) -> bool:
    """Whether ``path`` is a regular file of non-empty UTF-8 text, as the viewer page reads it."""
    try:
        data = read_regular(path, _VIEWER_BUNDLE_CAP)
        return bool(data.decode("utf-8").strip())
    except (OSError, ValueError):
        return False


def phase3_sources(  # noqa: PLR0913 - the doctor's inputs, each keyword-only and named
    *,
    environ: Mapping[str, str],
    config: ConfigCheck,
    project_root: Path | None,
    freecad: CheckSource,
    providers: Sequence[CheckSource] = (),
    hosts: CheckSource | None = None,
    budget: ProbeLimits = DEFAULT_PROBE_LIMITS,
    fea_solver: FeaSolver | None = None,
    on_read: Callable[[str, bytes], None] | None = None,
) -> tuple[CheckSource, ...]:
    """The doctor's sources in research R7's order. ``providers`` are the provider checks of the host
    (``provider_checks``). ``freecad`` is the FreeCAD check (``FreeCADCheck``), which the edge builds with the
    ``--allow-unsupported`` flag and the call's report. ``hosts`` is the check of the agent hosts ``benchhand install`` registered (``harness.check.HostsCheck``), or
    None for none."""
    return (
        UvCheck(environ, budget=budget),
        GitCheck(environ, budget=budget),
        config,
        *providers,
        ViewerCheck(),
        freecad,
        FeaSolverCheck(project_root, fea_solver, on_read),
        *(() if hosts is None else (hosts,)),
    )
