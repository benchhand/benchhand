# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The host's compile of a project's own rule list (spec 002, FR-040, FR-041, FR-045 to FR-049, FR-052; research
R11 and R18).

``compile_rule_list`` is a ``bundle.Compiler``: ``load_bundle`` calls it once for a project's list whose bundle
isn't valid, and spec 009's ``benchhand rules compile`` calls the same entry point with another reason. It runs
the pinned ``benchhand-celcheck`` tool, the one operation CI and a provider's author run too (FR-041).

Trust comes first (FR-047). ``find_celcheck`` returns the absolute path that the installed ``benchhand-celcheck``
distribution lists, else the development build that ``BENCHHAND_CELCHECK`` selects, else it refuses with
``infra.celcheck.missing``. It never looks at the project, the working folder, ``PATH`` or a source checkout, and
no ``benchhand.toml`` selects a build (FR-052). Only then does the host run the tool's ``version`` and compare it
with the scope manifest's checkers of record: another one is ``infra.celcheck.version``.

The host reads the list's bytes once and feeds them to the tool on standard input, so the bundle's
``source_sha256`` is the hash of those bytes (FR-046). A load hands the compile the scope's profile as the load
read it: the version check reads that manifest's checkers of record, and the tool reads copies of those manifest
and descriptor-set bytes, written to its working folder, so it compiles against the profile the load reported.

Stage, then publish. The tool writes the bundle into a staging folder of its working folder, never into the
destination. The host reads the staged bundle and checks that its ``source_sha256`` is the hash of the bytes it
fed; only then does it publish it, and a compile that is refused, fails or runs out of time makes and touches
nothing at the destination (R9). A project's bundle is a file Git or an editor may touch, so the host installs it
at ``rules/<name>.celbundle.json`` by a one-path write (``project.onepath``) under the project's lock, only while the
list still holds the bytes this compile read and the path the bundle it held when the compile began: otherwise the
compile is ``write.conflict`` and nothing is replaced, so an older compile never overwrites a newer bundle
(ADR-0026). The list is checked before the write and again inside it, once the path is classified and before
anything moves. Each read of the bundle stops past ``MAX_ARTIFACT_BYTES``: a bundle past it is ``cel.limit.exceeded``
and kept. The write's warnings, such as ``write.recovered``, are the compile's ``findings``. Benchhand's and a
provider's bundles the host makes the destination folder for, and any folder above it that is missing, and renames
into place whole, a temporary file beside it then a rename (``storage.atomic``).
The tool runs from a direct argument list, in a fresh working folder outside the list's root (a ``TMPDIR`` inside
it gives way to a system temporary folder), with an environment of ``HOME`` and
``TMPDIR`` only. It has ``COMPILE_TIMEOUT_SECONDS`` and ``MAX_OUTPUT_BYTES``; a child past either is killed with its
process group, the compile is refused and nothing is evaluated. Its error stream goes to ``/dev/null``: it is
never read, so it is cut at no bytes and can't reach a finding (FR-048, FR-049). A refusal relays the tool's
finding codes, when they are known compile codes, and line and column, and its text is the host's own."""

from __future__ import annotations

import contextlib
import hashlib
import importlib.metadata
import json
import os
import selectors
import signal
import stat
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import IO, Final, NamedTuple

from benchhand_contracts.checked import ContractRefusal
from benchhand_contracts.models.cel.bundle_schema import CompileReason, RuleListCompile
from pydantic import ValidationError

