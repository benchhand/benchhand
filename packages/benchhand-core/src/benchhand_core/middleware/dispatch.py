# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Dispatch, the chain's first act on a call, before validation (spec 011, FR-064, FR-067, FR-069; analyze S1,
S6).

In order, dispatch looks up the tool, checks that the call's surface may reach it, and only then parses the raw
arguments with the strict parser, so arguments that fail to parse never hide an unknown name or an admin refusal:
neither depends on the arguments. Surfaces ``mcp`` and ``debug`` leave out ``admin`` descriptors, and ``cli``
includes them.
The surface comes from the ``CallContext`` that edge code sets: dispatch reads no client value, and a request a
provider forwards never has surface ``cli``. A refusal is an error envelope that skips every inbound step and the
body, and still takes the outbound and commit passes, so it gets its audit entry and stamp. The admin refusal
stays apart from the policy step. The refusal of an unknown name never repeats the name."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.tool.descriptor_schema import Access

from benchhand_core.middleware import findings as codes
from benchhand_core.middleware.descriptors import ToolDescriptor
from benchhand_core.middleware.parse import DEFAULT_BOUNDS, ArgumentBounds, ArgumentsRefused, parse_arguments
from benchhand_core.middleware.step import NO_PROVIDER_RAN, Envelope, JsonObject, Surface
from benchhand_core.record.finding import Finding, Severity

if TYPE_CHECKING:
    from benchhand_core.middleware.chain import BoundTool


@dataclass(frozen=True)
class Dispatched:
    """A call dispatch lets through: its tool and the parsed arguments, which only the validation step sees."""

    tool: BoundTool
    arguments: JsonObject


@dataclass(frozen=True)
class DispatchRefused:
    """A call dispatch refused: its tool, None for an unknown name, and the refusal."""

    tool: BoundTool | None
    envelope: Envelope


def surface_admits(descriptor: ToolDescriptor, surface: Surface) -> bool:
    """Whether ``surface`` may dispatch ``descriptor``: only ``cli`` reaches an admin descriptor (FR-007, FR-064)."""
    return surface is Surface.cli or descriptor.access is not Access.admin


def admin_command(descriptor: ToolDescriptor) -> str:
    """The command line that runs the admin tool ``descriptor``: its ``cli_command`` when it declares one, such as
    ``benchhand <provider> <admin-cmd>`` for ``provider.cli_admin`` (spec 010, FR-051), and otherwise the words of
    its name, such as ``benchhand policy set`` for ``policy.set`` (spec 009, FR-008)."""
    if descriptor.cli_command is not None:
        return descriptor.cli_command
    return "benchhand " + descriptor.name.replace(".", " ")


def dispatch(
    tools: Mapping[str, BoundTool],
    tool_name: str,
    raw_arguments: bytes,
    surface: Surface,
    bounds: ArgumentBounds = DEFAULT_BOUNDS,
) -> Dispatched | DispatchRefused:
    """Dispatch the call of ``tool_name`` on ``raw_arguments`` from ``surface`` among ``tools``, the whole
    registry: the surface check here, not the set of tools, keeps an admin tool off ``mcp`` and ``debug``."""
    tool = tools.get(tool_name)
    if tool is None:
        message = f"No tool of this name is offered on surface {surface}."
        finding = codes.chain_finding(
            codes.DISPATCH_UNKNOWN_TOOL, Severity.error, codes.DISPATCH_SUBJECT, message
        )
        return DispatchRefused(None, _error(finding))
    if not surface_admits(tool.descriptor, surface):
        return DispatchRefused(tool, _admin_refused(tool.descriptor, surface))
    try:
        arguments = parse_arguments(raw_arguments, bounds)
    except ArgumentsRefused as refused:
        finding = codes.chain_finding(refused.code, Severity.error, tool.descriptor.name, refused.message)
        return DispatchRefused(tool, _error(finding))
    return Dispatched(tool, arguments)


def _admin_refused(descriptor: ToolDescriptor, surface: Surface) -> Envelope:
    name = descriptor.name
    message = f"The admin command {name} runs only from the command line, not on surface {surface}."
    finding = codes.chain_finding(codes.DISPATCH_ADMIN_REFUSED, Severity.error, name, message)
    reason = (
        f"Ask the user to run `{admin_command(descriptor)}` from the command line; it is an admin command."
    )
    action = EnvelopeNextAction(tool=name, reason=reason, needs_user=True)
    return _error(finding, action)


def _error(finding: Finding, *actions: EnvelopeNextAction) -> Envelope:
    return Envelope(
        status=EnvelopeStatus.error,
        warm=True,
        warm_reason=NO_PROVIDER_RAN,
        findings=[finding],
        next_actions=list(actions),
    )
