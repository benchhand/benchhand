# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of tool: the tool registry and the tool descriptors.

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "tool.admin_name_is_mcp": "an admin command's name equals an MCP tool's",
    "tool.body_without_descriptor": "a tool body has no registry entry",
    "tool.contract_unavailable": "a contract that the tool registry names can't be read",
    "tool.entry_without_body": "a registry entry has no tool body",
    "tool.flag_unknown": "a descriptor names a flag that flags.yaml doesn't define",
    "tool.kernel_flag_missing": "a model.* descriptor doesn't carry the flag kernel-tools",
    "tool.key_field_missing": "a descriptor's idempotency key isn't a field of its input contract",
    "tool.name_duplicate": "two descriptors have the same name",
    "tool.not_built": "the tool isn't built yet",
    "tool.payload_missing": "a descriptor names no payload contract",
    "tool.read_class_not_none": "a read tool doesn't have the stage-gate class none",
    "tool.read_destructive": "a read tool is destructive",
    "tool.read_not_idempotent": "a read tool isn't idempotent",
    "tool.read_not_read_only": "a read tool isn't read-only",
    "tool.registry_invalid": "the tool registry is invalid and refuses to load",
    "tool.schema_contract_mismatch": "a bundled schema's header differs from its registry entry",
    "tool.schema_id_fragment": "a bundled schema's $id or file name holds a URI fragment",
    "tool.schema_id_mismatch": "a bundled schema's $id isn't the one its registry entry names",
    "tool.schema_missing": "a bundled schema is missing",
    "tool.schema_outside_package": "a bundled schema lies outside the installed package",
    "tool.schema_unreadable": "a bundled schema can't be read",
    "tool.schema_version_mismatch": "a bundled schema's x-version differs from its registry entry",
    "tool.write_read_only": "a write tool is read-only",
    "chain.audit.failed": "the audit step failed",
    "chain.provenance.failed": "the provenance step failed",
    "chain.result.already_cut": "a tool body returned a result that already carries the cut's marks, so the result is withheld",
    "chain.result.over_bound": "a result is over its size bound, so the fallback result stands",
    "chain.result.cut_failed": "the cut of a result to its size bound failed, so the call ends with an error and no part of the result",
    "chain.provenance.stamp_saved": "the provenance stamp doesn't fit the fallback result, so it stays in the saved result",
}

UNEMITTED: frozenset[str] = frozenset(
    {
        "chain.audit.failed",
        "chain.provenance.failed",
    }
)
