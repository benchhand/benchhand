# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The bodies of ``config.list``, ``config.get`` and ``config.set`` (spec 009, FR-054, FR-055, FR-058, FR-075; research
R16). They are admin operations that only ``benchhand config`` runs, through the chain.

``list`` and ``get`` report the limits the run resolved (``RunInputs.limits``): each one's value, default, minimum,
ceiling, unit and source, with the file that set it for a user or project source. ``list`` gives every registered
limit, sorted by name, and ``get`` the one it names. ``set`` writes one limit into the user's ``benchhand.toml``, or
the project's, through ``write.set_key``, which keeps the file's comments, order and layout and creates a missing
file. Before it writes, it refuses a name no entry has (``settings.limit_unknown``) and a value out of the entry's
range (``settings.limit_out_of_range``), each as a ``refused`` envelope with the file untouched. Precedence is plain
(FR-074, ADR-0026): a project's value may be above the user's, so ``set`` checks only the entry's range.

Each body reports the configuration files the loader read to the call's provenance (FR-058). ``set`` reads the file
it writes through the same loader, so that file is among them when it existed; the new bytes are the call's output,
not an input. The payload of ``set`` is the limit as it stands after the write: the written value, unless a layer
above the written file overrides it (the project's file over the user's, or ``--limit`` over both)."""

from __future__ import annotations

from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.config.limits_schema import (
    LimitGetInput,
    LimitList,
    LimitListInput,
    LimitSetInput,
    LimitSource,
    Target,
)
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus

from benchhand_core.config.limits import (
    REGISTRY,
    SETTINGS_LIMIT_OUT_OF_RANGE,
    SETTINGS_LIMIT_UNKNOWN,
    LimitEntry,
    LimitValue,
    ResolvedLimits,
)
from benchhand_core.config.load import CONFIG_FILE, file_label
from benchhand_core.config.write import ConfigWriteRefusedError, set_key
from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.middleware.build import RunInputs
from benchhand_core.record.finding import Severity
from benchhand_core.storage.atomic import PublishedSyncError

__all__ = [
    "SETTINGS_LIMIT_OUT_OF_RANGE",
    "SETTINGS_LIMIT_UNKNOWN",
    "SETTINGS_NO_PROJECT",
    "config_get_body",
    "config_list_body",
    "config_set_body",
]

SETTINGS_NO_PROJECT = "settings.no_project"
"""A ``config.set`` that targets the project's file in a call that names no project."""

_RANK = {LimitSource.default: 0, LimitSource.user: 1, LimitSource.project: 2, LimitSource.cli: 3}
"""A layer's place in the precedence: a later one overrides the ones before it (FR-074)."""
_LISTED = "See every limit and its range"
_SHOWN = "See the limit and its range"
_LIST_FIX = "run `benchhand config list` to see each limit's name and range"


def _arguments[T](call: CallState, expected: type[T]) -> T:
    """The call's validated arguments, which are of the model ``expected``."""
    if not isinstance(call.input, expected):
        raise TypeError(f"{expected.__name__} is the only input this tool runs on")
    return call.input


def _report(entry: LimitEntry, value: LimitValue) -> dict[str, object]:
    report: dict[str, object] = {
        "name": entry.name,
        "owner": entry.owner,
        "value": value.value,
        "default": entry.default,
        "minimum": entry.minimum,
        "ceiling": entry.ceiling,
        "unit": entry.unit.value,
        "source": value.source.value,
    }
    if value.file is not None:
        report["file"] = value.file
    return report


def _ok(reports: list[dict[str, object]]) -> Envelope:
    payload = LimitList.model_validate({"limits": reports})
    return build(
        ResultParts(
            status=EnvelopeStatus.ok,
            payload=payload.model_dump(mode="json", by_alias=True, exclude_none=True),
        )
    )


def _refused(code: str, name: str, message: str, *, again: str, why: str) -> Envelope:
    finding = Finding.model_validate(
        {
            "code": code,
            "severity": Severity.error,
            "message": message,
            "subject": name,
            "action": _LIST_FIX,
        }
    )
    next_action = EnvelopeNextAction(tool="config.list", arguments={}, reason=again, needs_user=False)
    return build(
        ResultParts(
            status=EnvelopeStatus.refused,
            findings=[finding],
            reason=why,
            next_actions=[next_action],
        )
    )


