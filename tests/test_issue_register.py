# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The migration issue register: its checks, its summary page, and the local sync against the ledger."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from issue_register import cli
from issue_register.cli import REPO_ROOT, run_check, run_sync
from issue_register.register import (
    MAP_FILE,
    PRIVATE_PATTERNS_ENV,
    REGISTER_FILE,
    SCHEMA_FILE,
    RegisterError,
    load_register,
)
from issue_register.sync import (
    SOURCES_FILE,
    SourceHashes,
    load_sources,
    tracked_file,
)


def tool_issue_hashes(text: str) -> dict[str, str]:
    """The snapshot's per-issue hashes of a tool-issue log, as the sync computes them."""
    return SourceHashes([tracked_file("project:log", "issues", text)]).tool_issues


MAP = """\
reference_commit: abc1234
entries:
  - path: skills/cad-x/SKILL.md
    home: flow/guides/
    phase: 2
    status: planned
  - path: skills/cad-x/scripts/build.py
    home: providers/kernel-cadquery/
    phase: 4
    status: planned
"""

REGISTER = """\
reference_commit: abc1234
design_rules:
  - id: RULE-01
    rule: Unknown is never pass.
    sources: [handoff §2]
    benchhand_next: Kept.
issues:
  - id: IR-001
    title: A check passes with no stated limit.
    kind: false-pass
    sources: ['test-project tool-issues #1']
    beads: [benchhand-aaa]
    prototype_status: open
    area: cad-x
    prototype_paths: [skills/cad-x/scripts/build.py]
    disposition: already-covered
    pointer: docs/x.md §One
    benchhand_next: {action: Covered by the evidence service., phase: 2}
    acceptance: A test where the check is unknown.
  - id: IR-002
    title: The owner must choose a default.
    kind: decision
    sources: [findings 1.2]
    prototype_status: open
    area: cad-x
    disposition: decide
    recommendation: Take the stricter default.
    benchhand_next: {action: Waiting on the owner; see IR-001., phase: null}
    acceptance: An owner decision.
    needs_recheck: true
bead_dispositions:
  - {bead_id: benchhand-bbb, area: cad-x, disposition: not-applicable, reason: Prototype process.}
ledger_snapshot:
  date: '2026-11-27'
  statuses: {benchhand-aaa: open, benchhand-bbb: closed}
  tool_issue_hashes: {'1': 0123456789abcdef}
"""

LOG = """\
# Tool issues

## 1 (open, 2026-11-26): a check passes with no limit
Private text that must never reach the register.

## 2 (open, 2026-11-27): a second issue
More private text.
"""

BRIEF = """\
# Brief: private title

1. **A first item.** Private text.
   - a private sub-point.

4b. **A lettered item.** Private text.

    An indented private paragraph of item 4b.

Out of scope: a private paragraph outside every item.

## Deliverable
- a private list outside every item.
"""

BRIEF_ITEM = "test-project brief architect-prompt-tool-issues item"

NOTES = """\
Text above every heading.

# Private study

## Results
A private result.

```
# not a heading
```

## Results
A second private section with the same title.
"""

SOURCES = """\
sources:
  - {root: project, glob: lead/tool-issues.md, split: issues, what: the log}
  - {root: project, glob: lead/architect-prompt-tool-issues.md, split: items, what: the brief}
  - {root: project, glob: lead/*.md, split: headings, what: the lead's notes}
  - {root: project, glob: study-*/*.md, split: headings, what: a study}
  - {root: challenge, glob: handoff.md, split: headings, what: the handoff}
  - {root: challenge, glob: owner-direction-*.md, split: headings, what: directions, optional: true}
"""


def _repo(tmp_path: Path, register: str = REGISTER) -> Path:
    files = {
        "release.toml": 'reference_commit = "abc1234"\n',
        MAP_FILE: MAP,
        REGISTER_FILE: register,
        SOURCES_FILE: SOURCES,
        "docs/x.md": "# One\n",
    }
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    (tmp_path / SCHEMA_FILE).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(REPO_ROOT / SCHEMA_FILE, tmp_path / SCHEMA_FILE)
    return tmp_path


