# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Breaking-change check: each published contract against its version at the last release tag.

It compares the published schemas (``SCHEMAS_OUT``), which have the same paths before and after the move to
TypeSpec, rather than the sources under contracts/.

The rules are documented in docs/contract/versioning.md. A change is breaking when an instance that
the old schema accepted can be rejected by the new one, or when a published definition disappears.
Such a change needs a higher major ``x-version`` at 1.0 and above. On a 0.x version, a higher minor
``x-version`` announces it (semver §4; ADR-0026, cut 13).

The check is conservative: it accepts only changes it can show to be widenings. Any other change to a
validation keyword is reported as ``unproven-change``.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from .breaking_alias import _equivalent
from .breaking_model import BreakingChange, ContractReport, GitError, Scope
from .breaking_rules import RULES, _compare_contract, compare
from .breaking_schema import _semantic, same_json
from .breaking_strict import disjoint_branches, strict_definitions
from .sources import SCHEMA_SUFFIX, SCHEMAS_OUT, load_contracts

RELEASE_TAG_PATTERN = "v[0-9]*"

__all__ = [
    "RELEASE_TAG_PATTERN",
    "RULES",
    "BreakingChange",
    "ContractReport",
    "GitError",
    "Scope",
    "check_against",
    "compare",
    "compare_contracts",
    "contracts_at",
    "disjoint_branches",
    "git_output",
    "last_release_tag",
    "same_json",
    "strict_definitions",
]


def last_release_tag(repo_root: Path) -> str | None:
    """The nearest ``v*`` tag reachable from HEAD, or ``None`` when there is none."""
    git_output(repo_root, "rev-parse", "--verify", "HEAD")  # not a repository is an error, not "no tag"
    result = git_output(
        repo_root, "describe", "--tags", "--abbrev=0", f"--match={RELEASE_TAG_PATTERN}", check=False
    )
    return result.strip() or None


def check_against(repo_root: Path, base: str) -> list[ContractReport]:
    """Compare the published contracts in the working tree with those at git revision ``base``."""
    new = {contract.rel_path: contract.schema for contract in load_contracts(repo_root / SCHEMAS_OUT)}
    return compare_contracts(contracts_at(repo_root, base), new)


def compare_contracts(old: dict[str, Any], new: dict[str, Any]) -> list[ContractReport]:
    """A report for each old contract, keyed by path below contracts/, against the new contracts."""
    strict = strict_definitions(new)
    reports = []
    for rel_path in sorted(old):
        old_schema, new_schema = old[rel_path], new.get(rel_path)
        if new_schema is None:
            change = BreakingChange("", "schema-removed", f"{rel_path} was removed")
            reports.append(ContractReport(rel_path, old_schema.get("x-version"), None, (change,)))
            continue
        scope = Scope(new, rel_path, old)
        changes = tuple(_compare_contract(old_schema, new_schema, strict.get(rel_path, set()), scope))
        equivalent = not changes and _equivalent(_semantic(old_schema), _semantic(new_schema), scope)
        reports.append(
            ContractReport(
                rel_path, old_schema.get("x-version"), new_schema.get("x-version"), changes, equivalent
            )
        )
    return reports


def contracts_at(repo_root: Path, revision: str) -> dict[str, dict[str, Any]]:
    listing = git_output(repo_root, "ls-tree", "-r", "--name-only", revision, "--", f"{SCHEMAS_OUT}/")
    contracts = {}
    for path in listing.splitlines():
        if path.endswith(SCHEMA_SUFFIX):
            rel_path = path.removeprefix(f"{SCHEMAS_OUT}/")
            contracts[rel_path] = json.loads(git_output(repo_root, "show", f"{revision}:{path}"))
    return contracts


def git_output(repo_root: Path, *args: str, check: bool = True) -> str:
    result = subprocess.run(["git", *args], cwd=repo_root, capture_output=True, text=True, check=False)
    if check and result.returncode != 0:
        raise GitError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout if result.returncode == 0 else ""