from benchhand_core.cel.bundle import (
    PATH_OUTSIDE_ROOT,
    PROJECT_LISTS,
    CompileRefused,
    Origin,
    RuleListSource,
    _finding,
)
from benchhand_core.cel.findings import COMPILE_FAILED, LIMIT_EXCEEDED
from benchhand_core.cel.host import PACKAGED_PROFILES
from benchhand_core.cel.limits import COMPILE_TIMEOUT_SECONDS, MAX_ARTIFACT_BYTES, MAX_OUTPUT_BYTES
from benchhand_core.cel.profile import PROFILE_SUFFIX, ScopeProfile, ScopeRefused, read_scope_profile
from benchhand_core.project.admission import admit
from benchhand_core.project.faults import fault_point
from benchhand_core.project.onepath import OnePathWrite, conflict, sha256_of, write_one_path
from benchhand_core.project.open import (
    ENCLOSING_REPO,
    NOT_FOUND,
    NOT_OPENED,
    OLD_LAYOUT,
    Opened,
    inspect_project,
)
from benchhand_core.project.plan_records import PlanSite
from benchhand_core.project.refs import WorktreeState
from benchhand_core.project.slots import OTHER, OVERSIZE, observe
from benchhand_core.project.store import Store, find_store
from benchhand_core.record.finding import Finding, Severity
from benchhand_core.record.formats import MAX_TEXT_BYTES
from benchhand_core.storage.atomic import PublishedSyncError, make_dirs, write_atomic
from benchhand_core.storage.inside import PathOutsideRootError, inside, read_regular
from benchhand_core.storage.lock import StorageBusyError, hold_folder_lock, hold_store_lock

DISTRIBUTION: Final = "benchhand-celcheck"
"""The distribution that ships the compile tool, and the name of its executable (research R11)."""
ENVIRONMENT_VARIABLE: Final = "BENCHHAND_CELCHECK"
"""Selects a development build of the tool: an absolute path to a regular file outside the project (FR-047)."""

CELCHECK_MISSING = "infra.celcheck.missing"
CELCHECK_VERSION = "infra.celcheck.version"
COMPILE_TIMEOUT = "cel.compile.timeout"

SELECT_ACTION = (
    f"Install the {DISTRIBUTION} distribution, or select a development build with an absolute path in "
    f"{ENVIRONMENT_VARIABLE}. Don't work around this check."
)
VERSION_ACTION = "Install the benchhand-celcheck release this benchhand pins, or select a matching build."
MAX_RELAYED = 50
"""The most tool findings one refusal relays."""
KILL_WAIT_SECONDS: Final = 2.0
"""How long the host waits for a killed child to be reaped before it gives up on it."""

COMPILE_CODES: Final = frozenset(
    {
        "cel.bundle.malformed",
        "cel.bundle.missing",
        "cel.bundle.payload_mismatch",
        "cel.bundle.stale",
        "cel.bundle.wrong_list",
        "cel.check.failed",
        "cel.check.output_type",
        COMPILE_FAILED,
        "cel.descriptor_set.mismatch",
        "cel.extension.unsupported",
        LIMIT_EXCEEDED,
        "cel.option.unsupported",
        PATH_OUTSIDE_ROOT,
        "cel.policy.excluded_feature",
        "cel.policy.explanation",
        "cel.policy.slot_type",
        "cel.presence.dynamic_receiver",
        "cel.presence.has_on_required",
        "cel.presence.unguarded",
        "cel.profile.invalid",
        "cel.profile.not_canonical",
        "cel.profile.unknown_type",
    }
)
"""The codes a compile tool's refusal may carry: the registry's ``cel.`` codes that the tool emits and the
``cel.policy.`` codes only the tool defines. A code outside it is never relayed (FR-049)."""


def find_celcheck(project: Path | None = None, environ: Mapping[str, str] | None = None) -> Path:
    """The compile tool to run, by FR-047's order, or ``CompileRefused`` with ``infra.celcheck.missing``.

    ``project`` is the loaded project's folder, which a selected build must lie outside. ``environ`` is the
    process environment unless a caller gives one."""
    installed = _installed()
    if installed is not None:
        return installed
    selected = (os.environ if environ is None else environ).get(ENVIRONMENT_VARIABLE)
    if not selected:
        raise _missing(
            f"the {DISTRIBUTION} distribution isn't installed and {ENVIRONMENT_VARIABLE} selects no build"
        )
    return _selected(selected, project)


