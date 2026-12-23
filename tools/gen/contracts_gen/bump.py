# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Version-bump gate: each published contract against its version at the base branch (bhn-3muc.3).

It fails when a contract's content changed but its ``x-version`` did not, when the bump is lower than the
change needs, when a bump has no entry in the ``x-history`` of the contract's namespace (``versions``), and when
the version went down. The change is classified by :mod:`contracts_gen.breaking`, which holds the one classifier:

- a change that the classifier proves equivalent (a description, the order of a ``required`` list, an
  equivalent ``$ref`` alias) needs a patch bump;
- an additive change, one that rejects nothing the old schema accepted, needs a minor bump;
- a breaking change needs a major bump from 1.0, and a minor bump while the contract is at 0.x
  (semver §4; ADR-0026, cut 13).

A contract that is not on the base is new, and needs a history entry only. A contract that is on the base
and gone from the working tree is a removal: it fails when its version is released, so renaming a released
contract fails too (a removal plus an addition). An unreleased removal takes its generated history page with it,
so it fails unless the contract's page is archived under ``docs/contract/versions/`` with a ``## <version>``
heading for each version the page had at the base (``versions.REMOVED_DIR``). A contract edited in place at
a version that no release tag contains is allowed: that version is still unreleased (``ReleasedVersions``).
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping, Sequence
from enum import IntEnum
from pathlib import Path
from typing import Any

from .breaking import (
    ContractReport,
    GitError,
    compare_contracts,
    contracts_at,
    git_output,
    same_json,
)
from .sources import DOCS_OUT, SCHEMA_SUFFIX, SCHEMAS_OUT, ContractSourceError, load_contracts
from .versions import PAGES_DIR, REMOVED_DIR

RELEASE_TAG_GLOBS = ("v*", "rc/v*")
"""The tags whose contracts count as released: releases and release candidates."""
DEFAULT_BASE_BRANCH = "main"
VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)")
_HEADING = re.compile(r"^## (\S+)$", re.MULTILINE)
"""A version's heading on a history page (``versions.render_history_page``)."""


class BumpGateError(Exception):
    """The gate can't judge: a base or the release tags aren't in the clone."""


class Level(IntEnum):
    """How far a version moved, or how far a change requires it to move."""

    PATCH = 1
    MINOR = 2
    MAJOR = 3


def parse_version(version: Any) -> tuple[int, int, int] | None:
    match = VERSION.fullmatch(version) if isinstance(version, str) else None
    return (int(match[1]), int(match[2]), int(match[3])) if match else None


def bump_level(old: tuple[int, int, int], new: tuple[int, int, int]) -> Level | None:
    """How far ``new`` is above ``old``: ``None`` when it is not above."""
    if new <= old:
        return None
    if new[0] != old[0]:
        return Level.MAJOR
    return Level.MINOR if new[1] != old[1] else Level.PATCH


def required_level(old: dict[str, Any], report: ContractReport) -> Level:
    """The bump that the change reported from ``old`` needs, on ``old``'s version."""
    if report.changes:
        old_version = parse_version(old.get("x-version"))
        return Level.MAJOR if old_version and old_version[0] >= 1 else Level.MINOR
    return Level.PATCH if report.equivalent else Level.MINOR


def lowest_version(old: tuple[int, int, int], level: Level) -> str:
    major, minor, patch = old
    if level is Level.MAJOR:
        return f"{major + 1}.0.0"
    return f"{major}.{minor + 1}.0" if level is Level.MINOR else f"{major}.{minor}.{patch + 1}"


class ReleasedVersions:
    """The versions of a contract at the release tags reachable from HEAD. This class holds the one rule
    for "released": a version is released when some reachable ``v*`` or ``rc/v*`` tag has it."""

    def __init__(self, repo_root: Path) -> None:
        self._repo_root = repo_root
        self._tags: list[str] | None = None

    def contains(self, rel_path: str, version: str) -> bool:
        return any(self._version_at(tag, rel_path) == version for tag in self._reachable_tags())

    def _reachable_tags(self) -> list[str]:
        if self._tags is None:
            listing = git_output(self._repo_root, "tag", "--merged", "HEAD", "--list", *RELEASE_TAG_GLOBS)
            self._tags = listing.split()
        if not self._tags:
            raise BumpGateError(
                "no release tag (v* or rc/v*) is reachable from HEAD, so the gate can't tell whether an "
                "edited version is released; run `git fetch --tags`"
            )
        return self._tags

    def _version_at(self, tag: str, rel_path: str) -> str | None:
        text = git_output(self._repo_root, "show", f"{tag}:{SCHEMAS_OUT}/{rel_path}", check=False)
        return json.loads(text).get("x-version") if text else None


History = Mapping[str, Sequence[str]]
"""The versions of each contract's ``x-history``, keyed by its path (``normalise.Source.history``)."""


def has_history(history: History, rel_path: str, version: str) -> bool:
    """Whether the contract's ``x-history`` has an entry for ``version``."""
    return version in history.get(rel_path, ())


def default_base(repo_root: Path) -> str:
    """The pull request's base branch in CI (``GITHUB_BASE_REF``), otherwise ``origin/main``."""
    base = f"origin/{os.environ.get('GITHUB_BASE_REF') or DEFAULT_BASE_BRANCH}"
    try:
        git_output(repo_root, "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}")
    except GitError as error:
        raise BumpGateError(f"base {base} is not in this clone; run `git fetch origin`") from error
    return base