def _unknown(name: str) -> Envelope:
    return _refused(
        SETTINGS_LIMIT_UNKNOWN,
        name,
        f"{name} is not a limit",
        again=_LISTED,
        why="No limit has that name, so nothing was read or written",
    )


def _entry(name: str) -> LimitEntry | None:
    return next((entry for entry in REGISTRY.entries() if entry.name == name), None)


def config_list_body(inputs: RunInputs) -> ToolBody:
    """The body of ``config.list``: every registered limit as the run resolved it."""

    def body(call: CallState) -> Envelope:
        _arguments(call, LimitListInput)
        inputs.report_config(call)
        values = inputs.limits.values
        return _ok([_report(entry, values[entry.name]) for entry in REGISTRY.entries()])

    return body


def config_get_body(inputs: RunInputs) -> ToolBody:
    """The body of ``config.get``: the one limit the call names, as the run resolved it."""

    def body(call: CallState) -> Envelope:
        arguments = _arguments(call, LimitGetInput)
        inputs.report_config(call)
        entry = _entry(arguments.name)
        if entry is None:
            return _unknown(arguments.name)
        return _ok([_report(entry, inputs.limits.values[entry.name])])

    return body


def _target_file(call: CallState, target: Target) -> tuple[LimitSource, Path] | Envelope:
    """The layer and the file ``target`` names, or the refusal when the call has no such folder."""
    context = call.context
    if target is Target.project:
        if context.project_root is None:
            return _refused(
                SETTINGS_NO_PROJECT,
                CONFIG_FILE,
                "the call names no project, so there is no project file to write",
                again=_LISTED,
                why="No file was written",
            )
        return LimitSource.project, context.project_root / CONFIG_FILE
    if context.user_config_root is None:
        return _refused(
            SETTINGS_NO_PROJECT,
            CONFIG_FILE,
            "the call has no user configuration folder, so there is no user file to write",
            again=_LISTED,
            why="No file was written",
        )
    return LimitSource.user, context.user_config_root / CONFIG_FILE


def _after_write(entry: LimitEntry, written: LimitValue, limits: ResolvedLimits) -> dict[str, object]:
    """The limit as it stands once ``written`` is in its file: ``written`` unless a layer above its file already
    sets the limit, which the write doesn't change."""
    current = limits.values[entry.name]
    return _report(entry, current if _RANK[current.source] > _RANK[written.source] else written)


def config_set_body(inputs: RunInputs) -> ToolBody:
    """The body of ``config.set``: one limit written into the user's or the project's ``benchhand.toml``."""

    def body(call: CallState) -> Envelope:
        arguments = _arguments(call, LimitSetInput)
        inputs.report_config(call)
        entry = _entry(arguments.name)
        if entry is None:
            return _unknown(arguments.name)
        if not entry.allows(arguments.value):
            return _refused(
                SETTINGS_LIMIT_OUT_OF_RANGE,
                entry.name,
                entry.range_text(),
                again=_SHOWN,
                why="The value is outside the limit's range, so nothing was written",
            )
        placed = _target_file(call, arguments.target)
        if isinstance(placed, Envelope):
            return placed
        source, file = placed
        table, key = entry.key_path
        try:
            set_key(file, table, key, arguments.value)
        except ConfigWriteRefusedError as refused:
            return _refused_write(refused.finding)
        except PublishedSyncError:
            pass  # the new file is in place; only the folder's sync failed (write.py)
        label = CONFIG_FILE if source is LimitSource.project else file_label(file, inputs.home)
        return _ok(
            [_after_write(entry, LimitValue(entry.name, arguments.value, source, label), inputs.limits)]
        )

    return body


def _refused_write(finding: Finding) -> Envelope:
    return build(
        ResultParts(
            status=EnvelopeStatus.refused,
            findings=[finding],
            reason="The file can't be edited as it is, so nothing was written",
            next_actions=[
                EnvelopeNextAction(tool="config.list", arguments={}, reason=_LISTED, needs_user=False)
            ],
        )
    )
