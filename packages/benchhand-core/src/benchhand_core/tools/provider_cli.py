# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The body of ``provider.cli`` and ``provider.cli_admin``: one provider subcommand through ``cli/run`` (spec 010,
FR-039, FR-052 to FR-054, FR-066; critique C3, C4; security review S4; lead decision 010-Q1).

The caller gives ``{provider, command, args}`` and nothing of the host. The body:

1. opens every file the host read through spec 011's step interface (``ProviderHost.open_inputs``), the lock of a
   ``uv`` provider included, which reports each as a tool input; a settings or manifest file changed since discovery
   ends the call with ``infra.provider.manifest_changed`` before any provider is negotiated or built;
2. finds the runnable provider and the ``cli`` entry, and refuses an entry whose declared access differs from the
   descriptor the call runs under (``provider.cli_access_mismatch``). An ``admin`` entry of a provider whose
   environment the host builds, any kind but ``system``, is always refused with ``provider.cli_admin_shared_env``
   and starts no process: the host can't yet show that such an environment is private to the provider, across its
   processes, sessions and projects, so it never lets a subcommand change one (FR-039; bead bhn-oc3v9). A lock or
   lease on the key can't show it either. The cache keys a folder by its build inputs, not by what the folder holds now, and shares it across projects
   (A-3), so a changed folder keeps its key, and a later host in another project reuses it as built. Admitting
   such a command needs a private copy under a key of its own, for example one derived from the project. A
   ``system`` provider runs in no environment the host builds, so its ``admin`` entries run;
3. checks ``<cache>/cli``: a folder of its own inside the cache, links resolved, made from the cache's resolved path
   and never its spelling, and not inside the project, judged by the identity of each folder above it, or the
   call ends with ``infra.provider.out_dir_refused`` before any provider starts. So does ``<cache>/envs``, where the
   host's environment builder writes, when it resolves outside the builder's resolved cache or inside the project
   (spec 010 A-3);
4. takes a lease, which starts the provider, and calls ``cli/run`` with the host's ``projectRoot`` and a fresh
   ``outDir`` under ``<cache>/cli``, with ``input: {command, args}``. The folder is removed afterwards, and what
   can't be removed is a warning, ``provider.cli_out_dir_kept``, after the call's own findings. No artifact of the
   result is accepted anywhere (FR-053);
5. gives the host the ``ProviderUse`` of the call and reports the provider to the provenance step.

A start or transport failure is status ``error`` with its ``infra.provider.*`` finding first (exit 2); a refusal of
the body is an ``error`` with a ``provider.*`` finding (exit 1). A result is ``ok`` with the verdict of its coverage,
and so is a failure that isn't one of those, with verdict ``unknown`` (FR-054). The call is never retried."""

from __future__ import annotations

import errno
import os
import shutil
import stat
import tempfile
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus, Verdict
from benchhand_contracts.models.provider.manifest_schema import CliItem

from benchhand_core.envelope import ResultParts, build
from benchhand_core.middleware.chain import ToolBody
from benchhand_core.middleware.containment import InputOutsideRoots
from benchhand_core.middleware.step import CallState, Envelope
from benchhand_core.providers import ProviderHost, ProviderLease, ProviderUse
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.providers.diagnostics import (
    CLI_ACCESS_MISMATCH,
    CLI_ADMIN_SHARED_ENV,
    CLI_OUT_DIR_KEPT,
    HOOK_MISSING,
    OUT_DIR_REFUSED,
    ProviderFailure,
    host_failure,
    provider_failure,
)
from benchhand_core.providers.discovery import DiscoveredProvider
from benchhand_core.providers.environments.store import CacheDirRefused, cache_root, environments_folder
from benchhand_core.providers.findings import failure_finding
from benchhand_core.providers.uses import report_cold_start, report_sent
from benchhand_core.record.finding import Finding, Severity

__all__ = ["CLI_HOOK", "provider_cli_body"]