def _missing(message: str) -> CompileRefused:
    finding = Finding.model_validate(
        {
            "code": CELCHECK_MISSING,
            "severity": Severity.error,
            "subject": DISTRIBUTION,
            "message": message,
            "action": SELECT_ACTION,
        }
    )
    return CompileRefused([finding])


def _installed() -> Path | None:
    """The absolute path of the executable that the installed distribution lists, or None."""
    try:
        distribution = importlib.metadata.distribution(DISTRIBUTION)
    except importlib.metadata.PackageNotFoundError:
        return None
    for entry in distribution.files or ():
        if entry.name == DISTRIBUTION:
            path = Path(os.path.abspath(str(distribution.locate_file(entry))))  # noqa: PTH100
            if path.is_file():
                return path
    return None


def _selected(selected: str, project: Path | None) -> Path:
    """The development build ``BENCHHAND_CELCHECK`` names, when it is absolute, a regular file and outside the
    project."""
    path = Path(selected)
    if not path.is_absolute():
        raise _missing(f"{ENVIRONMENT_VARIABLE} isn't an absolute path")
    try:
        regular = stat.S_ISREG(path.stat().st_mode)
    except OSError:
        regular = False
    if not regular:
        raise _missing(f"{ENVIRONMENT_VARIABLE} doesn't name a regular file")
    if project is not None and path.resolve().is_relative_to(project.resolve()):
        raise _missing(
            f"{ENVIRONMENT_VARIABLE} names a file inside the project, which a project can't select"
        )
    return path


# --- running the tool (FR-047, FR-048) -----------------------------------------------------------------------


class _Outcome(Enum):
    done = "done"
    timeout = "timeout"
    output = "output"


@dataclass(frozen=True)
class _Ran:
    outcome: _Outcome
    returncode: int | None = None
    stdout: bytes = b""


def _run(argv: list[str], stdin: bytes, work: Path) -> _Ran:
    """Run ``argv`` directly, in ``work``, with the minimal environment and ``stdin`` as its input. Past the time
    or the output bound the child's process group is killed. Raises ``OSError`` when it can't start."""
    environment = {"HOME": str(work), "TMPDIR": str(work)}
    with tempfile.TemporaryFile(dir=work) as feed:
        feed.write(stdin)
        feed.flush()
        feed.seek(0)
        process = subprocess.Popen(  # noqa: S603 - a resolved, trusted path with a fixed argument list, never a shell
            argv,
            stdin=feed,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=work,
            env=environment,
            start_new_session=True,
            close_fds=True,
        )
    try:
        return _wait(process, time.monotonic() + COMPILE_TIMEOUT_SECONDS)
    finally:
        _kill(process)


def _wait(process: subprocess.Popen[bytes], deadline: float) -> _Ran:
    """Read the child's output to its end and reap it, all before ``deadline``. Once the deadline has passed the
    compile is refused as a timeout, even when the output is complete and the child has exited (FR-048)."""
    gathered = _gather(process, deadline)
    if isinstance(gathered, _Ran):
        return gathered
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return _Ran(_Outcome.timeout)
    try:
        code = process.wait(remaining)
    except subprocess.TimeoutExpired:
        return _Ran(_Outcome.timeout)
    if time.monotonic() >= deadline:
        return _Ran(_Outcome.timeout)
    return _Ran(_Outcome.done, code, bytes(gathered))


def _gather(process: subprocess.Popen[bytes], deadline: float) -> bytearray | _Ran:
    """The child's whole output, or the ``_Ran`` that ends the wait: a timeout or output past its bound."""
    assert process.stdout is not None
    collected = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining) or time.monotonic() >= deadline:
                return _Ran(_Outcome.timeout)
            chunk = os.read(process.stdout.fileno(), 65536)
            if not chunk:
                return collected
            collected += chunk
            if len(collected) > MAX_OUTPUT_BYTES:
                return _Ran(_Outcome.output)


