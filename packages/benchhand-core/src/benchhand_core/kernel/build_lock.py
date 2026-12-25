# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The environment lock of a build: ``env/lock.txt`` (design-v8.7 §2 Required outputs, §9 Part cache, §10 handover
zip).

Every build writes it, and a part-cache hit doesn't skip it: the file says which locked environments the build's
outputs came from, so it is made from what produced them, never from what an entry stored and never from a lookup
at the end of the build. Each provider gets one section, in provider-name order. A section opens with comment lines
for the provider's name, its environment key, and the interpreter and platform the key was computed for, then lists
the provider's resolved set as a redacted inventory: each distribution in the requirement form of ``uv export``,
``name[extras]==version ; marker`` with one ``--hash=sha256:`` for each wheel the install accepts, sorted by name
and marker, and where it comes from (an index, a find-links location or a direct URL) left out, as it is from the
host's answers. So a distribution from a direct URL is its bare name and its hashes: the file is a record of what
ran, not a lock ``uv`` installs from. The text holds nothing of the build or the host, so two builds of one version
in one environment give the same bytes, and a changed lock or key gives other bytes.

Where each environment comes from (:class:`LockSources`):

- **A provider a request of the build was dispatched to** has the environment the host built and launched its
  process in (:class:`Launches`, which :class:`~benchhand_core.kernel.assemble_stage.HostKernel` keeps): its key
  and the resolved set the builder installed, after any replacement of a lock's placeholder pins. A dispatched
  request counts whatever its reply, a timeout or a failure included; one that never started a process doesn't.
- **A provider of a reused result** has the key bound to that result, its receipt row's
  ``key_document.runtime_key``, or for its print files their exporter's ``key_document.exporter`` key, with the
  environment that key was computed from before any stage was sent. A
  provider both dispatched and reused must have been launched in the environment of that key.
- **A provider whose results the build credited** must be one of those two.

A provider whose environment can't be established that way, one launched in no environment the host built (a
``system`` provider), in two environments in one build, in another than its reused results are bound to, or one the
build credited with no such record, leaves ``env/lock.txt`` unpublished: a lock that left it out or named another
environment would credit the build with a record it doesn't hold. The role stays ``output.missing``, and a
``build.environment_unlocked`` error names each such provider and why. A build with no launch record at all, as one
run without a provider host, publishes none either, with no error."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from benchhand_contracts import Finding

from benchhand_core.checks.expected import PROJECT
from benchhand_core.checks.outputs import ENV_LOCK_ROLE
from benchhand_core.project.job import PATH_REFUSED, Job, publish_in_job
from benchhand_core.providers.environments.key import NO_SOURCE, LaunchedEnvironment, ResolvedDistribution
from benchhand_core.providers.host import Preflight
from benchhand_core.record.finding import error

__all__ = [
    "ENVIRONMENT_UNLOCKED",
    "Launches",
    "LockSources",
    "environment_of",
    "lock_document",
    "publish_lock",
]

ENVIRONMENT_UNLOCKED = "build.environment_unlocked"
_MESSAGE_MAX = 1000
_HEADER = (
    "# benchhand env/lock.txt: the locked requirements of each provider environment this build ran in\n"
    "# One section for each provider, by name. Each requirement is in uv export's form with its source left out:\n"
    "# a redacted inventory of what ran, not a lock to install from.\n"
)


@runtime_checkable
class Launches(Protocol):
    """A build's launch record: each provider a request of the build was dispatched to, with each distinct
    environment the host launched a process of it in, None for a process it built none for."""

    def launched(self) -> Mapping[str, Sequence[LaunchedEnvironment | None]]: ...


@dataclass(frozen=True)
class LockSources:
    """What ``env/lock.txt`` is made from: the build's launch record, the providers whose results it credited, the
    runtime keys bound to each provider's reused results, and the environment each such key was computed from, by
    provider name."""

    launched: Mapping[str, Sequence[LaunchedEnvironment | None]]
    used: frozenset[str] = frozenset()
    reused: Mapping[str, frozenset[str]] = field(default_factory=dict)
    bound: Mapping[str, LaunchedEnvironment] = field(default_factory=dict)


def environment_of(answer: Preflight) -> LaunchedEnvironment:
    """The environment the preflight ``answer`` gave before any stage was sent: its key, its resolved set when the
    host gave one, else its pins alone, and its target."""
    resolved = answer.resolved or tuple(
        ResolvedDistribution(each.name, each.version, each.sha256, NO_SOURCE) for each in answer.distributions
    )
    return LaunchedEnvironment(answer.key, resolved, answer.target)