def _problems(tmp_path: Path, register: str) -> str:
    with pytest.raises(RegisterError) as raised:
        load_register(_repo(tmp_path, register))
    return "\n".join(raised.value.problems)


def test_the_committed_register_is_valid_and_its_summary_is_current() -> None:
    assert "beads referenced once each" in run_check(REPO_ROOT, write=False)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [("[skills/cad-x/scripts/build.py]", "[skills/cad-x/scripts/gone.py]", "gone.py is not in")],
)
def test_a_broken_cross_reference_is_reported(tmp_path: Path, old: str, new: str, message: str) -> None:
    assert old in REGISTER
    assert message in _problems(tmp_path, REGISTER.replace(old, new, 1))


@pytest.fixture(autouse=True)
def _no_local_private_patterns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(PRIVATE_PATTERNS_ENV, raising=False)


# Built from parts so that the repository holds no literal home-directory path.
@pytest.mark.parametrize("token", ["/".join(["", home, "someone", "project"]) for home in ("Users", "home")])
def test_a_home_directory_path_is_refused_with_no_local_patterns(tmp_path: Path, token: str) -> None:
    register = REGISTER.replace("Prototype process.", f"Prototype process near {token}.")
    assert "line 32: matches the private pattern" in _problems(tmp_path, register)


def test_the_committed_source_list_is_valid_and_relative() -> None:
    sources = load_sources(REPO_ROOT / SOURCES_FILE)
    assert {source.root for source in sources} == {"project", "challenge"}
    assert [source.split for source in sources].count("issues") == 1
    assert "/Users/" not in (REPO_ROOT / SOURCES_FILE).read_text(encoding="utf-8")


FIRST_ISSUE = LOG.split("## 2")[0]
LEDGER = {"benchhand-aaa": "open", "benchhand-bbb": "closed"}
CITES_THE_BRIEF = f"sources: ['test-project tool-issues #1', '{BRIEF_ITEM} 1', '{BRIEF_ITEM} 4b']"


def _sources(tmp_path: Path) -> tuple[Path, dict[str, Path]]:
    """A repository whose snapshot predates source tracking, and the two roots with every tracked file."""
    root = _repo(
        tmp_path / "repo", REGISTER.replace("sources: ['test-project tool-issues #1']", CITES_THE_BRIEF)
    )
    roots = {"project": tmp_path / "project", "challenge": tmp_path / "challenge"}
    files = {
        roots["project"] / "lead" / "tool-issues.md": FIRST_ISSUE,
        roots["project"] / "lead" / "architect-prompt-tool-issues.md": BRIEF,
        roots["project"] / "scratch" / "unit-output.md": "Project work, not tracked.\n",
        roots["project"] / "study-a" / "notes.md": NOTES,
        roots["challenge"] / "handoff.md": "# Handoff\n\n## 1 Private section\nPrivate text.\n",
    }
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    tool_issue = tool_issue_hashes(FIRST_ISSUE)["1"]
    register = (root / REGISTER_FILE).read_text(encoding="utf-8").replace("0123456789abcdef", tool_issue)
    (root / REGISTER_FILE).write_text(register, encoding="utf-8")
    return root, roots


def _sync(
    monkeypatch: pytest.MonkeyPatch,
    where: tuple[Path, dict[str, Path]],
    ledger: dict[str, str],
    mode: str = "report",
) -> int:
    monkeypatch.setattr(cli, "read_ledger", lambda _directory: ledger)
    root, roots = where
    return run_sync(root, Path("/nonexistent-ledger"), roots, root / SOURCES_FILE, mode)


def _in_sync(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[Path, dict[str, Path]]:
    """The repository and roots of `_sources`, with the snapshot brought up to date."""
    where = _sources(tmp_path)
    assert _sync(monkeypatch, where, LEDGER, "acknowledge") == 0
    return where


def test_sync_exits_non_zero_while_anything_needs_triage(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    where = _in_sync(monkeypatch, tmp_path)
    before = (where[0] / REGISTER_FILE).read_text(encoding="utf-8")
    assert _sync(monkeypatch, where, {**LEDGER, "benchhand-ccc": "open"}) == 1
    assert (where[0] / REGISTER_FILE).read_text(encoding="utf-8") == before
    assert _sync(monkeypatch, where, LEDGER) == 0