def _kill(process: subprocess.Popen[bytes]) -> None:
    """End the child's process group, so nothing it started outlives it, and reap it. The wait is bounded: a child
    that is stuck in the kernel (a hung file system) isn't waited for, and the compile is refused anyway."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        process.kill()
    try:
        process.wait(KILL_WAIT_SECONDS)
    except subprocess.TimeoutExpired:
        pass  # still there: the refusal stands and nothing blocks on it
    if process.stdout is not None:
        process.stdout.close()


# --- the compile ----------------------------------------------------------------------------------------------


def compile_rule_list(
    source: RuleListSource, text: bytes, reason: CompileReason, profile: ScopeProfile | None = None
) -> RuleListCompile:
    """Compile ``source`` from ``text``, the list's bytes as the caller read them once, and return the compile it
    ran. ``profile`` is the scope's profile as the caller read it; without one the packaged profile is read here.
    The tool writes the bundle into a staging folder; the host publishes it once it has checked it, and not before:
    the bundle of a project's list by ``publish_project_bundle``, any other at ``source.bundle_root``. Raises
    ``CompileRefused`` for no trusted
    tool, a tool that isn't of record, a list that doesn't compile, a bound passed and a bundle that isn't the
    list's."""
    try:
        tool = find_celcheck(source.root)
    except CompileRefused as refused:
        place = source.list_place
        raise CompileRefused(
            [_finding(source, place, found.code, found.message, found.action) for found in refused.findings]
        ) from None
    with tempfile.TemporaryDirectory(prefix="benchhand-celcheck-", dir=_temp_root(source)) as folder:
        work = Path(folder)
        profile = profile if profile is not None else _packaged_profile(source)
        _confirm_version(source, tool, work, profile)
        manifest = _write_profile(source, profile, work)
        anchor = _destination(source)  # a redirected destination is refused before the tool runs
        project = source.origin is Origin.project
        start = _destination_start(source) if project else None
        stage = _output_folder(work)
        argv = [
            str(tool),
            "compile",
            "--scope", str(manifest),
            "--kind", source.kind.value,
            "--root", str(stage),
            "--file", source.file,
            "--out", str(stage / source.bundle_file),
            *_project_path(source),
            "-",
        ]  # fmt: skip
        _judge_run(source, _start(source, argv, text, work))
        data = _bundle_bytes(source, stage, text)
        if project:
            fault_point(COMPILED_POINT)
            published, findings = publish_project_bundle(source, text, start, data)
        else:
            _publish(source, data, anchor)
            published, findings = hashlib.sha256(data).hexdigest(), ()
    fields = {
        "file": source.file,
        "reason": reason.value,
        "bundle": _bundle_name(source),
        "sha256": published,
    }
    return RuleListCompile.model_validate(fields | ({"findings": list(findings)} if findings else {}))


SYSTEM_TEMP: Final = ("/tmp", "/var/tmp")  # noqa: S108 - the system's own temporary folders, tried in this order
"""The temporary folders a compile works in when the one ``TMPDIR`` names lies inside the list's root."""


def _temp_root(source: RuleListSource) -> str | None:
    """The folder the tool's working folder goes into: the configured temporary folder, unless it lies inside the
    list's root, as an in-project ``TMPDIR`` would, so that the tool never writes into the project; then the first
    writable system one outside it. None of them is ``cel.compile.failed``, naming ``TMPDIR``."""
    root = source.root.resolve()
    configured = tempfile.gettempdir()
    if not Path(configured).resolve().is_relative_to(root):
        return None
    for candidate in SYSTEM_TEMP:
        folder = Path(candidate)
        if (
            folder.is_dir()
            and os.access(folder, os.W_OK | os.X_OK)
            and not folder.resolve().is_relative_to(root)
        ):
            return candidate
    message = "the temporary folder TMPDIR names lies inside the list's root, and no system one outside it is writable"
    raise _refusal(source, COMPILE_FAILED, message, "Set TMPDIR to a folder outside the project.")


def _packaged_profile(source: RuleListSource) -> ScopeProfile:
    """The packaged profile of the list's scope, for a compile that no load handed one."""
    try:
        return packaged_profile(source.scope)
    except ScopeRefused as refused:
        raise CompileRefused(list(refused.findings)) from None