def _requirement(distribution: ResolvedDistribution) -> str:
    """One resolved distribution in ``uv export``'s requirement form: ``name[extras]==version ; marker`` and one
    continued ``--hash`` line for each wheel, sorted. A direct URL has no version, so it is the bare name."""
    extras = distribution.extras
    spec = distribution.name + (f"[{','.join(sorted(set(extras)))}]" if extras else "")
    spec += f"=={distribution.version}" if distribution.version else ""
    spec += f" ; {distribution.marker}" if distribution.marker else ""
    return spec + "".join(f" \\\n    --hash=sha256:{each}" for each in sorted(set(distribution.sha256)))


def _section(name: str, environment: LaunchedEnvironment) -> str:
    lines = [f"# provider: {name}", f"# environment-key: {environment.key.digest}"]
    if environment.target is not None:
        lines += [f"# interpreter: {environment.target[0]}", f"# platform: {environment.target[1]}"]
    ordered = sorted(environment.resolved, key=lambda each: (each.name, each.version, each.marker))
    return "\n".join([*lines, *(_requirement(each) for each in ordered)]) + "\n"


def lock_document(environments: Mapping[str, LaunchedEnvironment]) -> bytes:
    """``env/lock.txt`` for ``environments``, each provider's environment by provider name: UTF-8, ``\\n`` line
    ends, the same bytes for the same environments."""
    sections = [_section(name, environments[name]) for name in sorted(environments)]
    return (_HEADER + "".join(f"\n{each}" for each in sections)).encode()


def _keys(keys: Iterable[str]) -> str:
    return ", ".join(sorted(keys))


def _launched(
    found: Sequence[LaunchedEnvironment | None], reused: frozenset[str] | None
) -> LaunchedEnvironment | str:
    """The one environment of ``found`` a provider was launched in, which its reused results, when it has any, are
    bound to; else why it has none."""
    if None in found:
        return "the host launched its process in no environment it built, so none is locked"
    environments = [each for each in found if each is not None]
    if len(environments) != 1:
        return f"its processes ran in {len(environments)} environments in this build"
    (environment,) = environments
    if reused is not None and reused != {environment.key.digest}:
        return (
            f"its reused results are bound to the environment key {_keys(reused)}, and this build launched it in "
            f"{environment.key.digest}"
        )
    return environment


def _environment(name: str, sources: LockSources) -> LaunchedEnvironment | str:
    """The environment of ``name`` as :class:`LockSources` establishes it, or why it can't."""
    reused = sources.reused.get(name)
    found = sources.launched.get(name)
    if found is not None:
        return _launched(found, reused)
    if reused is not None:
        bound = sources.bound.get(name)
        if bound is None or reused != {bound.key.digest}:
            return f"its reused results are bound to the environment key {_keys(reused)}, of no known environment"
        return bound
    return "the build has no record of the environment its process ran in"


def _unlocked(providers: Mapping[str, str]) -> Finding:
    listed = "; ".join(f"{name}: {why}" for name, why in sorted(providers.items()))
    message = f"the build has no env/lock.txt, since no locked environment is known for {listed}"
    return error(ENVIRONMENT_UNLOCKED, ENV_LOCK_ROLE, message[:_MESSAGE_MAX], subject=PROJECT)


def publish_lock(job: Job, sources: LockSources | None) -> tuple[str, int] | Finding | None:
    """Publish ``env/lock.txt`` for every provider ``sources`` names, create-only: the sha256 and size of the bytes
    published; None when the build has no launch record or no provider ran; else the finding that says why nothing
    is published, such as ``build.environment_unlocked`` for each provider whose environment can't be established,
    or ``build.path_refused`` for an entry already at the role, which stays as it was."""
    if sources is None:
        return None
    names = sorted({*sources.used, *sources.launched, *sources.reused})
    if not names:
        return None
    found = {name: _environment(name, sources) for name in names}
    refused = {name: why for name, why in found.items() if isinstance(why, str)}
    if refused:
        return _unlocked(refused)
    environments = {name: each for name, each in found.items() if isinstance(each, LaunchedEnvironment)}
    data = lock_document(environments)
    try:
        published = publish_in_job(job, ENV_LOCK_ROLE, data)
    except FileExistsError:
        message = f"{ENV_LOCK_ROLE} already holds an entry before the build published it, so nothing is written there"
        return error(PATH_REFUSED, ENV_LOCK_ROLE, message, subject=PROJECT)
    if isinstance(published, Finding):
        return published
    return hashlib.sha256(data).hexdigest(), len(data)