CLI_HOOK = "cli/run"
"""The hook every provider subcommand runs through."""
_OUT_FOLDER = "cli"
_VERDICTS = {"pass": Verdict.pass_, "fail": Verdict.fail, "unknown": Verdict.unknown}
_ERROR_REFUSALS = frozenset({CLI_ACCESS_MISMATCH, CLI_ADMIN_SHARED_ENV})
"""The diagnostics of the body's own refusals that end the call as ``error``, with an exit status of 1."""
_NO_OUT_DIR = "so no provider is given an outDir there and none is started"
_NO_BUILD = "so no environment is built there and no provider is started"


def provider_cli_body(host: ProviderHost, *, cache: Path | None = None) -> ToolBody:
    """The body of ``provider.cli`` and ``provider.cli_admin`` over ``host``. ``cache`` is the user cache folder
    whose ``cli`` folder holds each call's ``outDir``; without one it is the platform's (``BENCHHAND_CACHE_DIR``)."""

    def body(call: CallState) -> Envelope:
        return _run(host, cache, call)

    return body


def _run(host: ProviderHost, cache: Path | None, call: CallState) -> Envelope:
    """One call, admitted by the host (``ProviderHost.admit``) before the entry's access is checked and for the whole
    call: the check, the inputs and the lease all read the launch the call runs, as no launch change is adopted
    until it ends (PR #1804 review r1)."""
    arguments = call.arguments or {}
    name = str(arguments["provider"])
    try:
        with host.admit():
            return _admitted(host, cache, call)
    except ProviderFailure as refused:  # the admission's refusal: a changed file, or a change held back
        with suppress(ProviderFailure, InputOutsideRoots, OSError):
            host.open_inputs(call.report, [name])  # the stamp names each file read before the refusal
        return _ended(refused, name)


def _admitted(host: ProviderHost, cache: Path | None, call: CallState) -> Envelope:
    arguments = call.arguments or {}
    name, command = str(arguments["provider"]), str(arguments["command"])
    words = [str(word) for word in arguments.get("args") or []]
    assert call.descriptor is not None  # a body runs only for a tool the chain dispatched
    access = call.descriptor.access.value
    try:
        opened = host.open_inputs(call.report, [name])
        _check_entry(_runnable(host, name), command, access)
        parent = _out_parent(cache, host.project_root)
        _check_envs(host.environment_cache, host.project_root)
    except ProviderFailure as failure:
        return _ended(failure, name)
    except CacheDirRefused as refused:
        return _envelope(EnvelopeStatus.error, [refused.finding])
    lease = host.lease(name, report=call.report, inputs=opened)
    if lease.failure is not None:
        return _ended(lease.failure, name)
    with lease:
        # Before the outDir is made: a call that ends before its request goes out still counts the cold start.
        report_cold_start(call.report, lease)
        return _called(host, lease, call, _Request(name, command, words, parent))


@dataclass(frozen=True)
class _Request:
    """What one call asks: the provider, the entry, its words and the checked folder that holds its ``outDir``."""

    provider: str
    command: str
    args: list[str]
    parent: Path


def _runnable(host: ProviderHost, name: str) -> DiscoveredProvider:
    found = host.provider(name)
    if isinstance(found, ProviderFailure):
        raise found
    return found


def _check_entry(provider: DiscoveredProvider, command: str, access: str) -> None:
    """Raise ``ProviderFailure`` when ``provider`` has no entry ``command`` (``provider.hook_missing``), the entry's
    access isn't ``access`` (``provider.cli_access_mismatch``), or it is an ``admin`` entry of a provider whose
    environment the host builds (``provider.cli_admin_shared_env``). Starts, builds and resolves nothing."""
    item = next((each for each in provider.cli if each.name == command), None)
    if item is None:
        raise provider_failure(HOOK_MISSING, f"{provider.name} declares no cli entry {command}")
    if item.access.value != access:
        raise _mismatch(provider.name, item, access)
    if access == "admin" and provider.manifest.environment.kind != "system":
        raise provider_failure(
            CLI_ADMIN_SHARED_ENV,
            f"an admin subcommand of {provider.name} isn't run: environment-changing admin commands aren't "
            "supported yet; the host can't yet show that the environment it builds for a provider is private to "
            "it, and an admin subcommand could change one another provider, session or project also uses "
            "(bead bhn-oc3v9)",
        )


