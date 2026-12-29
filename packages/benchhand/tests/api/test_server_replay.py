# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``write.replay`` over ``benchhand mcp``, as an agent calls it (design-v8.7 §5 Write plans; bead bhn-y0fx9; the
owner's decision of 2026-12-24 that an agent may replay an interrupted write plan in either direction).

Each test interrupts a restore's plan over ``part.toml`` with ``SIGKILL`` at a pause point (``replay_support``),
then starts the server in that project folder as an ordinary agent session does (``test_server_stdio.Client``),
opens the project and calls the tool through stdio. The direction is always given: the contract has no default."""

from __future__ import annotations

import errno
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand.cli import main
from benchhand.cli.edge import build_edge
from benchhand_core.middleware.findings import VALIDATION_ARGUMENT_INVALID as ARGUMENT_INVALID
from benchhand_core.project import refs
from benchhand_core.project.named_save import Saved, SaveRequest, save_version
from benchhand_core.project.open import Opened, inspect_project
from benchhand_core.project.plan import begin_plan
from benchhand_core.project.ulid import new_ulid
from replay_support import NEW, OLD, PART, Planned, killed_at, killed_in, planned_at
from test_server_stdio import Client, host

# The child of a fork runs only code the test process has already imported.
pytestmark = pytest.mark.filterwarnings("ignore:This process .* is multi-threaded:DeprecationWarning")


@pytest.fixture
def planned(tmp_path: Path) -> Planned:
    folder = tmp_path / "project"
    folder.mkdir()
    return planned_at(folder.resolve())


type Agent = Callable[[], Client]
"""Starts the server in the planned project and opens it, as an agent's session does."""


@pytest.fixture
def agent(planned: Planned, tmp_path: Path) -> Iterator[Agent]:
    """A server started in the planned project, the way an agent's client starts it, once the test interrupted
    the plan, with the project opened as the session's first call."""
    clients: list[Client] = []

    def start() -> Client:
        client = Client(build_edge(None, host(planned.folder, tmp_path), server=True))
        assert client.call("project.open", {})["status"] == "ok"
        clients.append(client)
        return client

    yield start
    for client in clients:
        assert client.end_input() == 0


def _codes(envelope: dict[str, Any]) -> list[str]:
    return [finding["code"] for finding in envelope["findings"]]


def test_write_replay_is_listed_to_an_agent_with_a_direction_it_must_give(
    planned: Planned, agent: Agent
) -> None:
    client = agent()

    tools = {tool["name"]: tool for tool in client.request("tools/list", {})["result"]["tools"]}

    assert "write.replay" in tools
    schema = tools["write.replay"]["inputSchema"]
    assert schema["required"] == ["direction"]
    assert schema["properties"]["direction"]["enum"] == ["resume", "abort"]
    assert "default" not in schema["properties"]["direction"]
    refused = client.call("write.replay", {})
    assert (refused["status"], ARGUMENT_INVALID in _codes(refused)) == ("error", True)
    assert (planned.head(), planned.intent_exists()) == (planned.start, False)


def test_an_agent_resumes_an_interrupted_restore_to_its_target_with_no_intent(
    planned: Planned, agent: Agent
) -> None:
    killed_at(planned, f"displaced({PART})")
    assert not (planned.folder / PART).exists() and planned.intent_exists()
    client = agent()

    replayed = client.call("write.replay", {"direction": "resume"})

    assert (replayed["status"], replayed["payload"]) == (
        "ok",
        {"direction": "resume", "finished": True, "to": planned.goal},
    )
    assert (planned.head(), planned.intent_exists()) == (planned.goal, False)
    assert (planned.folder / PART).read_bytes() == NEW


def test_an_agent_aborts_an_interrupted_restore_back_to_its_start_with_no_intent(
    planned: Planned, agent: Agent
) -> None:
    killed_at(planned, f"installed({PART})")
    assert (planned.folder / PART).read_bytes() == NEW and planned.intent_exists()
    client = agent()

    replayed = client.call("write.replay", {"direction": "abort"})

    assert (replayed["status"], replayed["payload"]) == (
        "ok",
        {"direction": "abort", "finished": True, "to": planned.start},
    )
    assert (planned.head(), planned.intent_exists()) == (planned.start, False)
    assert (planned.folder / PART).read_bytes() == OLD


