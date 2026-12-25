# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The environment lock of a build: ``env/lock.txt`` (design-v8.7 §2 Required outputs, §9 Part cache, §10 handover
zip).

Every build writes it, and a part-cache hit doesn't skip it: the file says which locked environments the build's
outputs came from, so it is made from the providers this build credited, not from what an entry stored. Each such
provider gets one section, in provider-name order. A section opens with comment lines for the provider's name, its
environment key, and the interpreter and platform the key was computed for, then lists the provider's resolved set in
``uv export`` form: ``name[extras]==version ; marker`` with one ``--hash=sha256:`` for each wheel the install
accepts, sorted by name and marker. Where a distribution comes from (an index, a find-links location or a direct URL)
stays out, as it does from the host's preflight answer. The text holds nothing of the build or the host, so two
builds of one version in one environment give the same bytes, and a changed lock or key gives other bytes.

The host's preflight accessor gives each environment (:class:`~benchhand_core.kernel.keys.EnvironmentKeys`). A build
with no accessor, as one run without a provider host, or one that used no provider, publishes no ``env/lock.txt``, and
neither does a build with a provider that the accessor can't give an environment of: a lock that left out an
environment would credit the build with a record it doesn't hold. The role stays ``output.missing``, and for a
provider with no environment a ``build.environment_unlocked`` error says which and why."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping

from benchhand_contracts import Finding

from benchhand_core.checks.expected import PROJECT
from benchhand_core.checks.outputs import ENV_LOCK_ROLE
from benchhand_core.kernel.keys import EnvironmentKeys
from benchhand_core.project.job import PATH_REFUSED, Job, publish_in_job
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.host import Preflight
from benchhand_core.record.finding import error

__all__ = ["ENVIRONMENT_UNLOCKED", "lock_document", "publish_lock"]

ENVIRONMENT_UNLOCKED = "build.environment_unlocked"
_MESSAGE_MAX = 1000
_HEADER = (
    "# benchhand env/lock.txt: the locked requirements of each provider environment this build ran in\n"
    "# One section for each provider, by name; each requirement is as `uv export` writes it.\n"
)


def _requirement(name: str, version: str, marker: str, extras: tuple[str, ...], hashes: Iterable[str]) -> str:
    """One resolved distribution as an ``uv export`` line: ``name[extras]==version ; marker`` and one continued
    ``--hash`` line for each wheel, sorted. A direct URL has no version, so it is the bare name."""
    spec = name + (f"[{','.join(sorted(set(extras)))}]" if extras else "")
    spec += f"=={version}" if version else ""
    spec += f" ; {marker}" if marker else ""
    return spec + "".join(f" \\\n    --hash=sha256:{each}" for each in sorted(set(hashes)))


def _requirements(answer: Preflight) -> list[str]:
    """The environment's resolved set as sorted requirement lines: the lock's entries with their markers and extras
    when the host gave them, else the pins alone."""
    if answer.resolved:
        rows = [(each.name, each.version, each.marker, each.extras, each.sha256) for each in answer.resolved]
    else:
        rows = [(each.name, each.version, "", (), each.sha256) for each in answer.distributions]
    return [_requirement(*row) for row in sorted(rows, key=lambda row: row[:3])]


def _section(name: str, answer: Preflight) -> str:
    lines = [f"# provider: {name}", f"# environment-key: {answer.key.digest}"]
    if answer.target is not None:
        lines += [f"# interpreter: {answer.target[0]}", f"# platform: {answer.target[1]}"]
    return "\n".join([*lines, *_requirements(answer)]) + "\n"


def lock_document(environments: Mapping[str, Preflight]) -> bytes:
    """``env/lock.txt`` for ``environments``, each provider's preflight answer by provider name: UTF-8, ``\\n`` line
    ends, the same bytes for the same answers."""
    sections = [_section(name, environments[name]) for name in sorted(environments)]
    return (_HEADER + "".join(f"\n{each}" for each in sections)).encode()


def _unlocked(providers: Mapping[str, str]) -> Finding:
    listed = "; ".join(f"{name}: {why}" for name, why in sorted(providers.items()))
    message = f"the build has no env/lock.txt, since no locked environment is known for {listed}"
    return error(ENVIRONMENT_UNLOCKED, ENV_LOCK_ROLE, message[:_MESSAGE_MAX], subject=PROJECT)


def _asked(keys: EnvironmentKeys, name: str) -> Preflight | str:
    """The environment of ``name``, or why the accessor has none."""
    try:
        return keys.preflight(name)
    except ProviderFailure as failure:
        return failure.message


def publish_lock(
    job: Job, keys: EnvironmentKeys | None, providers: Iterable[str]
) -> tuple[str, int] | Finding | None:
    """Publish ``env/lock.txt`` for ``providers``, the providers the build credited, create-only: the sha256 and
    size of the bytes published; None when the build has no accessor or used no provider; else the finding that says why nothing is published, such as
    ``build.environment_unlocked`` for each provider whose environment the accessor can't give, or
    ``build.path_refused`` for an entry already at the role, which stays as it was."""
    names = sorted(set(providers))
    if keys is None or not names:
        return None
    answers = {name: _asked(keys, name) for name in names}
    refused = {name: why for name, why in answers.items() if isinstance(why, str)}
    if refused:
        return _unlocked(refused)
    environments = {name: answer for name, answer in answers.items() if isinstance(answer, Preflight)}
    data = lock_document(environments)
    try:
        published = publish_in_job(job, ENV_LOCK_ROLE, data)
    except FileExistsError:
        message = f"{ENV_LOCK_ROLE} already holds an entry before the build published it, so nothing is written there"
        return error(PATH_REFUSED, ENV_LOCK_ROLE, message, subject=PROJECT)
    if isinstance(published, Finding):
        return published
    return hashlib.sha256(data).hexdigest(), len(data)