def packaged_profile(scope: str, open_input: Callable[[Path], IO[bytes]] | None = None) -> ScopeProfile:
    """The packaged profile of ``scope``, each file opened once, by its path, through ``open_input`` when given,
    such as a call's ``ToolReport.open_input``, so the stamp names the bytes a compile handed it uses (FR-046,
    FR-058). Raises ``ScopeRefused`` as ``read_scope_profile`` does, and whatever ``open_input`` raises that
    isn't an ``OSError``."""
    folder = Path(str(PACKAGED_PROFILES))
    opened = None if open_input is None else (lambda name: open_input(folder / name))
    return read_scope_profile(PACKAGED_PROFILES, scope, open_file=opened)


PROFILE_FOLDER: Final = "profile"
"""The folder in the tool's working folder that holds the copies of the profile the compile was handed."""


def _write_profile(source: RuleListSource, profile: ScopeProfile, work: Path) -> Path:
    """The manifest the tool reads, with its descriptor set beside it: copies of ``profile``'s bytes in the
    working folder, so the tool compiles against the bytes the load read and reported (FR-046, FR-050)."""
    folder = work / PROFILE_FOLDER
    folder.mkdir()
    manifest = folder / f"{source.scope}{PROFILE_SUFFIX}"
    manifest.write_bytes(profile.manifest_bytes)
    (folder / Path(profile.manifest.descriptor_set.file).name).write_bytes(profile.descriptor_set)
    return manifest


def _bundle_name(source: RuleListSource) -> str:
    return f"{PROJECT_LISTS}/{source.bundle_file}" if source.origin is Origin.project else source.bundle_file


def _destination(source: RuleListSource) -> Path:
    """The folder the bundle goes into, resolved: the project's ``rules/`` for a project's list, else the list's own
    root. The bundle's folder must resolve inside it, so a path that a link redirects anywhere else, another folder
    of the project among them, is refused before anything is written (FR-043, FR-069). Resolving
    writes nothing: the folders are made only when the bundle is published."""
    relative = PROJECT_LISTS if source.origin is Origin.project else "."
    try:
        root = source.root.resolve() / relative
        folder = (root / source.bundle_file).parent.resolve()
    except (OSError, RuntimeError):
        message = f"the path {relative} can't be resolved"
        raise CompileRefused([_finding(source, None, PATH_OUTSIDE_ROOT, message)]) from None
    if not folder.is_relative_to(root):
        message = f"the path {relative} resolves outside its root"
        raise CompileRefused([_finding(source, None, PATH_OUTSIDE_ROOT, message)])
    return root


def _publish(source: RuleListSource, data: bytes, anchor: Path) -> None:
    """Publish ``data``, the staged bundle the host has checked, at the bundle's destination: the last step of a
    compile. ``anchor`` is the destination as it was checked before the tool ran: the destination is resolved and
    checked again, and refused unless it is still that folder, so a root moved during the compile, and left behind
    as a link to another tree, gets nothing in either. Its missing folders are made, and the bundle goes into
    place whole by a rename; a file there that isn't regular is never replaced (FR-043)."""
    root = _destination(source)
    if root != anchor:
        message = "the bundle's destination no longer resolves to the folder it was checked as"
        raise CompileRefused([_finding(source, None, PATH_OUTSIDE_ROOT, message)])
    target = root / source.bundle_file
    if target.is_symlink() or (target.exists() and not target.is_file()):
        message = f"the path {source.bundle_file} isn't a regular file, which a bundle never replaces"
        raise CompileRefused([_finding(source, None, PATH_OUTSIDE_ROOT, message)])
    try:
        make_dirs(target.parent)
        write_atomic(target, data)
    except PublishedSyncError:
        pass  # the bundle is in place under its name; only the folder's sync failed
    except OSError:
        raise _refusal(source, COMPILE_FAILED, "the bundle can't be published") from None


