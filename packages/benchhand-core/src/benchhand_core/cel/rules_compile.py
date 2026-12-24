# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The body of ``rules.compile`` (spec 009, FR-043 to FR-045, FR-058, FR-069; research R9), beside spec 002's one
compile operation, ``compile.compile_rule_list``. It adds no compile path of its own.

The body finds each ``*.cel.toml`` under ``root`` and runs ``compile_rule_list`` on it with reason ``requested``.
The root, resolved with its links followed, must lie in one of the folders a compile may write to, or the run is
``rules.compile.root_invalid`` and nothing is listed. The folder it lies in is the lists' origin, which decides where
their bundles go: a root under the project's ``rules/`` is a project's own lists (design-v8.7 section 1), exactly as
a host load reads them; any other folder of the project is refused. A root under ``PACKAGED_RULES``, the folder of
benchhand's own shipped lists, holds benchhand's lists, and one in the folder of a policy provider the host
discovered a provider's. Every bundle goes beside its list. A bundle carries no MAC and no per-user key (ADR-0026).

Write authority and provenance are separate (FR-043, FR-058). The call's ``package`` and ``provider`` roots are
where the stamp names the files read from the installed packages: ``package`` is ``benchhand_core``, the built-in
providers and the packaged CEL profiles, and ``provider`` the provider package folders discovery verified, never a
site-packages folder itself nor a package beside a provider's (spec 002, FR-046), so neither authorizes a write.
Only ``PACKAGED_RULES`` and the folder of a policy provider the host discovered do: one whose manifest declares the
``policy`` kind, listed in the user's settings or registered by an entry point, found by ``policy_folders``, the
edge's discovery. The body asks for them first, once it has resolved the root and before it judges anything, and
gets the folders that can authorize that root, each resolved once by the edge; the edge answers by its one
classification of the call (``needs_provider_authority``), the one that gave the call its ``provider`` root: a call
that needs a provider's authority gets the folders once what the discovery read is reported, whatever the root
resolves to by then, and any other gets none and runs no discovery, so a root that resolves into a provider's folder
only later is authorized by none. A provider folder that holds a root of the call authorizes nothing, so a manifest
placed at the top of ``site-packages``, or above it, can't open every distribution; a registered provider's own
package folder, a folder of the ``provider`` root, is no other root's and still authorizes its own lists. Any other
folder under a ``package`` or ``provider`` folder is ``rules.compile.not_policy_provider``, and nothing is listed or
written; a root under no folder of any root, a site-packages folder among them, is ``rules.compile.root_invalid``.
The discovery reports what it read to the call first, the manifest that authorizes the folder and the settings file
that lists it among them; when it can't, the run is refused with that finding, ``rules.compile.provider_unreported``
for a file under no root of the call and ``rules.compile.provider_unstampable`` for one at a path the stamp can't
carry, and nothing is listed or written.

The ``package`` and ``provider`` folders are taken as the call was given them, the paths the edge and discovery
verified: one that is a link now, or resolves elsewhere, such as a package moved away and left behind as a link,
refuses the run with ``rules.compile.root_invalid`` before anything is read or walked, and its new place is never
judged.

The tool is found first, by spec 002's lookup (``compile.find_celcheck``): the installed wheel's binary, else a build
that ``BENCHHAND_CELCHECK`` selects and that lies outside the loaded project and the root, else
``infra.celcheck.missing``. Its ``version`` is then checked against the checkers of record of every rule-list
scope, before the walk, so a tool that isn't pinned is ``infra.celcheck.version`` even for a root with no list.
Either way the run has one finding and no bundle (FR-045).

Every read goes through ``ToolReport.open_input`` and ``bundle``'s confined read, so a list or a link that resolves
outside its root is refused, and the stamp names each list read and each scope's profile manifest under its root
(FR-058). A list whose read the stamp can't carry, one named by a valid alias that resolves to a name with a
backslash, is ``rules.compile.list_unstampable`` and isn't compiled. Each list must also resolve under the root that
was asked for, and is read through that one resolution, so a list of a folder under ``rules/`` that links to
a sibling folder is ``cel.path.outside_root`` and gets no bundle (FR-069); its entry keeps the path from
``rules/``. A profile file the report refuses, one under no root of the call, can't be stamped: the run stops
there with ``rules.compile.manifest_unreported``, before the version check and the walk, and the profile is never
read another way. The walk follows no link to a directory: one that leaves the root is a finding, and one that stays
inside is reached by its target. The walk has no entry, depth or list-count bound (FR-069, ADR-0026). Each list is
bounded by spec 002's FR-048: past a bound the list has spec 002's finding and no entry, and the other lists still
compile.

