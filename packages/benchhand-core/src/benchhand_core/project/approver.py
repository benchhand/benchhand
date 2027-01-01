# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Who an approval is by, when its call names nobody (bead bhn-41rth).

``release.approve`` and ``record.approve_decision`` take the user's own ``by``. A call that omits it takes the
name from the first of two places that gives a usable one: the ``name`` of the ``[user]`` table of the user's
``benchhand.toml`` (``config``), then git's ``user.name`` for the project's repository (``git``). The approval
records which. An explicit ``by`` always wins and is recorded as ``call``. With neither name set the call is
refused and the finding names both places. ``release.prepare`` shows the name, so the agent confirms it with the
user instead of asking; a ``release.approve`` call that omits ``by`` echoes it back as ``approver``, and is refused
before anything is written when the echo is missing or the name in force is now another, so an approval never
records a name the user didn't confirm. The echo stays outside the view digest.

A name is usable when it is nonblank after trimming and within the contract's bound for an approver
(``UserSettings.name``, the same rule as ``by``). git's ``user.name`` is read as git resolves it for the repository:
its own, the user's global and the system's, in git's order; ``GIT_AUTHOR_NAME`` and the other variables are the
version-save identity's and don't name an approver. The attestation isn't a security control (ADR-0026 decision 1):
the name says who the call recorded, and nothing here proves it."""

from __future__ import annotations

from dataclasses import dataclass

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig, UserSettings
from benchhand_contracts.models.project.decision_schema import ProjectApprovalBySource
from pydantic import ValidationError

from benchhand_core.record.finding import error

__all__ = ["Approver", "configured_name", "resolve_approver", "unconfirmed_finding", "unset_finding"]


@dataclass(frozen=True)
class Approver:
    """The name an approval records as ``by``, and where it came from."""

    name: str
    source: ProjectApprovalBySource


def _usable(value: object) -> str | None:
    """``value`` trimmed, when it is a string the contract takes as an approver; else None."""
    if not isinstance(value, str):
        return None
    trimmed = value.strip()
    try:
        UserSettings(name=trimmed)
    except ValidationError:
        return None
    return trimmed


def configured_name(config: BenchhandConfig) -> str | None:
    """The user's configured name, ``[user] name``, or None when it is unset."""
    return None if config.user is None else _usable(config.user.name)


def _git_name(repo: pygit2.Repository) -> str | None:
    try:
        return _usable(repo.config["user.name"])
    except (KeyError, pygit2.GitError):
        return None


def resolve_approver(configured: str | None, repo: pygit2.Repository) -> Approver | None:
    """The approver a call that names nobody gets: the user's ``configured`` name, else git's ``user.name`` for
    ``repo``; None when neither is set."""
    if configured is not None and (name := _usable(configured)) is not None:
        return Approver(name, ProjectApprovalBySource.config)
    if (name := _git_name(repo)) is not None:
        return Approver(name, ProjectApprovalBySource.git)
    return None


def unset_finding(code: str, subject: str) -> Finding:
    """The finding with ``code`` that refuses a call with no ``by`` and no configured name anywhere: it names both
    places to set one, and the call itself."""
    message = (
        'the call names no approver (by), and neither name is set: add `name = "<your name>"` under [user] in '
        'your user benchhand.toml, or run `git config user.name "<your name>"` in the project; or pass by, the '
        "name of the user who approves"
    )
    return error(code, ".", message, subject=subject)


def unconfirmed_finding(code: str, subject: str, now: Approver, confirmed: Approver | None) -> Finding:
    """The finding with ``code`` that refuses a call with no ``by`` that doesn't echo the approver the user
    confirmed, or echoes one that is no longer the one in force: it names the approver in force now, so the agent
    can confirm that name with the user, and writes nothing."""
    shown = f"{now.name} ({now.source.value})"
    if confirmed is None:
        message = (
            f"the call names no approver (by) and doesn't echo the approver release.prepare returned: the name "
            f"now in force is {shown}. Confirm it with the user, then pass it as approver, or pass by"
        )
    else:
        message = (
            f"the approver {confirmed.name} ({confirmed.source.value}) the call confirms is no longer the one in "
            f"force, which is now {shown}: the name changed after it was confirmed. Run release.prepare again, "
            "confirm the name with the user, and pass it as approver, or pass by"
        )
    return error(code, ".", message, subject=subject)