def _project_path(source: RuleListSource) -> list[str]:
    """The tool's flag that names a project's list by its project path, so a finding of its own carries ``path``."""
    if source.origin is not Origin.project:
        return []
    return ["--project-path", source.list_place.name]


def _start(source: RuleListSource, argv: list[str], stdin: bytes, work: Path) -> _Ran:
    try:
        return _run(argv, stdin, work)
    except OSError:
        raise _refusal(source, COMPILE_FAILED, "the compile tool didn't start") from None


def _refusal(source: RuleListSource, code: str, message: str, action: str | None = None) -> CompileRefused:
    place = source.list_place
    return CompileRefused([_finding(source, place, code, message, action)])


def _confirm_version(source: RuleListSource, tool: Path, work: Path, profile: ScopeProfile) -> None:
    """Run the tool's ``version`` and refuse unless it is a checker of record of ``profile``, the list's scope's."""
    if not _of_record(profile, _reported_version(tool, work)):
        place = source.list_place
        message = f"the compile tool isn't a checker of record for {source.scope}"
        raise CompileRefused([_finding(source, place, CELCHECK_VERSION, message, VERSION_ACTION)])


def tool_is_of_record(tool: Path, scopes: Iterable[ScopeProfile]) -> bool:
    """Whether the tool's ``version`` is a checker of record of each scope in ``scopes``: the check a caller runs
    before it knows which lists it compiles, so a run with no list still refuses a tool that isn't pinned. Each is
    a scope's profile as the caller read it, the one its lists then compile against; nothing is read here."""
    with tempfile.TemporaryDirectory(prefix="benchhand-celcheck-") as folder:
        reported = _reported_version(tool, Path(folder))
    return all(_of_record(scope, reported) for scope in scopes)


def _reported_version(tool: Path, work: Path) -> object:
    """The tool's ``version`` output, parsed, or None when it didn't answer with JSON and exit 0."""
    try:
        ran = _run([str(tool), "version"], b"", work)
        return json.loads(ran.stdout) if ran.outcome is _Outcome.done and ran.returncode == 0 else None
    except (OSError, ValueError):
        return None


def _of_record(profile: ScopeProfile, reported: object) -> bool:
    """Whether ``reported``, the tool's ``version`` output, equals a checker of record of ``profile``'s manifest."""
    if not isinstance(reported, dict):
        return False
    return any(
        reported == {"engine": record.engine.value, "version": record.version, "cel_go": record.cel_go}
        for record in profile.manifest.checkers_of_record
        if record.engine.value == DISTRIBUTION
    )


def _judge_run(source: RuleListSource, ran: _Ran) -> None:
    """Refuse a compile the tool didn't finish with exit 0."""
    if ran.outcome is _Outcome.timeout:
        message = f"the compile ran past {COMPILE_TIMEOUT_SECONDS} seconds, the fixed bound COMPILE_TIMEOUT_SECONDS (FR-048)"
        raise _refusal(source, COMPILE_TIMEOUT, message)
    if ran.outcome is _Outcome.output:
        message = f"the compile tool wrote more than {MAX_OUTPUT_BYTES} bytes, the fixed bound MAX_OUTPUT_BYTES (FR-048)"
        raise _refusal(source, LIMIT_EXCEEDED, message)
    if ran.returncode != 0:
        raise CompileRefused(_relayed(source, ran.stdout))


def _relayed(source: RuleListSource, stdout: bytes) -> list[Finding]:
    """The refusal of a list the tool didn't compile: its finding codes with their line and column, in the
    host's words (FR-049), and ``cel.compile.failed`` first unless the tool gave it."""
    place = source.list_place
    relayed: list[Finding] = []
    for line in stdout.splitlines()[:MAX_RELAYED]:
        given = _tool_finding(line)
        if given is None:
            continue
        message = f"the compile tool refused the list with {given.code}"
        try:
            relayed.append(_finding(source, place, given.code, message, None, **given.where))
        except (ValidationError, ContractRefusal):
            continue  # a code or a location the contract doesn't accept isn't relayed
    if not any(finding.code == COMPILE_FAILED for finding in relayed):
        message = "the list doesn't compile"
        relayed.insert(0, _finding(source, place, COMPILE_FAILED, message))
    return relayed


