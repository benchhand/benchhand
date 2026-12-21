# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provenance step (spec 011, FR-048 to FR-052, FR-065, FR-066; research R10): the stamp on every result.

On the way out the step builds the stamp from its own allowlist and puts it in the envelope's ``provenance`` part,
on every envelope, refusals and errors included. The stamp names the tool, or for an unknown tool name only the
sha256 of that name (FR-049); the benchhand version; the tool's input and payload contracts as the registry names
them; the arguments digest when validation passed; each input the body read through ``CallState.report.open_input``
or the edge read before the call and reported through ``CallState.report.pre_read_input``, sorted by root and path; each state-database row the body relied on and reported through ``CallState.report.state_row``, which is no file, sorted by table and key and left out when there is none; each provider the body reported, sorted by name; and ``cached``. It holds no time and no
call id, so equal calls give equal stamps (FR-050).

A provider is stamped with the name and version its host registered, never with what the provider replied
(FR-066), and with the code digest and the runtime report its process sent, which the host keeps per process
(spec 010, FR-029; spec 015, FR-033). An input or a provider field that fails its contract pattern or length is
left out with the warning ``chain.provenance.field_invalid``; the finding names the field, never its value. A field the stamp can't
go without, such as the benchhand version, makes the step fail, and the chain then gives the envelope the warning
``chain.provenance.not_stamped`` in place of the stamp (FR-034, FR-048).

The step also places in the envelope the ``chain.provenance.input_outside_roots`` finding of each input that
``open_input`` refused, since a refused input has no digest to stamp (FR-065)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from benchhand_contracts import ProvenanceStamp, ProviderManifest, violations
from benchhand_contracts.models.common.runtime_schema import RuntimeReport
from benchhand_contracts.models.tool.provenance_schema import ProvenanceProvider
from benchhand_contracts.provenance import PROVENANCE_SCHEMA_ID

from benchhand_core.middleware import findings as codes
from benchhand_core.middleware.digest import arguments_digest, canonical_json
from benchhand_core.middleware.step import INPUT_DEF, CacheOutcome, CallState, Envelope, JsonObject
from benchhand_core.record.finding import Finding, Severity

if TYPE_CHECKING:
    from benchhand_core.middleware.registry import ToolSchemas

PROVIDER_DEF = f"{PROVENANCE_SCHEMA_ID}#/$defs/ProvenanceProvider"
STATE_ROW_DEF = f"{PROVENANCE_SCHEMA_ID}#/$defs/ProvenanceStateRow"
PROVIDER_OPTIONAL = frozenset(
    info.alias or name for name, info in ProvenanceProvider.model_fields.items() if not info.is_required()
)
"""The provider fields the contract lets the stamp leave out on their own, read from the generated model; any
other field that fails leaves out the provider."""


@dataclass(frozen=True)
class RegisteredProvider:
    """A provider as its host knows it for the process a call used: the name and version from the manifest the
    host registered, the code digest that process's runtime reported, or None (spec 010, FR-029 and FR-066), and
    the runtime report that process sent, or None (spec 015, FR-033). In-process only: it crosses no boundary, and
    the stamp takes its fields through the contract's own provider rules."""

    name: str
    version: str
    code_sha256: str | None = None
    runtime: RuntimeReport | None = None

    @classmethod
    def from_manifest(
        cls,
        manifest: ProviderManifest,
        code_sha256: str | None = None,
        runtime: RuntimeReport | None = None,
    ) -> RegisteredProvider:
        """The provider as the host registered ``manifest``: its name and version and nothing else of the
        manifest, with the code digest and the runtime report the provider's process sent, if any (FR-066). No
        other manifest field, such as its summary, command or environment, reaches the stamp."""
        return cls(
            name=str(manifest.name), version=str(manifest.version), code_sha256=code_sha256, runtime=runtime
        )


