# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``assembly_lint`` save check: the size of the assembly's structure, as warnings (design-v8.7 §2, Assembly
files; M2.7). ``split_suggested`` and ``depth`` ship in M2, each a ``warn``. The groups and the proposed moves are
M6's.

A subassembly or the top level that places more than ``SPLIT_OCCURRENCES`` occurrences directly should be split. A
subassembly that nests deeper than ``[assembly] max_depth`` (32 unless the project sets it) is too deep to read."""

from __future__ import annotations

from collections import Counter

from benchhand_contracts.models.project.assembly_schema import AssemblyFile

from benchhand_core.project.checks.status import WARN, Issue, issue

SPLIT_OCCURRENCES = 40
DEFAULT_MAX_DEPTH = 32
ASSEMBLY_FILE = "assembly.toml"


def assembly_lint_issues(assembly: AssemblyFile, max_depth: int = DEFAULT_MAX_DEPTH) -> list[Issue]:
    """The ``split_suggested`` and ``depth`` warnings of ``assembly``."""
    found: list[Issue] = []
    placed = Counter(each.parent for each in (assembly.occurrence or {}).values())
    for owner, count in sorted(placed.items(), key=lambda item: item[0] or ""):
        if count > SPLIT_OCCURRENCES:
            where = f"subassembly {owner}" if owner else "the top level"
            message = f"{where} places {count} occurrences, more than {SPLIT_OCCURRENCES}: split it"
            found.append(
                issue(WARN, "assembly.split_suggested", ASSEMBLY_FILE, message, subject=owner or "top")
            )
    subs = assembly.subassembly or {}
    for sub_id in sorted(subs):
        depth = _depth(sub_id, {name: each.parent for name, each in subs.items()})
        if depth > max_depth:
            message = f"subassembly {sub_id} nests {depth} levels deep, past {max_depth}"
            found.append(issue(WARN, "assembly.depth", ASSEMBLY_FILE, message, subject=sub_id))
    return found


def _depth(sub_id: str, parents: dict[str, str | None]) -> int:
    """How many subassemblies a chain of ``parent`` holds from ``sub_id`` up. The loader refuses a cycle, but the
    walk stops at one anyway."""
    seen: set[str] = set()
    current: str | None = sub_id
    while current is not None and current in parents and current not in seen:
        seen.add(current)
        current = parents[current]
    return len(seen)
