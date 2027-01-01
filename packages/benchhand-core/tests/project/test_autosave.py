# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The autosaver on real git (design-v8.7 §5 Open and Write plans; M5.1, bead bhn-dvcjf.1).

Each case runs the real :class:`~benchhand_core.project.autosave.Autosaver` thread with a short interval and
reads each pass's outcome from a queue. The queue waits are liveness bounds on a pass, never timing
assertions."""

from __future__ import annotations

import queue
import threading
import time
from pathlib import Path

import pytest
from benchhand_contracts import Finding
from benchhand_core.project.autosave import Autosaver
from benchhand_core.project.drafts import Drafted, take_draft
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.plan import Replayed, replay
from git_support import git, plain_git, refs, repository

from .plan_support import killed_at, site_at, two_paths

__all__ = ["plain_git"]  # the autouse fixture, imported so pytest finds it

_PASS_WAIT_SECONDS = 20.0


def _drafts(folder: Path, project_id: str) -> list[str]:
    prefix = f"refs/benchhand/{project_id}/drafts/"
    return [line for line in refs(folder) if line.startswith(prefix)]


def _ended(autosaver: Autosaver) -> bool:
    """Whether the autosaver's passes end within the liveness bound; the pass that reported may still be
    returning."""
    deadline = time.monotonic() + _PASS_WAIT_SECONDS
    while autosaver.running and time.monotonic() < deadline:
        time.sleep(0.001)
    return not autosaver.running


def _next(outcomes: queue.Queue[Drafted | Finding]) -> Drafted | Finding:
    return outcomes.get(timeout=_PASS_WAIT_SECONDS)


def test_the_autosaver_waits_while_an_intent_exists(tmp_path: Path) -> None:
    """Three passes over an interrupted restore each give ``write.interrupted`` and write no draft. The source
    changes while the intent still blocks every pass; once the plan is aborted, a pass drafts it, once."""
    fixture = two_paths(tmp_path)
    killed_at(fixture, "intent.created")
    opened = open_project(fixture.folder)
    assert isinstance(opened, Opened), opened
    site = site_at(fixture.folder)
    outcomes: queue.Queue[Drafted | Finding] = queue.Queue()
    autosaver = Autosaver(opened, interval=0.001, on_pass=outcomes.put)
    autosaver.start()
    try:
        waiting = [_next(outcomes) for _ in range(3)]
        drafts_while_waiting = _drafts(fixture.folder, opened.project_id)
        (fixture.folder / "lib").mkdir()
        (fixture.folder / "lib" / "util.py").write_bytes(b"VALUE = 1\n")
        aborted = replay(site, "abort")
        assert isinstance(aborted, Replayed), aborted
        assert aborted.finished
        # Passes that ran before the abort, queued or still being reported, then the first pass after it.
        after = [_next(outcomes) for _ in range(outcomes.qsize() + 2)]
    finally:
        autosaver.stop()
    assert [outcome.code for outcome in waiting if isinstance(outcome, Finding)] == ["write.interrupted"] * 3
    assert drafts_while_waiting == []
    drafted = [outcome for outcome in after if isinstance(outcome, Drafted) and outcome.draft is not None]
    assert len(drafted) == 1, after
    (draft,) = _drafts(fixture.folder, opened.project_id)
    assert draft.split()[1] == str(drafted[0].draft)
    assert site.store.repo.references[site.state.ref("head")].target == drafted[0].draft


def test_a_stale_open_drafts_nothing_and_ends_the_passes(tmp_path: Path) -> None:
    """Linked worktree A is opened and drafted, then moved, and worktree B is added at A's old folder, opened and
    edited. A pass with A's original open refuses: neither head nor either worktree's drafts change, and the
    passes end."""
    primary = repository(tmp_path / "project")
    assert isinstance(open_project(primary, init=True), Opened)
    git(primary, "add", "-A")
    git(primary, "commit", "-q", "-m", "project")
    folder = tmp_path / "a"
    git(primary, "worktree", "add", "-q", "--detach", str(folder))
    opened = open_project(folder)
    assert isinstance(opened, Opened), opened
    (folder / "spec.md").write_bytes(b"# A\n")
    drafted = take_draft(opened)
    assert isinstance(drafted, Drafted) and drafted.draft is not None, drafted
    git(primary, "worktree", "move", str(folder), str(tmp_path / "a-moved"))
    git(primary, "worktree", "add", "-q", "--detach", str(folder))
    other = open_project(folder)
    assert isinstance(other, Opened), other
    assert other.worktree_id != opened.worktree_id
    (folder / "spec.md").write_bytes(b"# B, not A\n")
    before = refs(primary)

    outcomes: queue.Queue[Drafted | Finding] = queue.Queue()
    autosaver = Autosaver(opened, interval=0.001, on_pass=outcomes.put)
    autosaver.start()
    try:
        outcome = _next(outcomes)
        ended = _ended(autosaver)
        passes_after = outcomes.qsize()
    finally:
        autosaver.stop()

    assert isinstance(outcome, Finding) and outcome.code == "project.stale_open", outcome
    assert ended  # the passes ended on their own, before stop()
    assert passes_after == 0
    assert refs(primary) == before


def test_stop_raises_what_on_pass_raised(tmp_path: Path) -> None:
    folder = repository(tmp_path / "project")
    opened = open_project(folder, init=True)
    assert isinstance(opened, Opened), opened
    reported = threading.Event()

    def fail(_: Drafted | Finding) -> None:
        reported.set()
        raise RuntimeError("the caller's handler failed")

    autosaver = Autosaver(opened, interval=0.001, on_pass=fail)
    autosaver.start()
    assert reported.wait(_PASS_WAIT_SECONDS)
    with pytest.raises(RuntimeError, match="the caller's handler failed"):
        autosaver.stop()
    assert not autosaver.running


def test_on_failed_is_told_at_once_of_what_ended_the_thread(tmp_path: Path) -> None:
    """A caller that doesn't call ``stop`` for a while still learns that the passes ended, and what ended them; an
    ``on_failed`` that raises changes nothing, and ``stop`` still raises the failure."""
    folder = repository(tmp_path / "project")
    opened = open_project(folder, init=True)
    assert isinstance(opened, Opened), opened
    told: queue.Queue[BaseException] = queue.Queue()

    def fail(_: Drafted | Finding) -> None:
        raise RuntimeError("the caller's handler failed")

    def on_failed(failure: BaseException) -> None:
        told.put(failure)
        raise ValueError("a failing report")

    autosaver = Autosaver(opened, interval=0.001, on_pass=fail, on_failed=on_failed)
    autosaver.start()
    failure = told.get(timeout=_PASS_WAIT_SECONDS)
    with pytest.raises(RuntimeError, match="the caller's handler failed") as raised:
        autosaver.stop()

    assert raised.value is failure