class ProviderHost(Protocol):
    """The port to spec 010's host: what it keeps about the provider named ``name`` for the process the call
    ``call_id`` used, or None when it registered no such provider. It gets the call's id and the name only, never
    the call's state. The step asks once per call, at the stamp, so a provider restarted since an earlier call is
    stamped with its new process's digest (spec 010, FR-029)."""

    def provider_use(self, call_id: str, name: str) -> RegisteredProvider | None: ...


class NoProviderHost:
    """STUB(bhn-funs): the host's per-call provider report lands with spec 010's residency work. Until then no
    provider is registered, so the Phase 2 provider list is empty (research R10)."""

    def provider_use(self, call_id: str, name: str) -> RegisteredProvider | None:
        return None


class ProvenanceStep:
    """The chain's provenance step, over each tool's contracts by name and the port to the provider host."""

    def __init__(self, schemas: Mapping[str, ToolSchemas], host: ProviderHost | None = None) -> None:
        self._contracts = {name: _contracts_wire(tool) for name, tool in schemas.items()}
        self._host: ProviderHost = host or NoProviderHost()

    def inbound(self, call: CallState) -> Envelope | None:
        return None  # the stamp is built on the way out, from what the call reported

    def outbound(self, call: CallState) -> None:
        if call.envelope is None or call.cache_outcome is CacheOutcome.hit:
            return  # a cache answer keeps the miss's stamp, marked cached by the cache step (FR-050)
        if call.report.unstampable is not None:
            call.envelope = without_stamp(call.envelope)
            place_refusals(call)
            message = f"The result carries no provenance stamp: {call.report.unstampable}."
            call.add_finding(
                codes.chain_finding(
                    codes.PROVENANCE_NOT_STAMPED, Severity.warning, codes.PROVENANCE_SUBJECT, message
                )
            )
            return
        stamp = self.stamp(call)
        call.envelope = call.envelope.model_copy(update={"provenance": stamp.root})
        place_refusals(call)

    def commit(self, call: CallState) -> None:
        return None

    def stamp(self, call: CallState) -> ProvenanceStamp:
        """The stamp of ``call``. Each field it leaves out adds a ``chain.provenance.field_invalid`` warning to
        the call. Raises ``ContractRefusal`` when the stamp breaks its contract without a field it can't leave
        out."""
        wire: JsonObject = {
            "benchhand_version": call.context.benchhand_version,
            "inputs": self._inputs(call),
            "providers": self._providers_of(call),
            # A cache hit keeps its stored stamp, marked by the cache step, and is never built here (FR-050).
            "cached": False,
        }
        wire.update(self._tool_fields(call))
        if rows := _state_rows(call):
            wire["state_rows"] = rows  # left out when the call reported no row, so such a stamp is unchanged
        return ProvenanceStamp.model_validate(wire)

    def _tool_fields(self, call: CallState) -> JsonObject:
        descriptor = call.descriptor
        if descriptor is None:
            return {"unknown_tool": True}
        fields: JsonObject = {"tool": descriptor.name}
        contracts = self._contracts.get(descriptor.name)
        if contracts is not None:
            fields["contracts"] = _copied(contracts)
        if call.arguments is not None:
            fields["arguments_sha256"] = arguments_digest(call.arguments, descriptor.idempotency_key)
        return fields

    def _inputs(self, call: CallState) -> list[JsonObject]:
        stamped: dict[tuple[str, str, str], JsonObject] = {}
        for reported in call.report.inputs:
            wire: JsonObject = {"path": reported.path, "sha256": reported.sha256}
            if reported.root is not None:
                wire["root"] = reported.root.value
            failed = _failed_fields(INPUT_DEF, wire)
            if failed:
                call.add_finding(_left_out(f"an input file whose {failed} breaks its contract"))
                continue
            stamped[(wire.get("root", ""), reported.path, reported.sha256)] = wire
        return [stamped[key] for key in sorted(stamped)]

    def _providers_of(self, call: CallState) -> list[JsonObject]:
        stamped: dict[str, JsonObject] = {}
        for name in dict.fromkeys(call.report.providers):
            registered = self._host.provider_use(call.context.call_id, name)
            if registered is None:
                call.add_finding(_left_out("a provider its host did not register"))
                continue
            wire = _provider_wire(call, registered)
            if wire is not None:
                stamped[registered.name] = wire
        return [stamped[name] for name in sorted(stamped)]