def test_an_agent_cannot_reverse_a_recorded_abort_by_asking_for_resume(
    planned: Planned, agent: Agent
) -> None:
    """The user's ``benchhand replay --abort`` was killed after it stored its reply, "back to the start": an agent's
    resume is ``write.result_recorded`` and moves nothing, and the agent's abort then finishes it."""
    killed_at(planned, f"installed({PART})")
    folder = str(planned.folder)
    killed_in(
        planned.folder.parent / "abort-pauses",
        "result.created",
        lambda: main(["replay", "--abort", "--project", folder]),
    )
    assert (planned.folder / PART).read_bytes() == OLD and planned.intent_exists()
    client = agent()

    refused = client.call("write.replay", {"direction": "resume"})

    assert (refused["status"], _codes(refused)) == ("error", ["write.result_recorded"])
    assert (planned.head(), planned.intent_exists()) == (planned.start, True)
    assert (planned.folder / PART).read_bytes() == OLD
    aborted = client.call("write.replay", {"direction": "abort"})
    assert (aborted["status"], aborted["payload"]["to"]) == ("ok", planned.start)
    assert (planned.head(), planned.intent_exists()) == (planned.start, False)


def test_an_agent_naming_another_folder_is_refused_and_nothing_moves(
    planned: Planned, agent: Agent, tmp_path: Path
) -> None:
    """The session keeps its project: a folder other than the one the server is bound to is
    ``project.session_bound``, and that folder's interrupted plan stays as it is."""
    other_folder = tmp_path / "other"
    other_folder.mkdir()
    other = planned_at(other_folder.resolve())
    killed_in(tmp_path / "other-pauses", f"displaced({PART})", lambda: begin_plan(other.site, other.plan))
    client = agent()

    refused = client.call("write.replay", {"direction": "resume", "folder": str(other.folder)})

    assert (refused["status"], _codes(refused)) == ("refused", ["project.session_bound"])
    assert (other.head(), other.intent_exists()) == (other.start, True)
    assert not (other.folder / PART).exists()


@pytest.mark.parametrize("bound_by", ["start", "project.open"])
def test_an_agent_whose_project_folder_now_holds_another_project_replays_nothing(
    planned: Planned, tmp_path: Path, bound_by: str
) -> None:
    """The session bound the planned project, at start or by ``project.open``, and recorded its project and
    worktree. Another project's folder, with a plan interrupted at ``displaced(part.toml)``, then took the bound
    path: a replay without ``folder`` is ``project.stale_open``, and the other project's plan stays as it is. The
    guide makes the same check, so it names no replay the session can't run, and gives that refusal."""
    other_folder = tmp_path / "other"
    other_folder.mkdir()
    other = planned_at(other_folder.resolve())
    killed_in(tmp_path / "other-pauses", f"displaced({PART})", lambda: begin_plan(other.site, other.plan))
    work = tmp_path / "work"
    work.mkdir()
    started_in = planned.folder if bound_by == "start" else work
    client = Client(build_edge(None, host(started_in, tmp_path), server=True))
    assert client.call("project.open", {"folder": str(planned.folder)})["status"] == "ok"
    planned.folder.rename(tmp_path / "project-aside")
    other.folder.rename(planned.folder)

    guided = client.call("flow.guide", {})
    refused = client.call("write.replay", {"direction": "resume"})

    assert (guided["status"], guided["next_actions"], _codes(guided)) == ("ok", [], ["project.stale_open"])
    assert (refused["status"], _codes(refused)) == ("error", ["project.stale_open"])
    repo = pygit2.Repository(str(planned.folder))
    head = repo.references.get(other.site.state.ref("head"))
    assert head is not None and str(head.target) == other.start
    assert repo.references.get(other.site.state.ref("intent")) is not None
    assert not (planned.folder / PART).exists()
    assert client.end_input() == 0


def _two_versions(folder: Path) -> tuple[str, str]:
    """A new project in ``folder`` with 0.1.0 and 0.2.0 saved, so its head names 0.2.0 and 0.1.0 is deletable, and
    a kept build of 0.1.0: 0.1.0's tag object and its build ref."""
    other = planned_at(folder)
    opened = inspect_project(other.folder)
    assert isinstance(opened, Opened), opened
    for version, text in (("0.1.0", b"# First\n"), ("0.2.0", b"# Second\n")):
        (other.folder / "spec.md").write_bytes(text)
        saved = save_version(opened, SaveRequest(f"save {version}", new_ulid(), version))
        assert isinstance(saved, Saved), saved
    repo = other.site.store.repo
    tag = repo.references["refs/tags/v0.1.0"]
    commit = repo[tag.target].peel(pygit2.Commit)
    build = repo.create_commit(None, commit.author, commit.committer, "a build", commit.tree_id, [commit.id])
    ref = f"refs/benchhand/{opened.project_id}/builds/{commit.id}"
    repo.references.create(ref, build)
    return str(tag.target), ref