def check_bumps(repo_root: Path, base: str, history: History) -> list[str]:
    """The problems of the published contracts in the working tree against ``base``, one line each, with the
    contracts' ``history``. The comparison point is the merge base of ``base`` and HEAD, so a branch that is
    behind isn't blamed for what the base gained."""
    point = git_output(repo_root, "merge-base", base, "HEAD").strip()
    old = contracts_at(repo_root, point)
    try:
        new = {contract.rel_path: contract.schema for contract in load_contracts(repo_root / SCHEMAS_OUT)}
    except ContractSourceError as error:
        raise BumpGateError(f"can't read the contracts to compare with {base}: {error}") from error
    reports = {report.rel_path: report for report in compare_contracts(old, new)}
    released = ReleasedVersions(repo_root)
    problems = [
        problem
        for rel_path in sorted(old.keys() - new.keys())
        for problem in _removal_problems(rel_path, old[rel_path], released, (repo_root, point, base))
    ]
    for rel_path, schema in sorted(new.items()):
        if rel_path not in old:
            problems += _history_problem(history, rel_path, schema.get("x-version"))
        else:
            problems += _bump_problems(
                rel_path, old[rel_path], schema, reports[rel_path], (history, released, base)
            )
    return problems


def _removal_problems(
    rel_path: str, old: dict[str, Any], released: ReleasedVersions, where: tuple[Path, str, str]
) -> list[str]:
    repo_root, point, base = where
    version = str(old.get("x-version"))
    if released.contains(rel_path, version):
        return [
            f"{rel_path}: removed since {base}, but its x-version {version} is in a release tag; a released "
            "contract can't be removed or renamed"
        ]
    return _archive_problems(repo_root, point, rel_path, base)


def _archive_problems(repo_root: Path, point: str, rel_path: str, base: str) -> list[str]:
    """The removed contract's history page at ``point`` must have its archive in the working tree, with a heading
    for each version the page had. The page is the generated one, or the hand-written one of the layout before
    x-history (bhn-3y56y), which was at the archive's path."""
    name = rel_path.removesuffix(SCHEMA_SUFFIX)
    archive = f"{REMOVED_DIR}/{name}.md"
    pages = (f"{DOCS_OUT}/{PAGES_DIR}/{name}.md", archive)
    texts = [git_output(repo_root, "show", f"{point}:{page}", check=False) for page in pages]
    versions = set(_HEADING.findall("".join(texts)))
    if not any(texts):
        return []
    path = repo_root / archive
    kept = set(_HEADING.findall(path.read_text(encoding="utf-8"))) if path.is_file() else set()
    missing = sorted(versions - kept)
    if path.is_file() and not missing:
        return []
    detail = f"it lacks the heading of {', '.join(missing)}" if path.is_file() else "it doesn't exist"
    return [
        f"{rel_path}: removed since {base}, which drops its history page; keep the page's notes in {archive}, "
        f"one `## <version>` heading each ({detail})"
    ]


def _bump_problems(
    rel_path: str,
    old: dict[str, Any],
    new: dict[str, Any],
    report: ContractReport,
    context: tuple[History, ReleasedVersions, str],
) -> list[str]:
    history, released, base = context
    changed = not same_json({**old, "x-version": None}, {**new, "x-version": None})
    old_text, new_text = str(old.get("x-version")), str(new.get("x-version"))
    old_version, new_version = parse_version(old_text), parse_version(new_text)
    if old_version is None or new_version is None:
        return [f"{rel_path}: x-version {old_text!r} -> {new_text!r} is not a MAJOR.MINOR.PATCH version"]
    if new_version == old_version:
        if changed and released.contains(rel_path, old_text):
            level = required_level(old, report)
            return [
                f"{rel_path}: changed since {base} but x-version is still {old_text}, which a release "
                f"tag contains; it needs at least a {level.name.lower()} bump, to {lowest_version(old_version, level)}"
            ]
        return []
    actual = bump_level(old_version, new_version)
    required = required_level(old, report) if changed else Level.PATCH
    if actual is None:
        return [f"{rel_path}: x-version went down, {old_text} -> {new_text}; it must rise"]
    problems = []
    if actual < required:
        problems.append(
            f"{rel_path}: x-version {old_text} -> {new_text} is a {actual.name.lower()} bump, but this "
            f"{_describe(report)} change needs at least a {required.name.lower()} bump, "
            f"to {lowest_version(old_version, required)}"
        )
    return problems + _history_problem(history, rel_path, new_text)


def _describe(report: ContractReport) -> str:
    if report.changes:
        return f"breaking ({', '.join(sorted({change.rule for change in report.changes}))})"
    return "equivalent" if report.equivalent else "additive"


def _history_problem(history: History, rel_path: str, version: str | None) -> list[str]:
    if version and has_history(history, rel_path, version):
        return []
    return [
        f'{rel_path}: x-version {version} has no x-history entry; add #{{ version: "{version}", note: ... }} '
        f"first in the x-history of the namespace in contracts/{rel_path.removesuffix(SCHEMA_SUFFIX)}.tsp"
    ]