def _state_rows(call: CallState) -> list[JsonObject]:
    """The stamp's entry for each state-database row the call reported, once each, sorted by table, then by the
    RFC 8785 canonical JSON of its key; a row whose fields break the contract is left out with a warning."""
    stamped: dict[tuple[str, bytes, str], JsonObject] = {}
    for reported in call.report.state_rows:
        key: JsonObject = dict(reported.key)
        wire: JsonObject = {"table": reported.table, "key": key, "sha256": reported.sha256}
        failed = _failed_fields(STATE_ROW_DEF, wire)
        if failed:
            call.add_finding(_left_out(f"a state row whose {failed} breaks its contract"))
            continue
        stamped[(reported.table, canonical_json(key), reported.sha256)] = wire
    return [stamped[key] for key in sorted(stamped)]


def _provider_wire(call: CallState, registered: RegisteredProvider) -> JsonObject | None:
    """The stamp's entry for ``registered``, less an optional field that fails its rule; None, with a warning,
    when a field the entry can't go without fails. The entry is a copy of the host's answer, never the answer."""
    wire: JsonObject = {"name": str(registered.name), "version": str(registered.version)}
    if registered.code_sha256 is not None:
        wire["code_sha256"] = str(registered.code_sha256)
    if registered.runtime is not None:
        wire["runtime"] = registered.runtime.model_dump(mode="json", by_alias=True)
    failed = _failed_set(PROVIDER_DEF, wire)
    if not failed:
        return wire
    if failed <= PROVIDER_OPTIONAL:
        call.add_finding(_left_out(f"a provider's {_named(failed)}, which breaks its contract"))
        return {key: value for key, value in wire.items() if key not in failed}
    call.add_finding(_left_out(f"a provider whose {_named(failed)} breaks its contract"))
    return None


def _failed_set(schema_id: str, wire: JsonObject) -> set[str]:
    """The top-level fields of ``wire`` that ``schema_id`` refuses; ``""`` for a refusal of the whole object."""
    return {_field_of(violation.pointer) for violation in violations(schema_id, wire)}


def _failed_fields(schema_id: str, wire: JsonObject) -> str:
    """The fields ``schema_id`` refuses, named for a message, or ``""`` when it accepts ``wire``."""
    failed = _failed_set(schema_id, wire)
    return _named(failed) if failed else ""


def _field_of(pointer: str) -> str:
    return pointer.lstrip("/").split("/", 1)[0]


def _named(fields: set[str]) -> str:
    """The contract names of ``fields``, never a value; the object itself when no field is named."""
    return " and ".join(sorted(field or "entry" for field in fields))


def _left_out(what: str) -> Finding:
    message = f"The provenance stamp leaves out {what}."
    return codes.chain_finding(
        codes.PROVENANCE_FIELD_INVALID, Severity.warning, codes.PROVENANCE_SUBJECT, message
    )


def _contracts_wire(schemas: ToolSchemas) -> JsonObject:
    return {
        "input": schemas.input.model_dump(mode="json", by_alias=True, exclude_none=True),
        "payload": schemas.payload.model_dump(mode="json", by_alias=True, exclude_none=True),
    }


def _copied(value: JsonObject) -> JsonObject:
    return {key: dict(item) for key, item in value.items()}


def place_refusals(call: CallState) -> None:
    """Add the ``chain.provenance.input_outside_roots`` finding of each refused input, whether or not a stamp was
    built (FR-065)."""
    for refusal in call.report.refusals:
        call.add_finding(refusal)


def without_stamp(envelope: Envelope) -> Envelope:
    """A copy of ``envelope`` with no ``provenance`` part, for a call whose provenance step failed: the warning
    stands in place of the stamp, so no stamp the step didn't build stays (FR-048)."""
    copied = envelope.model_copy(update={"provenance": None})
    copied.__pydantic_fields_set__.discard("provenance")
    return copied