class _ToolFinding(NamedTuple):
    code: str
    where: dict[str, int]


def _tool_finding(line: bytes) -> _ToolFinding | None:
    """The code and the line and column of one line of the tool's refusal, and nothing else of it."""
    try:
        document = json.loads(line)
    except ValueError:
        return None
    code = document.get("code") if isinstance(document, dict) else None
    if not isinstance(code, str) or code not in COMPILE_CODES:
        return None
    where = {name: document[name] for name in ("line", "column") if type(document.get(name)) is int}
    return _ToolFinding(document["code"], where)


def _bundle_bytes(source: RuleListSource, root: Path, text: bytes) -> bytes:
    """The bytes of the bundle the tool wrote into ``root``, its staging folder, once its ``source_sha256`` is the
    hash of ``text`` (FR-046)."""
    try:
        data = read_regular(inside(root, source.bundle_file), MAX_ARTIFACT_BYTES)
        recorded = json.loads(data)["rule_list"]["source_sha256"]
    except PathOutsideRootError:
        raise CompileRefused(
            [_finding(source, None, PATH_OUTSIDE_ROOT, "the bundle resolves outside its root")]
        ) from None
    except (OSError, ValueError, KeyError, TypeError):
        raise _refusal(source, COMPILE_FAILED, "the compile tool wrote no readable bundle") from None
    if recorded != hashlib.sha256(text).hexdigest():
        raise _refusal(source, COMPILE_FAILED, "the bundle records another source hash than the list's bytes")
    return data


# --- a project's bundle: a one-path write (ADR-0026; design-v8.7 section 5, One-path writes) ------------------


COMPILED_POINT: Final = "compile.ran"
"""The fault point between the tool's run and the publish of a project's bundle, for the race tests."""
OUTPUT_FOLDER: Final = "out"
"""The folder in the tool's working folder that the tool writes the bundle into, before the host publishes it."""


def _output_folder(work: Path) -> Path:
    folder = work / OUTPUT_FOLDER
    folder.mkdir()
    return folder


def _destination_start(source: RuleListSource) -> str | None:
    """The sha256 of the bundle the project holds before the compile, or None for none: the start of the one-path
    write that publishes the new one. A name that holds no regular file, such as a folder or a link, is refused, as
    a bundle never replaces one (FR-046)."""
    place = source.bundle_place
    try:
        seen = observe(inside(source.bundle_root, source.bundle_file), MAX_ARTIFACT_BYTES)
    except PathOutsideRootError:
        raise CompileRefused(
            [_finding(source, None, PATH_OUTSIDE_ROOT, "the bundle resolves outside its root")]
        ) from None
    if seen.sha256 == OTHER:
        message = f"{place.name} isn't a regular file, which a bundle never replaces"
        raise CompileRefused([_finding(source, None, PATH_OUTSIDE_ROOT, message)])
    if seen.sha256 == OVERSIZE:
        message = (
            f"{place.name} is past {MAX_ARTIFACT_BYTES} bytes, the fixed bound MAX_ARTIFACT_BYTES, so the compile "
            "reads no more of it and doesn't replace it"
        )
        action = f"Remove {place.name}, then load the list again."
        raise CompileRefused([_finding(source, place, LIMIT_EXCEEDED, message, action)])
    return seen.sha256