def _mismatch(name: str, entry: CliItem, access: str) -> ProviderFailure:
    return provider_failure(
        CLI_ACCESS_MISMATCH,
        f"the cli entry {entry.name} of {name} declares access {entry.access.value}, "
        f"so it doesn't run as a {access} subcommand",
    )


def _out_parent(cache: Path | None, project: Path) -> Path:
    """The folder ``<cache>/cli`` that holds each call's ``outDir``, made when missing from the cache's resolved path,
    never its spelling, and with its links resolved. Raises ``CacheDirRefused`` for a cache folder the environment
    can't name, and ``infra.provider.out_dir_refused`` for one inside the project, a ``cli`` entry that isn't a
    folder of its own inside the cache, a link out of it included, or one that can't be made or checked. Inside the
    project is judged by identity: a folder above the cache's that is the project's folder, by device and inode, so
    that a spelling the file system takes as the same folder, such as another case, is caught too. Nothing is made
    inside the project."""
    try:
        root = Path(os.path.realpath(cache or cache_root()))
        _refuse_inside(root, os.stat(project))
        expected = root / _OUT_FOLDER
        expected.mkdir(parents=True, exist_ok=True)
        entry, real = os.lstat(expected), Path(os.path.realpath(expected))
    except (OSError, ValueError) as error:
        raise _out_refused(
            f"the cache's {_OUT_FOLDER} folder can't be made or checked ({_errno(error)})"
        ) from None
    if stat.S_ISLNK(entry.st_mode) or not stat.S_ISDIR(entry.st_mode) or real != expected:
        raise _out_refused(f"the cache's {_OUT_FOLDER} folder isn't a folder of its own inside the cache")
    try:
        _refuse_inside(real, os.stat(project), made=True)
    except OSError as error:
        raise _out_refused(f"the cache's {_OUT_FOLDER} folder can't be checked ({_errno(error)})") from None
    return real


def _check_envs(cache: Path | None, project: Path) -> None:
    """Raise ``infra.provider.out_dir_refused`` when ``<cache>/envs``, where the host's environment builder writes
    its locks and environments, resolves outside the resolved ``cache`` or inside the project, judged by identity as
    ``_out_parent`` judges it, or can't be checked. A folder that isn't there yet is made by the builder under the
    resolved cache, so it passes. Nothing is made. A host with no builder (``cache`` None) builds nothing, so it is
    not checked (spec 010 A-3)."""
    if cache is None:
        return
    try:
        root = Path(os.path.realpath(cache))
        real = Path(os.path.realpath(environments_folder(root)))
        _refuse_inside(real, os.stat(project), what="the cache's envs folder", ending=_NO_BUILD)
    except (OSError, ValueError) as error:
        raise _out_refused(f"the cache's envs folder can't be checked ({_errno(error)})", _NO_BUILD) from None
    if not real.is_relative_to(root):
        raise _out_refused("the cache's envs folder resolves outside the cache", _NO_BUILD)


def _refuse_inside(
    folder: Path,
    project: os.stat_result,
    *,
    made: bool = False,
    what: str = "the cache folder",
    ending: str = _NO_OUT_DIR,
) -> None:
    """Raise ``infra.provider.out_dir_refused`` when ``folder``, or a folder above it, is the project's folder by
    its device and inode. A folder that isn't there yet is passed over unless ``made``, since the cache's folder is
    made later; any other ``OSError`` is raised, so the caller refuses. ``what`` names the folder in the message, and
    ``ending`` says what isn't done."""
    for each in (folder, *folder.parents):
        try:
            found = os.stat(each)
        except FileNotFoundError:
            if made:
                raise
            continue
        if (found.st_dev, found.st_ino) == (project.st_dev, project.st_ino):
            raise _out_refused(f"{what} lies inside the project", ending)


