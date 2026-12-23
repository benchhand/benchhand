# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The index of the contracts' version history, docs/contract/generated/versions.md (bhn-3y56y).

Each contract's history is a hand-written page, ``docs/contract/versions/<area>/<contract>.md``, and a change adds
its note as a file of its own in ``docs/contract/versions/<area>/<contract>/``, so two changes to one contract
touch no common line. The index lists every published contract with its version, its page and its notes, and the
page of a contract that is no longer published.
"""

from __future__ import annotations

from pathlib import Path

from .sources import GENERATED_NOTICE, REPO_ROOT, SCHEMA_SUFFIX, Contract

VERSIONS_DIR = "docs/contract/versions"
INDEX_NAME = "versions.md"
_UP = "../versions"
"""The history pages, relative to the index in docs/contract/generated/."""


def history_pages(versions_dir: Path) -> list[Path]:
    """Every page of ``versions_dir``, sorted: the contracts' pages, their notes and the changes across contracts."""
    return sorted(versions_dir.rglob("*.md")) if versions_dir.is_dir() else []


def render_versions_index(contracts: list[Contract], versions_dir: Path) -> str:
    published = {contract.rel_path.removesuffix(SCHEMA_SUFFIX): contract for contract in contracts}
    paged = {
        str(page.relative_to(versions_dir).with_suffix(""))
        for page in history_pages(versions_dir)
        if len(page.relative_to(versions_dir).parts) == 2
    }
    lines = [
        "# Version history",
        "",
        f"{GENERATED_NOTICE} Source: the published schemas and the pages under "
        f"[`{VERSIONS_DIR}/`]({_UP}/). [Versioning](../versioning.md#version-history) says how a change records "
        "its version.",
        "",
        "| Contract | Version | History | Notes |",
        "|---|---|---|---|",
    ]
    for name in sorted(published.keys() | paged):
        contract = published.get(name)
        version = f"`{contract.schema.get('x-version')}`" if contract else "not published"
        page = f"[{name}]({_UP}/{name}.md)" if name in paged else "none"
        notes = ", ".join(
            f"[{note.stem}]({_UP}/{name}/{note.name})" for note in sorted((versions_dir / name).glob("*.md"))
        )
        lines.append(f"| `{name}` | {version} | {page} | {notes or 'none'} |")
    lines += [
        "",
        f"Changes that moved many contracts at once: [across contracts]({_UP}/across-contracts.md).",
        "",
    ]
    return "\n".join(lines)


def write_versions_index(
    contracts: list[Contract], out_dir: Path, versions_dir: Path = REPO_ROOT / VERSIONS_DIR
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / INDEX_NAME).write_text(render_versions_index(contracts, versions_dir), encoding="utf-8")
