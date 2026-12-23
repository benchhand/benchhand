# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The contracts' version history (bhn-nmbtp): ``@extension("x-history", #[...])`` on each contract's namespace,
and the pages generated from it.

Each entry is ``#{ version: "1.2.0", note: <a triple-quoted string> }``, newest first, and the newest is the contract's
``x-version``. The note is markdown, with its links relative to the generated page,
``docs/contract/generated/versions/<area>/<contract>.md``. The emitter writes no namespace extension, so the history
never reaches a published schema; the normaliser takes it from the TypeSpec source (``normalise.Source``). The
index, ``docs/contract/generated/versions.md``, lists every contract, and the hand-written page of a contract that
is no longer published, which has no ``.tsp`` to carry its history (``docs/contract/versions/<area>/<contract>.md``).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

from .history import HISTORY_KEY, HistoryEntry
from .sources import GENERATED_NOTICE, REPO_ROOT, SCHEMA_SUFFIX, Contract

REMOVED_DIR = "docs/contract/versions"
"""The pages of the contracts that are no longer published."""
INDEX_NAME = "versions.md"
PAGES_DIR = "versions"
"""The generated pages, below docs/contract/generated/."""


def render_history_page(name: str, entries: Sequence[HistoryEntry]) -> str:
    lines = [
        f"# `{name}` version history",
        "",
        f"{GENERATED_NOTICE} Source: the `{HISTORY_KEY}` of the contract's namespace in `contracts/{name}.tsp`.",
    ]
    for entry in entries:
        lines += ["", f"## {entry.version}", "", entry.note.strip("\n")]
    return "\n".join(lines) + "\n"


def removed_pages(removed_dir: Path) -> dict[str, Path]:
    """The page of each contract that is no longer published, by contract name."""
    if not removed_dir.is_dir():
        return {}
    return {
        page.relative_to(removed_dir).with_suffix("").as_posix(): page
        for page in sorted(removed_dir.glob("*/*.md"))
    }


def render_versions_index(
    contracts: list[Contract], history: Mapping[str, Sequence[HistoryEntry]], removed_dir: Path
) -> str:
    published = {contract.rel_path.removesuffix(SCHEMA_SUFFIX): contract for contract in contracts}
    removed = {name: page for name, page in removed_pages(removed_dir).items() if name not in published}
    lines = [
        "# Version history",
        "",
        f"{GENERATED_NOTICE} Source: each contract's `{HISTORY_KEY}`, and the pages under `{REMOVED_DIR}/` of the "
        "contracts that are no longer published. [Versioning](../versioning.md#version-history) says how a change "
        "records its version.",
        "",
        "| Contract | Version | History |",
        "|---|---|---|",
    ]
    for name in sorted(published.keys() | removed.keys()):
        contract = published.get(name)
        if contract is None:
            lines.append(f"| `{name}` | not published | [{name}](../versions/{name}.md) |")
            continue
        has_page = bool(history.get(contract.rel_path))
        page = f"[{name}]({PAGES_DIR}/{name}.md)" if has_page else "none"
        lines.append(f"| `{name}` | `{contract.schema.get('x-version')}` | {page} |")
    return "\n".join(lines) + "\n"


def write_versions(
    contracts: list[Contract],
    history: Mapping[str, Sequence[HistoryEntry]],
    out_dir: Path,
    removed_dir: Path = REPO_ROOT / REMOVED_DIR,
) -> None:
    """Write the index and one page per contract with a history into ``out_dir``."""
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / INDEX_NAME).write_text(
        render_versions_index(contracts, history, removed_dir), encoding="utf-8"
    )
    for contract in contracts:
        entries = history.get(contract.rel_path)
        if not entries:
            continue
        name = contract.rel_path.removesuffix(SCHEMA_SUFFIX)
        page = out_dir / PAGES_DIR / f"{name}.md"
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(render_history_page(name, entries), encoding="utf-8")