def publish_project_bundle(
    source: RuleListSource, text: bytes, start: str | None, goal: bytes
) -> tuple[str, tuple[Finding, ...]]:
    """Install ``goal`` as the bundle of the project's list ``source`` by a one-path write, and return its sha256
    with the write's warnings, such as ``write.recovered``.

    ``text`` is the list's bytes the compile read and ``start`` the sha256 of the bundle the path held when it
    began, or None for none. Under the project's lock, the list must still hold ``text`` and the path ``start``
    (or ``goal`` already): a list an editor saved meanwhile, or a bundle another compile published, is
    ``write.conflict``, and nothing is replaced, so an older compile never overwrites a newer bundle. The list is
    checked before the write and again in it, after the path is classified and before anything moves. Each read
    of the bundle stops past ``MAX_ARTIFACT_BYTES``. Under the store lock it runs every mutator's admission first
    (:mod:`~benchhand_core.project.admission`): an interrupted write plan refuses it, and a named save a crash
    interrupted is settled, its ``save.settled`` among the warnings."""
    path = f"{PROJECT_LISTS}/{source.bundle_file}"
    recheck = _source_check(source, text)
    with _project_lock(source) as site:
        settled = () if site is None else admit(site)
        if isinstance(settled, Finding):
            raise CompileRefused([settled])
        if (changed := recheck()) is not None:
            raise CompileRefused([changed])
        write = OnePathWrite(path, start, goal, limit=MAX_ARTIFACT_BYTES, recheck=recheck)
        written = write_one_path(source.root, write)
    if not written.written:
        raise CompileRefused(list(written.findings))
    return sha256_of(goal), (*settled, *written.findings)


def _source_check(source: RuleListSource, text: bytes) -> Callable[[], Finding | None]:
    """A check that the list still holds ``text``: None when it does, else ``write.conflict`` on the list."""
    expected = hashlib.sha256(text).hexdigest()

    def check() -> Finding | None:
        return None if _list_sha256(source) == expected else conflict(source.list_place.name, ())

    return check


def _list_sha256(source: RuleListSource) -> str | None:
    """The sha256 of the list's bytes now, or None when they can't be read."""
    try:
        return hashlib.sha256(read_regular(inside(source.list_root, source.file), MAX_TEXT_BYTES)).hexdigest()
    except (OSError, PathOutsideRootError):
        return None


UNOPENED: Final = frozenset({NOT_FOUND, NOT_OPENED, ENCLOSING_REPO, OLD_LAYOUT})
"""The inspections of a folder no open has recorded in this worktree, or that no open records, such as the
prototype's layout, which an open refuses before it writes: its one-path writes run under the folder lock, which
every open holds while it records a project. Any other refusal of the inspection refuses the publish."""


@contextlib.contextmanager
def _project_lock(source: RuleListSource) -> Iterator[PlanSite | None]:
    """Hold the lock a one-path write of ``source``'s project runs under: the store lock of the project an open
    recorded in this worktree, else the folder lock of a folder no open recorded, which every open holds too. The
    folder is inspected again under the folder lock, so an open that recorded it meanwhile has its store lock taken
    as well, in the order an open takes them. A lock held past its wait is ``storage.busy``. The caller holds
    neither lock. Yields the project's site under its store lock, for the mutator's admission, or None under the
    folder lock alone, where no open recorded a project that could hold an intent or a pending save."""
    try:
        with contextlib.ExitStack() as held:
            opened = _inspected(source)
            if opened is None:
                held.enter_context(hold_folder_lock(source.root))
                opened = _inspected(source)
            if opened is not None:
                store = find_store(opened.folder)
                if not isinstance(store, Store):
                    raise CompileRefused([store] if isinstance(store, Finding) else [])
                held.enter_context(hold_store_lock(store.common_dir, opened.project_id))
                state = WorktreeState(opened.project_id, opened.worktree_id)
                yield PlanSite(store, state, opened.folder, opened.project_path)
            else:
                yield None
    except StorageBusyError as busy:
        raise CompileRefused([busy.finding()]) from None


def _inspected(source: RuleListSource) -> Opened | None:
    """The project an open recorded in ``source``'s folder, or None when none did; another refusal of the
    inspection, such as a pending recovery or a moved project, refuses the publish with its finding."""
    opened = inspect_project(source.root)
    if isinstance(opened, Opened):
        return opened
    if opened.finding.code in UNOPENED:
        return None
    raise CompileRefused([opened.finding])
