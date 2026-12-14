# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Recording steps and a cut spy, shared by the chain core tests and the chain wiring tests (spec 011, FR-020,
FR-056). Each step logs every act on a call, with what it saw of the call; the spy logs each call of the cut.
The helpers keep no expected trace: each test states its own."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import pytest
from benchhand_core.middleware import (
    CallContext,
    CallState,
    Envelope,
    JsonObject,
    RefusedArgument,
    bounding,
)
from benchhand_core.middleware.chain import ChainSteps
from benchhand_core.record.finding import Finding

VALIDATED: JsonObject = {"value": "validated"}
"""The arguments a recording validation step that passes sets on the call."""


@dataclass
class Log:
    """Every step call and body run of one chain in order, with what each step saw of the call."""

    events: list[str] = field(default_factory=list)
    seen: dict[str, tuple[JsonObject | None, tuple[RefusedArgument, ...] | None, str]] = field(
        default_factory=dict
    )
    contexts: dict[str, CallContext] = field(default_factory=dict)

    def record(self, event: str, call: CallState) -> None:
        """Log ``event`` with copies of what the step saw, so nothing done to the call later rewrites them."""
        self.events.append(event)
        self.seen[event] = (copy.deepcopy(call.arguments), copy.deepcopy(call.refusal), repr(call))
        self.contexts[event] = copy.deepcopy(call.context)


@dataclass
class RecordingStep:
    """A step that logs each act; ``answer`` ends the inbound pass, and ``adds`` names the findings it adds by
    method."""

    log: Log
    name: str
    answer: Envelope | None = None
    adds: dict[str, list[Finding]] = field(default_factory=dict)

    def _act(self, method: str, call: CallState) -> None:
        self.log.record(f"{self.name}.{method}", call)
        for added in self.adds.get(method, []):
            call.add_finding(added)

    def inbound(self, call: CallState) -> Envelope | None:
        self._act("inbound", call)
        return self.answer

    def outbound(self, call: CallState) -> None:
        self._act("outbound", call)

    def commit(self, call: CallState) -> None:
        self._act("commit", call)


@dataclass
class RecordingValidation(RecordingStep):
    """The validation step: it sets ``VALIDATED`` on the call, or ``refusal`` when one is given, and keeps each
    raw value it was handed."""

    refusal: tuple[RefusedArgument, ...] | None = None
    raw_seen: list[JsonObject] = field(default_factory=list)

    def check(self, raw: JsonObject, call: CallState) -> Envelope | None:
        self.raw_seen.append(copy.deepcopy(raw))
        if self.refusal is None:
            call.arguments = copy.deepcopy(VALIDATED)
        else:
            call.refusal = self.refusal
        self.log.record(f"{self.name}.check", call)
        return self.answer


@dataclass
class Recorders:
    """The recording steps of one chain, by step name."""

    validation: RecordingValidation
    later: dict[str, RecordingStep]

    def steps(self) -> ChainSteps:
        return ChainSteps(validation=self.validation, **self.later)


def recorders(
    log: Log,
    answers: Mapping[str, Envelope] | None = None,
    refusal: tuple[RefusedArgument, ...] | None = None,
) -> Recorders:
    """Six recording steps; ``answers`` names the steps that end the inbound pass with an envelope, and
    ``refusal`` is the refused arguments validation reports."""
    answers = answers or {}
    later = {name: RecordingStep(log, name, answers.get(name)) for name in ChainSteps._fields[1:]}
    validation = RecordingValidation(log, "validation", answers.get("validation"), refusal=refusal)
    return Recorders(validation, later)


def recording_steps(
    log: Log,
    answers: Mapping[str, Envelope] | None = None,
    refusal: tuple[RefusedArgument, ...] | None = None,
) -> ChainSteps:
    """The chain's steps of ``recorders``."""
    return recorders(log, answers, refusal).steps()


def spy_on_cut(log: Log, monkeypatch: pytest.MonkeyPatch) -> Log:
    """Make ``log`` record each call of the real cut as ``cut``, and return it."""
    real = bounding.bound

    def recording_bound(result: Envelope, call_context: CallContext, *rest: Any, **named: Any) -> Envelope:
        log.events.append("cut")
        return real(result, call_context, *rest, **named)

    monkeypatch.setattr(bounding, "bound", recording_bound)
    return log


def spy_on_refresh(log: Log, monkeypatch: pytest.MonkeyPatch) -> Log:
    """Make ``log`` record each call of the builder's ``refresh_guidance()`` from the cut call site as
    ``refresh``, and return it. ``bound`` keeps the envelope and records nothing, so a refresh the log shows
    is the chain's own."""
    real = bounding.refresh_guidance

    def recording_refresh(result: Envelope) -> Envelope:
        log.events.append("refresh")
        return real(result)

    monkeypatch.setattr(bounding, "refresh_guidance", recording_refresh)
    monkeypatch.setattr(bounding, "bound", lambda result, call_context, *rest, **named: result)
    return log