def test_an_agent_whose_project_folder_now_holds_another_project_deletes_nothing(
    planned: Planned, agent: Agent, tmp_path: Path
) -> None:
    """The review's P0: the session bound the planned project, then another project, with a deletable 0.1.0 and its
    kept build, took the bound path. ``version.delete`` of that 0.1.0 is ``project.stale_open``, and the other
    project's tag, build ref and tombstones stay as they were."""
    other_folder = tmp_path / "other"
    other_folder.mkdir()
    tag_object, build = _two_versions(other_folder.resolve())
    client = agent()
    planned.folder.rename(tmp_path / "project-aside")
    other_folder.rename(planned.folder)
    repo = pygit2.Repository(str(planned.folder))
    before = sorted(
        (ref, str(repo.references[ref].target))
        for ref in repo.references
        if "/deleted/" in ref or ref == build
    )

    refused = client.call("version.delete", {"version": "0.1.0", "tag_object": tag_object})

    assert (refused["status"], _codes(refused)) == ("error", ["project.stale_open"])
    repo = pygit2.Repository(str(planned.folder))
    assert str(repo.references["refs/tags/v0.1.0"].target) == tag_object
    after = sorted(
        (ref, str(repo.references[ref].target))
        for ref in repo.references
        if "/deleted/" in ref or ref == build
    )
    assert after == before
    assert [ref for ref, _ in after] == [build]


def test_an_agent_with_no_open_project_replays_nothing(planned: Planned, tmp_path: Path) -> None:
    """A server started outside a project has no binding: with no folder the call names no project, and a folder
    it names is ``project.session_bound``, so the planned project's interrupted plan stays as it is."""
    work = tmp_path / "work"
    work.mkdir()
    killed_at(planned, f"displaced({PART})")
    client = Client(build_edge(None, host(work, tmp_path), server=True))

    unnamed = client.call("write.replay", {"direction": "resume"})
    named = client.call("write.replay", {"direction": "resume", "folder": str(planned.folder)})

    assert (unnamed["status"], _codes(unnamed)) == ("error", ["flow.migration.no_project"])
    assert (named["status"], _codes(named)) == ("refused", ["project.session_bound"])
    assert (planned.head(), planned.intent_exists()) == (planned.start, True)
    assert client.end_input() == 0


def test_the_findings_of_a_named_save_the_replay_settles_come_with_its_reply(
    planned: Planned, agent: Agent
) -> None:
    """A named save killed after it recorded its pending save and before its tag, once the session's open had
    settled everything: the replay settles it first, whichever the direction, and its ``save.settled`` comes with
    the reply, beside ``write.not_interrupted``, since no write plan is interrupted."""
    client = agent()
    opened = inspect_project(planned.folder)
    assert isinstance(opened, Opened)
    killed_in(
        planned.folder.parent / "save-pauses",
        "step6.recorded",
        lambda: save_version(opened, SaveRequest("a save", new_ulid())),
    )
    pending = planned.site.state.ref("pending-save")
    assert planned.site.store.repo.references.get(pending) is not None

    replayed = client.call("write.replay", {"direction": "resume"})

    assert (replayed["status"], sorted(_codes(replayed))) == (
        "error",
        ["save.settled", "write.not_interrupted"],
    )
    assert planned.site.store.repo.references.get(pending) is None


def test_a_replay_after_an_intent_delete_whose_sync_failed_syncs_the_delete_again(
    planned: Planned, agent: Agent, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The plan finished and deleted its intent, and the delete's B2 failed. A replay finds no intent, but the run
    that deleted it failed that barrier, so it syncs the delete again first: while that fails it is
    ``store.sync_failed`` with no success reported, and once it holds it is ``write.not_interrupted``."""
    store, intent = planned.site.store, planned.site.state.ref("intent")
    folder = store.common_dir.joinpath(*intent.split("/")).parent
    real_sync_folder = refs.sync_folder
    synced: list[Path] = []

    def failing_once_deleted(path: Path) -> None:
        if Path(path) == folder and store.repo.references.get(intent) is None:
            raise OSError(errno.EIO, "Input/output error")
        real_sync_folder(path)

    with monkeypatch.context() as patched:
        patched.setattr(refs, "sync_folder", failing_once_deleted)
        with pytest.raises(refs.RefSyncError):
            begin_plan(planned.site, planned.plan)
        assert (planned.head(), planned.intent_exists()) == (planned.goal, False)
        client = agent()
        failed = client.call("write.replay", {"direction": "resume"})

    def recording(path: Path) -> None:
        synced.append(Path(path))
        real_sync_folder(path)

    monkeypatch.setattr(refs, "sync_folder", recording)
    again = client.call("write.replay", {"direction": "resume"})

    assert (failed["status"], _codes(failed)) == ("error", ["store.sync_failed"])
    assert (again["status"], _codes(again)) == ("error", ["write.not_interrupted"])
    assert folder in synced
    assert (planned.head(), planned.intent_exists()) == (planned.goal, False)