A list's kind is its file name without the suffix, one of the four kinds of ``RuleListKind``: nothing else says
which kind a list is (spec 010's provider manifest has no field for it yet, ledger 001-M13), so any
other name is a finding and no entry."""

from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import IO, Final, cast

from benchhand_contracts import Finding
from benchhand_contracts.models.cel.bundle_schema import CompileReason, RuleListCompile, RuleListKind
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.rules.compile_schema import RulesCompileInput, RulesCompilePayload

from benchhand_core.cel.bundle import (
    LIST_SUFFIX,
    PATH_OUTSIDE_ROOT,
    PROJECT_LISTS,
    BundleRefused,
    CompileRefused,
    Origin,
    RuleListSource,
    _Files,
    _finding,
)
from benchhand_core.cel.compile import (
    CELCHECK_VERSION,
    COMPILE_FAILED,
    VERSION_ACTION,
    compile_rule_list,
    find_celcheck,
    packaged_profile,
    tool_is_of_record,
)
from benchhand_core.cel.profile import ScopeProfile, ScopeRefused
from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.middleware import (
    CallContext,
    CallState,
    Envelope,
    InputOutsideRoots,
    ToolBody,
    ToolReport,
)
from benchhand_core.middleware.containment import moved
from benchhand_core.middleware.provenance import input_wire
from benchhand_core.record.finding import Severity

__all__ = [
    "TOOL",
    "needs_provider_authority",
    "provider_unreported",
    "provider_unstampable",
    "rules_compile_body",
    "run_rules_compile",
]

TOOL: Final = "rules.compile"
ROOT_INVALID = "rules.compile.root_invalid"
KIND_UNKNOWN = "rules.compile.kind_unknown"
NO_LISTS = "rules.compile.no_lists"
MANIFEST_UNREPORTED = "rules.compile.manifest_unreported"
NOT_POLICY_PROVIDER = "rules.compile.not_policy_provider"
PROVIDER_UNREPORTED = "rules.compile.provider_unreported"
PROVIDER_UNSTAMPABLE = "rules.compile.provider_unstampable"
LIST_UNSTAMPABLE = "rules.compile.list_unstampable"
CELCHECK_PREFIX: Final = "infra.celcheck."
"""The codes of a compile that never ran: the tool is missing or isn't of record. They end the whole run."""

_ROOT_ACTION = (
    "Give the directory that holds the rule lists, the project's rules/ or a folder in it, benchhand's"
    " own shipped rule lists, or a folder of a policy provider benchhand discovered: an absolute path, or one"
    " relative to the project."
)
_PROVIDER_ACTION = (
    "Give the folder of a policy provider: one an installed package registers under the benchhand.providers entry"
    " point, or one providers.manifests lists in the user's benchhand.toml, whose manifest declares the policy kind."
)
PolicyFolders = Callable[[CallState, Path | None], Sequence[Path] | Finding]
"""The folders of the policy providers the host discovered for a call (the edge's discovery), once each file
the discovery read is reported to the call, or the finding that refuses the call when one can't be. The body asks it
once, first, with the root it was given resolved (``None`` when it can't be resolved); the edge answers by its
classification of the call, and gives none, discovering nothing, for a call that needs no provider's authority. It
reports every file the discovery read, but judges the authority of only the folders that can authorize the resolved
target, so an unrelated provider whose manifest the stamp can't name refuses no other provider's compile, and gives
exactly those folders, each resolved once: the body uses them as given and never resolves one again, so the folders
that authorize the write are the ones whose authority was judged."""
_Folders = Callable[[Path | None], Sequence[Path] | Finding]
"""``PolicyFolders`` asked for the one call that runs, given the call's resolved target."""
_Profiles = dict[str, ScopeProfile]
"""Each rule-list scope's profile as the run read it through the call's report, which its lists compile against."""
_UNREPORTED_ACTION = (
    "Keep each provider manifest and benchhand.toml under the project, the user's configuration folder or the"
    " installed packages, then run the compile again."
)
_UNSTAMPABLE_ACTION = (
    "Give each provider manifest and benchhand.toml, and the file a link to one leads to, a path with no"
    " backslash and no leading drive-like prefix such as C:, then run the compile again."
)
_MANIFEST_ACTION = "Run the compile with the package root that holds benchhand's profile manifests."
_LIST_UNSTAMPABLE_ACTION = (
    "Give the rule list, and the file a link to one leads to, a path without a backslash, then run the compile"
    " again."
)
_KINDS = ", ".join(kind.value for kind in RuleListKind)
PACKAGED_RULES: Final = Path(__file__).resolve().parents[1] / "flow" / "data"
"""The folder of benchhand's own shipped rule lists, ``benchhand_core/flow/data/``: the one folder of the installed
packages whose lists get their bundles beside them (FR-043)."""


def rules_compile_body(policy_folders: PolicyFolders | None = None, *, old_layout: bool = False) -> ToolBody:
    """The body of ``rules.compile``, which may write beside a provider's lists only in a folder ``policy_folders``
    gives for the call: with none, no provider's folder is authorized. ``old_layout`` says the run bound its
    project on the old layout, by ``design/`` (``compile.publish_project_bundle``)."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, RulesCompileInput):
            raise TypeError("rules.compile runs only on its validated arguments")

        def folders(target: Path | None) -> Sequence[Path] | Finding:
            return () if policy_folders is None else policy_folders(call, target)

        return run_rules_compile(arguments.root, call.context, call.report, folders, old_layout=old_layout)

    return body


def provider_unreported() -> Finding:
    """The refusal of a run whose provider discovery read a file under no root of the call, so the stamp can't
    name what authorized the write."""
    message = "a file the provider discovery read lies under no root of the call, so the stamp can't name it"
    return _note(Severity.error, PROVIDER_UNREPORTED, message, _UNREPORTED_ACTION)


def provider_unstampable(subject: str, root: str | None) -> Finding:
    """The refusal of a run whose stamp would leave out ``subject``, an input that authorizes the write: one read under
    ``root`` at a path the stamp can't carry, such as a project path with a backslash, or, with no ``root``, one the
    call's report doesn't name at all."""
    where = "" if root is None else f" under the {root} root"
    message = f"{subject}{where} lies at a path the stamp can't name, so nothing is written"
    return _note(Severity.error, PROVIDER_UNSTAMPABLE, message, _UNSTAMPABLE_ACTION)


def run_rules_compile(
    root: str,
    context: CallContext,
    report: ToolReport,
    policy_folders: _Folders = lambda _target: (),
    *,
    old_layout: bool = False,
) -> Envelope:
    """Compile each rule list under ``root`` and give the envelope of the run. ``policy_folders`` gives the folders
    of the policy providers the host discovered for the call, asked once, first, before the root is resolved, so the
    edge's classification of the call alone decides whether a discovery runs, and one that ran is reported. A
    project's bundle is written only where the v8 opener admits it (``compile.publish_project_bundle``); with
    ``old_layout``, for a project the run bound by ``design/``, the prototype's layout is admitted as well."""
    target = _target(root, context, policy_folders)
    if isinstance(target, Finding):
        return _envelope([], [target])
    profiles: _Profiles = {}
    refused = _tool_refused(target, context, report, profiles)
    if refused is not None:
        return _stopped((refused,))
    run = _Run(target, report, profiles, old_layout=old_layout)
    files, findings = _walk(target)
    run.findings.extend(findings)
    for file in sorted(files):
        run.compile(file)
        if run.stopped is not None:
            return _stopped(run.stopped)
    if not files and not run.findings:
        run.findings.append(_note(Severity.info, NO_LISTS, f"no {LIST_SUFFIX} list under the root"))
    return _envelope(run.entries, run.findings)


# --- the root ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Target:
    """The folder to compile and how its lists are placed. ``base`` is the ``RuleListSource`` root: the project
    folder for a project's lists, else the folder itself. ``anchor`` is the folder the lists' ``file`` is relative
    to."""

    origin: Origin
    base: Path
    directory: Path
    anchor: Path


def _note(severity: Severity, code: str, message: str, action: str | None = None) -> Finding:
    fields = {"code": code, "severity": severity, "subject": TOOL, "message": message}
    return Finding.model_validate(fields | ({} if action is None else {"action": action}))


def _target(root: str, context: CallContext, policy_folders: _Folders) -> _Target | Finding:
    """Where ``root`` is, and which origin its lists have, or the finding that refuses it. The root is resolved
    with its links followed and must then lie in an origin's folder; nothing under it is listed before that."""
    if any(moved(folder) for folder in (*context.package_roots, *context.provider_roots)):
        return _invalid(
            "a package or provider folder of the call no longer resolves to the folder it was given"
        )
    project = _resolved(context.project_root)
    directory = _directory(root, project)
    # asked before anything else is judged: the edge's one classification decides the discovery, and reports one that
    # ran. The resolved root says which providers' authority matters; a root that doesn't resolve names none.
    found = policy_folders(None if isinstance(directory, Finding) else directory)
    if isinstance(found, Finding):
        return found
    if isinstance(directory, Finding):
        return directory
    target = _origin(directory, project, context, found)
    if target is None:
        return _invalid(
            "the root lies outside the project's rules/, benchhand's shipped rule lists and the installed packages"
        )
    if isinstance(target, Finding):
        return target
    if not directory.is_dir():
        return _invalid("the root isn't a directory")
    return target


def _directory(root: str, project: Path | None) -> Path | Finding:
    """``root`` resolved with its links followed, from the resolved ``project`` when it is relative, or the finding
    that refuses it."""
    given = Path(root)
    if not given.is_absolute() and project is None:
        return _invalid("a relative root needs a project")
    try:
        return (given if project is None else project / given).resolve()
    except (OSError, RuntimeError):
        return _invalid("the root can't be resolved")


def needs_provider_authority(root: str, project_root: Path | None) -> bool:
    """Whether a run on ``root`` may ask for the policy providers' folders, which runs the edge's discovery of
    them: False for a root that resolves into the project or benchhand's shipped lists, whose origin no provider
    decides, and for one ``_target`` refuses before it asks. The edge asks this before it builds the call, so a
    compile of shipped lists reads no provider manifest it would never report (FR-058). A root that resolves
    elsewhere by the time the body runs is still judged by this answer: the edge gives it no policy folder, so no
    provider's folder authorizes it. One that needed it gets the folders, with the discovery reported, whatever it
    resolves to by then."""
    project = _resolved(project_root)
    directory = _directory(root, project)
    if isinstance(directory, Finding):
        return False
    if project is not None and directory.is_relative_to(project):
        return False
    return not _shipped(directory)


def _shipped(directory: Path) -> bool:
    """Whether ``directory``, resolved, lies in ``PACKAGED_RULES``, benchhand's own shipped lists."""
    packaged = _resolved(PACKAGED_RULES)
    return packaged is not None and directory.is_relative_to(packaged)


def _origin(
    directory: Path, project: Path | None, context: CallContext, found: Sequence[Path]
) -> _Target | Finding | None:
    """The target of ``directory`` by the origin folder that holds it, the refusal of a folder of the installed
    packages that no origin holds, or None when the directory lies under no root. A folder of the project outside
    ``rules/`` is no origin's, whatever else holds it. A folder of the
    installed packages is benchhand's only under ``PACKAGED_RULES``, and a provider's only in a policy provider's
    folder: one of ``found``, the policy providers' folders the call's discovery gave, none when it ran none."""
    if project is not None:
        lists = (project / PROJECT_LISTS).resolve()
        if directory.is_relative_to(lists):
            return _Target(Origin.project, project, directory, lists)
        if directory.is_relative_to(project):
            return None
    if _shipped(directory):
        return _Target(Origin.benchhand, directory, directory, directory)
    if any(directory.is_relative_to(folder) for folder in _provider_folders(found, context, project)):
        return _Target(Origin.provider, directory, directory, directory)
    # the package and provider folders are provenance only, as verified, never resolved again (``_target``): the
    # package root holds benchhand's own files, and a provider package that isn't a policy one authorizes nothing
    installed = (*context.package_roots, *context.provider_roots)
    if any(directory.is_relative_to(folder) for folder in installed):
        message = "the root lies under the installed packages, in no folder of a policy provider benchhand discovered"
        return _note(Severity.error, NOT_POLICY_PROVIDER, message, _PROVIDER_ACTION)
    return None


def _call_roots(context: CallContext, project: Path | None) -> tuple[Path, ...]:
    """Each folder of the call's project, ``user-config`` and ``package`` roots: the project resolved, the user's
    folder resolved now, and the ``package`` folders as verified (``_target``)."""
    folders = (project, _resolved(context.user_config_root), *context.package_roots)
    return tuple(folder for folder in folders if folder is not None)


def _provider_folders(folders: Sequence[Path], context: CallContext, project: Path | None) -> list[Path]:
    """The policy providers' folders, as ``PolicyFolders`` gave them (resolved once, by the edge, and never again
    here), less each that holds a root of the call: such a folder would authorize every folder of that root. A
    provider package folder of the ``provider`` root counts as held only from above, so a registered policy
    provider's own package, whose manifest is at its top, still authorizes it."""
    roots = _call_roots(context, project)
    return [
        folder
        for folder in folders
        if not any(root.is_relative_to(folder) for root in roots)
        and not any(
            package != folder and package.is_relative_to(folder) for package in context.provider_roots
        )
    ]


def _resolved(folder: Path | None) -> Path | None:
    try:
        return None if folder is None else folder.resolve()
    except (OSError, RuntimeError):
        return None


def _invalid(message: str) -> Finding:
    return _note(Severity.error, ROOT_INVALID, message, _ROOT_ACTION)


def _tool_refused(
    target: _Target, context: CallContext, report: ToolReport, profiles: _Profiles
) -> Finding | None:
    """The finding that stops the run before the walk: no trusted tool, a profile the call's report refused, or a
    tool whose ``version`` isn't a checker of record of every rule-list scope (FR-045). A selected build must lie
    outside the root's origin folder and the loaded project both. The check reads each scope's profile once,
    through the call's report, so the stamp names each file it read (FR-058), and ``profiles`` gets each profile as
    read: the bytes its lists then compile against. A profile file the report refuses, one under no root of the
    call, ends the run there with ``rules.compile.manifest_unreported``: nothing reads it another way. A profile
    that doesn't verify is no tool's of record."""
    try:
        tool = find_celcheck(target.base)
        if context.project_root is not None:
            find_celcheck(context.project_root)
    except CompileRefused as refused:
        return refused.findings[0]
    verified = True
    for kind in RuleListKind:
        scope = f"rule_list.{kind.value}"
        read = _report_profile(report, scope)
        if read is None:
            message = f"the profile manifest of {scope} lies under no root of the call"
            return _note(Severity.error, MANIFEST_UNREPORTED, message, _MANIFEST_ACTION)
        verified = verified and not isinstance(read, ScopeRefused)
        if isinstance(read, ScopeProfile):
            profiles[scope] = read
    if verified and tool_is_of_record(tool, profiles.values()):
        return None
    message = "the compile tool isn't a checker of record for the rule-list scopes"
    return _note(Severity.error, CELCHECK_VERSION, message, VERSION_ACTION)


def _report_profile(report: ToolReport, scope: str) -> ScopeProfile | ScopeRefused | None:
    """The scope's packaged profile, each of its files read once through the call's report, so the stamp names
    the bytes the compile uses; its refusal when it doesn't verify, or None when the report refused a file of it,
    one under no root of the call, which can't be stamped, and the chain's finding for the refused input says so
    too."""

    def open_file(path: Path) -> IO[bytes]:
        return cast("IO[bytes]", report.open_input(path))

    try:
        return packaged_profile(scope, open_file)
    except InputOutsideRoots:
        return None
    except ScopeRefused as refused:
        return refused


def _stopped(findings: tuple[Finding, ...]) -> Envelope:
    """The run that ended before it compiled anything: the first finding of its refusal, and no bundle."""
    return _envelope([], [findings[0]], payload=False)


def _envelope(entries: list[RuleListCompile], findings: list[Finding], *, payload: bool = True) -> Envelope:
    failed = any(finding.severity is Severity.error for finding in findings)
    return build(
        ResultParts(
            status=EnvelopeStatus.error if failed else EnvelopeStatus.ok,
            findings=findings,
            payload=RulesCompilePayload(bundles=entries).model_dump(mode="json", exclude_none=True)
            if payload
            else None,
        )
    )


# --- the walk (FR-069) ---------------------------------------------------------------------------------------


def _walk(target: _Target) -> tuple[list[str], list[Finding]]:
    """Each list under the root, as its path relative to the anchor, and a finding for each link to a directory
    that leaves the root and each folder that can't be listed."""
    files: list[str] = []
    findings: list[Finding] = []

    def unreadable(_error: OSError) -> None:
        findings.append(_note(Severity.error, ROOT_INVALID, "a folder under the root can't be listed"))

    for current, folders, names in os.walk(target.directory, onerror=unreadable):
        here = Path(current)
        folders[:] = [folder for folder in sorted(folders) if not _is_link(here / folder, target, findings)]
        files.extend(
            (here / name).relative_to(target.anchor).as_posix()
            for name in names
            if name.endswith(LIST_SUFFIX)
        )
    return files, findings


def _is_link(folder: Path, target: _Target, findings: list[Finding]) -> bool:
    """Whether ``folder`` is a link, which the walk doesn't enter; one that leaves the root is also a finding."""
    if not folder.is_symlink():
        return False
    try:
        leaves = not folder.resolve().is_relative_to(target.directory)
    except (OSError, RuntimeError):
        leaves = True
    if leaves:
        relative = folder.relative_to(target.directory).as_posix()
        message = f"the link {relative} leads outside the root, and the walk doesn't follow it"
        findings.append(_note(Severity.error, PATH_OUTSIDE_ROOT, message))
    return True


# --- one list ------------------------------------------------------------------------------------------------


@dataclass
class _Run:
    """The state of one run: the compile of each list so far, its findings, each scope's profile as reported, and
    the refusal that ended the run, if one did. ``old_layout`` says the run bound its project by ``design/``."""

    target: _Target
    report: ToolReport
    profiles: _Profiles
    old_layout: bool = False
    entries: list[RuleListCompile] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    stopped: tuple[Finding, ...] | None = None

    def compile(self, file: str) -> None:
        """Compile ``file``, add its entry or its findings, and set ``stopped`` when the tool can't run."""
        kind = _kind(file)
        if kind is None:
            message = f"{file}: a list's file name is one of {_KINDS}, then {LIST_SUFFIX}"
            self.findings.append(_note(Severity.error, KIND_UNKNOWN, message))
            return
        source = RuleListSource(self.target.origin, kind, file, self.target.base)
        text = self._read(source)
        if text is None:
            return
        try:
            profile = self.profiles[source.scope]
            compiled = compile_rule_list(
                source, text, CompileReason.requested, profile, old_layout=self.old_layout
            )
            self.entries.append(compiled)
        except CompileRefused as refused:
            if refused.findings[0].code.startswith(CELCHECK_PREFIX):
                self.stopped = refused.findings
            self.findings.extend(refused.findings)

    def _read(self, source: RuleListSource) -> bytes | None:
        """The list's bytes, read once through the call's report, or None with the finding of the refusal. The
        read is confined to the root the run was asked for, not only to its origin's folder, which for a project is
        all of ``rules/``: the list is resolved once against that root, checked and read (FR-069). The
        report's entry for the read must be one the stamp carries (``input_wire``), or the list isn't compiled: a
        list named by a valid alias that resolves to a path the stamp can't carry, such as a name with a backslash,
        is ``rules.compile.list_unstampable`` (FR-058)."""
        before = self.report.input_count
        try:
            text = _Files(source, self.report.open_input).list_bytes(self.target.directory)
        except BundleRefused as refused:
            self.findings.extend(refused.findings)
            return None
        except OSError:
            place = source.list_place
            self.findings.append(_finding(source, place, COMPILE_FAILED, "the list can't be read"))
            return None
        entries = self.report.inputs_from(before)
        if not entries or any(input_wire(entry)[1] for entry in entries):
            message = "the list resolves to a path the stamp can't name, so it isn't compiled"
            self.findings.append(
                _finding(source, source.list_place, LIST_UNSTAMPABLE, message, _LIST_UNSTAMPABLE_ACTION)
            )
            return None
        return text


def _kind(file: str) -> RuleListKind | None:
    stem = PurePosixPath(file).name.removesuffix(LIST_SUFFIX)
    try:
        return RuleListKind(stem)
    except ValueError:
        return None
