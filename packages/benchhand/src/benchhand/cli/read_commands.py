# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The tables of the read-only subcommands: each command's words and the tool it runs, names only, on each layout
(spec 009, FR-049; design-v8.7 §13, ``cli/``). They hold no code of the edge, so the edge reads which commands bind
a v8 project from them (``edge.V8_COMMANDS``) and ``readonly`` generates the commands from them."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

Words = tuple[str, ...]

READ_ONLY_COMMANDS: Mapping[Words, str | None] = MappingProxyType(
    {
        ("inspect",): "model.inspect",
        ("measure",): "model.measure",
        ("parts", "list"): "version.parts",
        ("parts", "show"): "version.parts",
        ("diff",): "model.diff",
        ("view",): "viewer.compare",
        ("docs",): "docs.get",
        ("standards", "search"): "standards.search",
        ("standards", "show"): "standards.show",
        ("docset", "list"): "docset.list",
        ("docset", "show"): "docset.show",
        ("docset", "unknowns"): "docset.unknowns",
        # STUB(bhn-y6x2): no tool name and no writer yet. The catalogue names none, and FR-051 wants the preview
        # confined to a folder outside the record, which only the real writer can own. The row stays so that the
        # table lists all thirteen commands, but it gives no subcommand until the writer and its tool exist.
        ("docset", "preview"): None,
    }
)
"""The command of each FR-049 read-only adapter, as its words, and the tool it runs: names only. A command whose
tool is ``None`` is unavailable and gives no subcommand. A test checks the table against the catalogue's
``role: read-only-adapter`` entries and the registry (SC-009). These are the commands of a project on the old
layout, one that ``design/`` marks, and of a run outside a project."""

V8_READ_ONLY_COMMANDS: Mapping[Words, str] = MappingProxyType(
    {
        ("diff",): "version.diff",
        ("versions",): "version.list",
        ("machine", "list"): "machine.list",
        ("machine", "show"): "machine.show",
        ("verify",): "version.verify",
    }
)
"""The read-only commands 0.3.0 keeps on a project that ``benchhand.toml`` marks, as ``benchhand mcp`` binds one,
and the MCP tool each runs (design-v8.7 §13, ``cli/``). A run outside a project mounts them too, and each refuses
there with ``cli.project_required``. ``verify`` runs ``version.verify``'s v8 body (M4.7), and ``recovered list`` is a
command of its own (``cli.recovered``)."""

RETIRED_ON_V8: frozenset[Words] = frozenset(
    words for words in READ_ONLY_COMMANDS if words not in V8_READ_ONLY_COMMANDS
)
"""The FR-049 commands 0.3.0 doesn't keep on a v8 project. Each is refused there before any tool runs
(``readonly.retired_refusal``); on the old layout it is the command it was until M5.7 removes that layout."""