def _out_refused(why: str, ending: str = _NO_OUT_DIR) -> ProviderFailure:
    return host_failure(OUT_DIR_REFUSED, f"{why}, {ending}")


def _errno(error: OSError | ValueError) -> str:
    number = getattr(error, "errno", None)
    return errno.errorcode.get(number, "error") if isinstance(number, int) else "error"


def _called(host: ProviderHost, lease: ProviderLease, call: CallState, request: _Request) -> Envelope:
    try:
        out_dir = Path(tempfile.mkdtemp(dir=request.parent))
    except OSError as error:
        failure = _out_refused(f"the call's outDir can't be made ({_errno(error)})")
        return _ended(failure, request.provider)
    try:
        params = {
            "projectRoot": str(host.project_root),
            "outDir": str(out_dir),
            "input": {"command": request.command, "args": request.args},
        }
        pending = lease.call(CLI_HOOK, params)
        report_sent(host, call.report, pending)
        outcome = pending.result()
    finally:
        kept = _removal_failure(out_dir, request.provider)
    return _of_outcome(outcome, request.provider, pending.uses, kept)


def _removal_failure(folder: Path, name: str) -> list[Finding]:
    """Remove the call's ``outDir``, all that can be, and give a warning, ``provider.cli_out_dir_kept``, when some
    of it stays; none when it is all gone."""
    errors: list[BaseException] = []
    shutil.rmtree(folder, onexc=lambda _function, _path, error: errors.append(error))
    if not errors:
        return []
    first = errors[0]
    why = _errno(first) if isinstance(first, OSError) else "error"
    failure = provider_failure(
        CLI_OUT_DIR_KEPT,
        f"the call's outDir can't be removed in full ({why}), so what the provider left there stays in the cache",
    )
    return [_warning(failure_finding(failure, name, "cli", "run"))]


# ---------------------------------------------------------------------------------------------------- envelopes


def _of_outcome(
    outcome: HookOutcome, name: str, uses: Sequence[ProviderUse], after: Sequence[Finding] = ()
) -> Envelope:
    """The envelope of a hook outcome: a failure as ``_ended`` makes it, a result as ``ok`` with the verdict of
    its coverage and the host's own findings as warnings. ``after`` follows the outcome's own findings."""
    if outcome.failure is not None:
        return _ended(outcome.failure, name, uses, after)
    payload = {**(outcome.result or {}), "artifacts": []}  # no artifact is accepted (FR-053)
    findings = [_warning(failure_finding(each, name, "cli", "run")) for each in outcome.findings]
    return _envelope(
        EnvelopeStatus.ok,
        [*findings, *after],
        payload=payload,
        verdict=_VERDICTS[outcome.coverage],
        uses=uses,
    )


def _ended(
    failure: ProviderFailure, name: str, uses: Sequence[ProviderUse] = (), after: Sequence[Finding] = ()
) -> Envelope:
    """The envelope of a failure. A start or transport failure, and a refusal of the body, is ``error`` with the
    finding first; any other, such as a provider's own error or a reason the host gives, is ``ok`` with verdict
    ``unknown`` (FR-054). ``after`` follows the failure's finding, which it never replaces."""
    findings = [failure_finding(failure, name, "cli", "run"), *after]
    if failure.infrastructure or failure.diagnostic in _ERROR_REFUSALS:
        return _envelope(EnvelopeStatus.error, findings, uses=uses)
    return _envelope(EnvelopeStatus.ok, findings, verdict=Verdict.unknown, uses=uses)


def _warning(finding: Finding) -> Finding:
    return finding.model_copy(update={"severity": Severity.warning})


def _envelope(
    status: EnvelopeStatus,
    findings: Sequence[Finding],
    *,
    payload: dict[str, Any] | None = None,
    verdict: Verdict | None = None,
    uses: Sequence[ProviderUse] = (),
) -> Envelope:
    check = None if verdict is None else [verdict]
    return build(
        ResultParts(status=status, findings=findings, payload=payload, check=check, provider_uses=uses)
    )
