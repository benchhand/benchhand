# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Decision writes stopped at their pause points in a real process (design-v8.7 §5 Decisions, steps 2, 4 and 5;
bead bhn-gp6tx.13) [INV-1, C-17].

A child forks from the test, builds the server's chain, opens the project and runs one ``record.write_decision``
with a pause point armed (:mod:`benchhand_core.project.pause`). The test acts at that point, then releases the
child or stops it with ``SIGKILL``, which runs no cleanup. A retitle killed after each path of its plan is finished
by ``--resume`` in one copy and by ``--abort`` in another (:func:`~benchhand_core.project.plan.replay`). A killed
create in a folder that moved is left to its own project, never given a new id with it, and a result ref whose B2
failed is synced again before its plan goes."""

from __future__ import annotations

import ctypes
import errno
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import time
import traceback
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Finding
from benchhand_core.middleware import ServerSession
from benchhand_core.project import refs as store_refs
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.onepath import pending_paths
from benchhand_core.project.open import Opened, Refused, open_project
from benchhand_core.project.pause import PAUSE_AT, PAUSE_DIR, pause, signal_file
from benchhand_core.project.plan import ABORT, RESUME, Replayed, replay
from benchhand_core.project.plan_records import result_ref
from benchhand_core.project.ulid import new_ulid
from benchhand_core.storage import atomic
from git_support import git, plain_git, repository, snapshot
from git_support import refs as listed_refs

from .decision_support import Inputs, Project, codes, server
from .decision_support import open_project as open_through_chain
from .plan_support import Child as PlanChild
from .plan_support import copy, intent_exists, site_at

pytestmark = pytest.mark.usefixtures(plain_git.__name__)

_WAIT_SECONDS = 20.0
PINS = "decisions/DR-003-press-fit-pivot-pins.md"
SHOULDER = "decisions/DR-003-pins-with-a-shoulder.md"
BUSHINGS = "decisions/DR-004-bushings.md"
SPEC = "spec.md"
SPEC_TEXT = "# Lamp\n\nThe pins: [DR-003](decisions/DR-003-press-fit-pivot-pins.md#why).\n"


@pytest.fixture(scope="module")
def run() -> tuple[Inputs, Any]:
    return server()


@pytest.fixture
def project(run: tuple[Inputs, Any], tmp_path: Path) -> Project:
    inputs, chain = run
    return open_through_chain(inputs, chain, tmp_path)


class Child:
    """A forked process that opens the project in ``folder`` through the server's chain and makes one
    ``record.write_decision`` call with ``arguments``, with the pause points ``point`` armed, comma-separated. A
    fault point of the one-path write (:mod:`benchhand_core.project.faults`), such as ``goal.removed``, pauses under
    its own name."""

    def __init__(self, folder: Path, arguments: dict[str, Any], point: str) -> None:
        self.pauses = folder.parent / f"pauses-{new_ulid()}"
        self.pauses.mkdir()
        self.point = point.split(",")[0]
        outcome = self.pauses / "outcome.json"
        pid = os.fork()
        if pid == 0:  # the child: run, write the reply, and leave without any of pytest's cleanup
            status = 0
            try:
                os.environ[PAUSE_DIR], os.environ[PAUSE_AT] = str(self.pauses), point
                inputs, chain = server()
                child = Project(chain, inputs.session, folder)
                with fault_hook(pause):
                    assert child.call("project.open", {"folder": str(folder)})["status"] == "ok"
                    outcome.write_text(json.dumps(child.write(**arguments)))
            except BaseException:
                outcome.write_text(json.dumps({"error": traceback.format_exc()}))
                status = 1
            finally:
                os._exit(status)
        self.pid = pid
        self._outcome = outcome

    def wait(self, point: str | None = None) -> None:
        """Wait until the child reaches ``point``, the first point armed by default."""
        point = point or self.point
        ready = signal_file(self.pauses, point, "ready")
        deadline = time.monotonic() + _WAIT_SECONDS
        while not ready.exists():
            done, _ = os.waitpid(self.pid, os.WNOHANG)
            if done:
                raise AssertionError(f"the child left before {point}: {self._outcome.read_text()}")
            if time.monotonic() > deadline:
                raise AssertionError(f"the child never reached {point}")
            time.sleep(0.002)

    def release(self, point: str) -> None:
        signal_file(self.pauses, point, "go").write_bytes(b"")

    def kill(self) -> None:
        os.kill(self.pid, signal.SIGKILL)
        os.waitpid(self.pid, 0)
        shutil.rmtree(self.pauses)

    def finish(self) -> dict[str, Any]:
        signal_file(self.pauses, self.point, "go").write_bytes(b"")
        os.waitpid(self.pid, 0)
        reply = json.loads(self._outcome.read_text())
        shutil.rmtree(self.pauses)
        assert "error" not in reply, reply["error"]
        return reply


def _three(project: Project) -> dict[str, Any]:
    replies = [project.create(title) for title in ("Print in PETG", "Use M3 screws", "Press-fit pivot pins")]
    return replies[2]


def test_a_file_made_by_hand_at_decision_numbered_is_id_taken_and_nothing_is_installed(
    project: Project,
) -> None:
    _three(project)
    child = Child(project.folder, {"op_id": new_ulid(), "title": "Hinge pin"}, "decision.numbered")
    child.wait()
    (project.folder / "decisions" / "DR-004-other.md").write_text("an editor's file\n", encoding="utf-8")

    reply = child.finish()

    assert (reply["status"], codes(reply)) == ("refused", ["decision.id_taken"])
    assert reply["findings"][0]["path"] == "decisions/DR-004-other.md"
    assert [name for name in project.decisions() if name.startswith("DR-004")] == ["DR-004-other.md"]


def test_a_create_killed_between_its_install_and_its_result_is_finished_by_the_next_open(
    run: tuple[Inputs, Any], project: Project
) -> None:
    _three(project)
    op_id = new_ulid()
    child = Child(project.folder, {"op_id": op_id, "title": "Hinge pin"}, "decision.installed")
    child.wait()
    child.kill()
    inputs, chain = run

    reopened = open_through_chain_again(inputs, chain, project.folder)
    again = reopened.write(op_id, title="Hinge pin")

    assert again["status"] == "ok", again
    assert (again["payload"]["decision"], again["payload"]["created"]) == ("DR-004", True)
    assert [name for name in project.decisions() if name.startswith(("DR-004", "DR-005"))] == [
        "DR-004-hinge-pin.md"
    ]


def open_through_chain_again(inputs: Inputs, chain: Any, folder: Path) -> Project:
    """A new server session on the project in ``folder``, bound by ``project.open``, whose recovery runs."""
    inputs.session.current = ServerSession()
    reopened = Project(chain, inputs.session, folder)
    assert reopened.call("project.open", {"folder": str(folder)})["status"] == "ok"
    return reopened


# --- a retitle killed after each path of its plan ---------------------------------------------------------------

_PATHS = [f"installed({SHOULDER})", f"installed({SPEC})", f"installed({BUSHINGS})", f"checked({PINS})"]
_LINK = re.compile(r"\]\(([^)#\s]+)")


def _cited(project: Project) -> dict[str, Any]:
    created = _three(project)
    (project.folder / SPEC).write_text(SPEC_TEXT, encoding="utf-8")
    project.create("Bushings", body="See [the pins](DR-003-press-fit-pivot-pins.md).\n")
    return created


def _one_file_and_every_link_resolving(folder: Path) -> None:
    held = sorted(path.name for path in (folder / "decisions").glob("DR-003-*"))
    assert len(held) == 1, held
    for document in (SPEC, BUSHINGS):
        targets = _LINK.findall((folder / document).read_text(encoding="utf-8"))
        assert targets, document
        for target in targets:
            resolved = (folder / document).parent / target
            assert resolved.name == held[0] and resolved.is_file(), (document, target)


def _opened(folder: Path) -> Opened:
    opened = open_project(folder)
    assert isinstance(opened, Opened), opened
    return opened


@pytest.mark.parametrize("point", _PATHS)
def test_a_retitle_killed_after_each_path_ends_with_one_file_and_every_link_resolving(
    project: Project, point: str
) -> None:
    created = _cited(project)
    arguments = {
        "op_id": new_ulid(),
        "decision_id": "DR-003",
        "sha256": created["sha256"],
        "title": "Pins with a shoulder",
    }
    child = Child(project.folder, arguments, point)
    child.wait()
    child.kill()
    resumed, aborted = copy(project.folder, "resume"), copy(project.folder, "abort")
    for folder in (resumed, aborted):
        assert [finding.code for finding in _opened(folder).findings] == ["write.interrupted"]

    resume = replay(site_at(resumed), RESUME)
    abort = replay(site_at(aborted), ABORT)

    assert isinstance(resume, Replayed) and resume.finished and resume.findings == ()
    assert isinstance(abort, Replayed) and abort.finished and abort.findings == ()
    assert (resumed / SHOULDER).is_file() and (aborted / PINS).is_file()
    for folder in (resumed, aborted):
        _one_file_and_every_link_resolving(folder)


def _intent(folder: Path) -> str:
    site = site_at(folder)
    reference = site.store.repo.references.get(site.state.ref("intent"))
    assert reference is not None
    return str(reference.target)


def _head(folder: Path) -> str:
    site = site_at(folder)
    return str(site.store.repo.references[site.state.ref("head")].target)


def _written(folder: Path) -> dict[str, str]:
    """Every entry under ``folder`` but the audit log, which each tool call appends to."""
    return {
        path: entry for path, entry in snapshot(folder).items() if not path.startswith(".benchhand/logs/")
    }


def test_a_retitle_killed_after_its_result_is_interrupted_on_a_retry_before_the_replay_and_ok_after_it(
    project: Project,
) -> None:
    """The stored reply says the retitle is done, but ``<W>/head`` is still D and the intent carries the op_id: a
    retry with the op_id before any replay is ``write.interrupted``, never that reply, and touches nothing; once
    ``--resume`` finished the plan, the same retry returns it (bead bhn-8bx0v)."""
    arguments = _retitle_arguments(_cited(project))
    child = Child(project.folder, arguments, "result.created")
    child.wait()
    child.kill()
    d, intent, unchanged = _head(project.folder), _intent(project.folder), _written(project.folder)

    early = project.write(**arguments)

    found = [(finding["code"], finding["severity"]) for finding in early.get("findings", [])]
    assert (early["status"], found) == ("refused", [("write.interrupted", "error")]), early
    assert (_head(project.folder), _intent(project.folder)) == (d, intent)
    assert _written(project.folder) == unchanged
    resumed = replay(site_at(project.folder), RESUME)
    assert isinstance(resumed, Replayed) and resumed.finished, resumed
    retried = project.write(**arguments)
    assert retried["status"] == "ok", retried
    assert (retried["payload"]["decision"], retried["payload"]["path"]) == ("DR-003", SHOULDER)
    assert _head(project.folder) != d


# --- the reply a kill leaves to the next open [C-17] -------------------------------------------------------------

HINGE = "decisions/DR-004-hinge-pin.md"
EDITED = "\nAn editor's line.\n"


def _killed_create(project: Project) -> tuple[str, str]:
    """A create of DR-004 killed between its install and its result: its op_id and the sha256 it installed."""
    _three(project)
    op_id = new_ulid()
    child = Child(project.folder, {"op_id": op_id, "title": "Hinge pin"}, "decision.installed")
    child.wait()
    child.kill()
    installed = (project.folder / HINGE).read_bytes()
    return op_id, hashlib.sha256(installed).hexdigest()


def _save(folder: Path) -> bytes:
    """An editor's save of DR-004 with valid edited bytes, by replacing the file; the bytes it saved."""
    file = folder / HINGE
    edited = file.read_bytes() + EDITED.encode()
    replacement = file.with_name("DR-004-hinge-pin.md.swp")
    replacement.write_bytes(edited)
    replacement.replace(file)
    return edited


def test_a_create_killed_after_its_install_and_saved_over_by_an_editor_keeps_its_number_and_first_reply(
    run: tuple[Inputs, Any], project: Project
) -> None:
    op_id, installed = _killed_create(project)
    edited = _save(project.folder)
    inputs, chain = run

    again = open_through_chain_again(inputs, chain, project.folder).write(op_id, title="Hinge pin")

    assert again["status"] == "ok", again
    payload = again["payload"]
    assert (payload["decision"], payload["path"], payload["created"]) == ("DR-004", HINGE, True)
    assert payload["sha256"] == installed
    assert (project.folder / HINGE).read_bytes() == edited
    assert [name for name in project.decisions() if name.startswith(("DR-004", "DR-005"))] == [
        "DR-004-hinge-pin.md"
    ]


def test_an_editor_save_while_the_next_open_recovers_the_create_leaves_the_first_reply(
    project: Project,
) -> None:
    op_id, installed = _killed_create(project)
    child = Child(project.folder, {"op_id": op_id, "title": "Hinge pin"}, "decision.recovering")
    child.wait()
    edited = _save(project.folder)

    again = child.finish()

    assert again["status"] == "ok", again
    assert (again["payload"]["decision"], again["payload"]["sha256"]) == ("DR-004", installed)
    assert (project.folder / HINGE).read_bytes() == edited
    assert not [name for name in project.decisions() if name.startswith("DR-005")]


def test_a_retitle_of_an_approval_a_hand_edit_made_stale_aborted_and_retried_never_says_accepted(
    run: tuple[Inputs, Any], project: Project
) -> None:
    created = _three(project)
    approved = project.approve("DR-003", created["decision_sha256"])
    assert approved["status"] == "ok", approved
    file = project.folder / PINS
    file.write_text(file.read_text(encoding="utf-8") + EDITED, encoding="utf-8")
    arguments = {
        "op_id": new_ulid(),
        "decision_id": "DR-003",
        "sha256": hashlib.sha256(file.read_bytes()).hexdigest(),
        "title": "Pins with a shoulder",
    }
    child = Child(project.folder, arguments, f"installed({SHOULDER})")
    child.wait()
    child.kill()
    aborted = copy(project.folder, "abort")
    abort = replay(site_at(aborted), ABORT)
    assert isinstance(abort, Replayed) and abort.finished, abort
    inputs, chain = run

    again = open_through_chain_again(inputs, chain, aborted).write(**arguments)

    assert again["status"] == "ok", again
    assert (again["payload"]["path"], again["payload"]["status"]) == (PINS, "proposed")


# --- a decision moved, or a folder linked away, at a pause --------------------------------------------------------

SHOP = "decisions/DR-003-shop-pins.md"


def test_a_decision_moved_to_another_slug_before_its_retitle_begins_is_a_conflict_and_nothing_is_installed(
    project: Project,
) -> None:
    created = _three(project)
    arguments = {
        "op_id": new_ulid(),
        "decision_id": "DR-003",
        "sha256": created["sha256"],
        "title": "Pins with a shoulder",
    }
    child = Child(project.folder, arguments, "plan.begin")
    child.wait()
    moved = project.folder / SHOP
    (project.folder / PINS).rename(moved)
    moved.write_text(moved.read_text(encoding="utf-8") + EDITED, encoding="utf-8")

    reply = child.finish()

    assert (reply["status"], codes(reply)) == ("refused", ["write.conflict"]), reply
    assert moved.read_text(encoding="utf-8").endswith(EDITED)
    assert [name for name in project.decisions() if name.startswith("DR-003")] == ["DR-003-shop-pins.md"]


def _link_decisions_away(folder: Path) -> tuple[Path, dict[str, str]]:
    """``decisions/`` moved aside and a link to an empty sibling folder put in its place."""
    sibling = folder.parent / "sibling"
    sibling.mkdir()
    (folder / "decisions").rename(folder / "decisions-aside")
    (folder / "decisions").symlink_to(sibling, target_is_directory=True)
    return sibling, snapshot(sibling)


def test_a_decisions_folder_linked_away_at_decision_numbered_is_path_outside_and_nothing_goes_there(
    project: Project,
) -> None:
    _three(project)
    child = Child(project.folder, {"op_id": new_ulid(), "title": "Hinge pin"}, "decision.numbered")
    child.wait()
    sibling, before = _link_decisions_away(project.folder)

    reply = child.finish()

    assert (reply["status"], codes(reply)) == ("refused", ["write.path_outside"]), reply
    assert snapshot(sibling) == before


def test_the_recovery_of_a_killed_update_through_a_decisions_folder_linked_away_is_path_outside(
    run: tuple[Inputs, Any], project: Project
) -> None:
    created = _three(project)
    arguments = {
        "op_id": new_ulid(),
        "decision_id": "DR-003",
        "sha256": created["sha256"],
        "body": "Changed.\n",
    }
    child = Child(project.folder, arguments, "decision.installed")
    child.wait()
    child.kill()
    sibling, before = _link_decisions_away(project.folder)
    inputs, chain = run
    inputs.session.current = ServerSession()

    opened = Project(chain, inputs.session, project.folder).call(
        "project.open", {"folder": str(project.folder)}
    )

    assert "write.path_outside" in codes(opened), opened
    assert snapshot(sibling) == before


# --- permission bits ----------------------------------------------------------------------------------------------


@pytest.fixture
def umask_022() -> Any:
    old = os.umask(0o022)
    yield
    os.umask(old)


def _private(project: Project) -> dict[str, Any]:
    created = _cited(project)
    for path in (PINS, SPEC):
        (project.folder / path).chmod(0o600)
    return created


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.mark.usefixtures(umask_022.__name__)
def test_a_retitle_keeps_a_private_decision_and_spec_private(project: Project) -> None:
    created = _private(project)

    retitled = project.write(decision_id="DR-003", sha256=created["sha256"], title="Pins with a shoulder")

    assert retitled["status"] == "ok", retitled
    assert (_mode(project.folder / SHOULDER), _mode(project.folder / SPEC)) == (0o600, 0o600)


@pytest.mark.usefixtures(umask_022.__name__)
def test_a_retitle_killed_after_spec_and_aborted_keeps_them_private(project: Project) -> None:
    created = _private(project)
    arguments = {
        "op_id": new_ulid(),
        "decision_id": "DR-003",
        "sha256": created["sha256"],
        "title": "Pins with a shoulder",
    }
    child = Child(project.folder, arguments, f"installed({SPEC})")
    child.wait()
    child.kill()
    assert _mode(project.folder / SPEC) == 0o600  # the install gave the new bytes the captured bits
    aborted = copy(project.folder, "abort")

    abort = replay(site_at(aborted), ABORT)

    assert isinstance(abort, Replayed) and abort.finished, abort
    assert (_mode(aborted / PINS), _mode(aborted / SPEC)) == (0o600, 0o600)
    assert not (aborted / SHOULDER).exists()


# --- whether a killed one-path write published its goal ------------------------------------------------------------


def _no_rename(monkeypatch: pytest.MonkeyPatch) -> None:
    """A file system that refuses the no-replace rename's flag, so the goal is installed by a link; the child
    inherits it."""

    def rename(src_fd: int, src: bytes, dst_fd: int, dst: bytes) -> int:
        ctypes.set_errno(errno.EINVAL)
        return -1

    monkeypatch.setattr(atomic, "_load_rename_new", lambda: rename)


def test_a_refused_create_killed_in_its_cleanup_stores_no_reply_and_its_retry_takes_the_next_number(
    run: tuple[Inputs, Any], project: Project
) -> None:
    """The write is refused as ``decision.id_taken`` and killed as it removes its staged goal: the goal is gone, yet
    nothing was installed, so the next open stores no reply for the editor's DR-004."""
    _three(project)
    op_id = new_ulid()
    child = Child(project.folder, {"op_id": op_id, "title": "Hinge pin"}, "decision.numbered,goal.removed")
    child.wait()
    taken = project.folder / "decisions" / "DR-004-other.md"
    taken.write_text("an editor's file\n", encoding="utf-8")
    child.release("decision.numbered")
    child.wait("goal.removed")
    child.kill()
    inputs, chain = run

    again = open_through_chain_again(inputs, chain, project.folder).write(op_id, title="Hinge pin")

    assert again["status"] == "ok", again
    assert (again["payload"]["decision"], again["payload"]["path"]) == (
        "DR-005",
        "decisions/DR-005-hinge-pin.md",
    )
    assert taken.read_text(encoding="utf-8") == "an editor's file\n"


def test_an_update_killed_before_its_link_install_stores_no_reply_and_keeps_the_old_bytes(
    run: tuple[Inputs, Any], project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no no-replace rename the staged goal moves to its kept name before the link to the path: a kill there
    may have published nothing, so the next open stores no reply for it, and write.not_restored names the slot that
    keeps the old bytes. A retry is never the first call's ok."""
    _no_rename(monkeypatch)
    created = _three(project)
    before = (project.folder / PINS).read_bytes()
    arguments = {
        "op_id": new_ulid(),
        "decision_id": "DR-003",
        "sha256": created["sha256"],
        "body": "Changed.\n",
    }
    child = Child(project.folder, arguments, "goal.retired")
    child.wait()
    child.kill()
    inputs, chain = run

    inputs.session.current = ServerSession()
    reopened = Project(chain, inputs.session, project.folder)
    opened = reopened.call("project.open", {"folder": str(project.folder)})
    again = reopened.write(**arguments)

    assert opened["status"] == "ok" and "write.not_restored" in codes(opened), opened
    assert again["status"] != "ok", again
    slots = sorted((project.folder / ".benchhand" / "recovered").glob("*/*/DR-003-press-fit-pivot-pins.md"))
    assert [slot.read_bytes() for slot in slots if "kept-" not in slot.parent.name] == [before]


@pytest.mark.parametrize("point", ["goal.renamed", "decision.installed"])
def test_an_update_killed_after_its_install_and_moved_by_an_editor_keeps_one_file_and_its_first_reply(
    run: tuple[Inputs, Any], project: Project, point: str
) -> None:
    """The install happened, so the next open leaves the empty old name as the editor's move left it, and stores
    the reply the plan holds."""
    created = _three(project)
    arguments = {
        "op_id": new_ulid(),
        "decision_id": "DR-003",
        "sha256": created["sha256"],
        "body": "Changed.\n",
    }
    child = Child(project.folder, arguments, point)
    child.wait()
    child.kill()
    installed = (project.folder / PINS).read_bytes()
    (project.folder / PINS).rename(project.folder / SHOP)
    inputs, chain = run

    again = open_through_chain_again(inputs, chain, project.folder).write(**arguments)

    assert again["status"] == "ok", again
    assert again["payload"]["sha256"] == hashlib.sha256(installed).hexdigest()
    assert [name for name in project.decisions() if name.startswith("DR-003")] == ["DR-003-shop-pins.md"]
    assert (project.folder / SHOP).read_bytes() == installed


def test_a_retry_in_a_session_that_opened_the_project_before_the_kill_returns_the_first_number(
    project: Project,
) -> None:
    """Two servers have the project open; one is killed between a create's install and its result. The other
    retries the call with no new ``project.open``, and gets the first number and reply."""
    _three(project)
    op_id = new_ulid()
    child = Child(project.folder, {"op_id": op_id, "title": "Hinge pin"}, "decision.installed")
    child.wait()
    child.kill()

    again = project.write(op_id, title="Hinge pin")

    assert again["status"] == "ok", again
    assert (again["payload"]["decision"], again["payload"]["created"]) == ("DR-004", True)
    assert [name for name in project.decisions() if name.startswith(("DR-004", "DR-005"))] == [
        "DR-004-hinge-pin.md"
    ]


def test_a_link_install_killed_at_its_link_and_saved_over_is_never_retried_into_a_second_number(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no no-replace rename, a kill right after the link leaves the goal's kept name and no ``installed``
    marker; an editor's atomic save over DR-004 then leaves the kept name one link, so whether the create installed
    can't be told. A retry in the session that was open before the kill keeps the op_id reserved: it is
    ``decision.outcome_unknown`` naming the kept name, the editor's bytes stay, and no DR-005 appears."""
    _no_rename(monkeypatch)
    _three(project)
    op_id = new_ulid()
    child = Child(project.folder, {"op_id": op_id, "title": "Hinge pin"}, "goal.linked")
    child.wait()
    child.kill()
    edited = _save(project.folder)

    again = project.write(op_id, title="Hinge pin")
    twice = project.write(op_id, title="Hinge pin")

    assert again["status"] == "refused" and "decision.outcome_unknown" in codes(again), again
    assert (twice["status"], codes(twice)) == ("refused", ["decision.outcome_unknown"]), twice
    kept = sorted(
        (project.folder / ".benchhand" / "recovered").glob("*/kept-*/decisions/DR-004-hinge-pin.md")
    )
    assert (
        len(kept) == 1 and kept[0].relative_to(project.folder).as_posix() in twice["findings"][0]["message"]
    )
    assert (project.folder / HINGE).read_bytes() == edited
    assert [name for name in project.decisions() if name.startswith(("DR-004", "DR-005"))] == [
        "DR-004-hinge-pin.md"
    ]


def test_a_create_killed_after_its_install_and_opened_with_its_settings_moved_aside_keeps_its_first_reply(
    run: tuple[Inputs, Any], project: Project
) -> None:
    """With ``benchhand.toml`` moved aside, the open recovers under the lock of the project the location ref
    names, and stores the killed create's reply before it refuses; once the file is back, a retry returns it."""
    op_id, installed = _killed_create(project)
    settings = project.folder / "benchhand.toml"
    aside = project.folder.parent / "benchhand.toml.aside"
    settings.rename(aside)
    inputs, chain = run
    inputs.session.current = ServerSession()
    opened = Project(chain, inputs.session, project.folder).call(
        "project.open", {"folder": str(project.folder)}
    )
    aside.rename(settings)

    again = open_through_chain_again(inputs, chain, project.folder).write(op_id, title="Hinge pin")

    assert opened["status"] != "ok", opened
    assert again["status"] == "ok", again
    assert (again["payload"]["decision"], again["payload"]["sha256"]) == ("DR-004", installed)
    assert [name for name in project.decisions() if name.startswith(("DR-004", "DR-005"))] == [
        "DR-004-hinge-pin.md"
    ]


# --- a retitle whose old file an editor moves ------------------------------------------------------------------


def _retitle_arguments(created: dict[str, Any]) -> dict[str, Any]:
    return {
        "op_id": new_ulid(),
        "decision_id": "DR-003",
        "sha256": created["sha256"],
        "title": "Pins with a shoulder",
    }


def _move(folder: Path) -> bytes:
    """An editor's move of the old file to another slug; the bytes it moved."""
    moved = (folder / PINS).read_bytes()
    (folder / PINS).rename(folder / SHOP)
    return moved


def test_a_decision_moved_once_the_retitles_intent_exists_is_a_conflict_and_nothing_is_installed(
    project: Project,
) -> None:
    """The decision is checked again right before the new file's install: the plan goes, and nothing moved."""
    created = _cited(project)
    spec = (project.folder / SPEC).read_bytes()
    child = Child(project.folder, _retitle_arguments(created), "intent.created")
    child.wait()
    moved = _move(project.folder)

    reply = child.finish()

    assert (reply["status"], codes(reply)) == ("refused", ["write.conflict"]), reply
    assert [name for name in project.decisions() if name.startswith("DR-003")] == ["DR-003-shop-pins.md"]
    assert (project.folder / SHOP).read_bytes() == moved
    assert (project.folder / SPEC).read_bytes() == spec
    assert project.create("Hinge pin")["decision"] == "DR-005"  # no plan is left interrupted


def _replayed_both_ways(folder: Path, moved: bytes, spec: bytes) -> None:
    """Resume refuses the deletion it can't call its own; abort takes the new file and the rewrites back and
    leaves the editor's file as it is."""
    resumed, aborted = copy(folder, "resume"), copy(folder, "abort")

    resume = replay(site_at(resumed), RESUME)
    abort = replay(site_at(aborted), ABORT)

    assert isinstance(resume, Replayed) and not resume.finished
    assert [finding.code for finding in resume.findings] == ["write.conflict"]
    assert isinstance(abort, Replayed) and abort.finished, abort
    for each in (resumed, aborted):
        assert (each / SHOP).read_bytes() == moved
        assert not (each / PINS).exists()
    assert not (aborted / SHOULDER).exists()
    assert (aborted / SPEC).read_bytes() == spec


def _settled_back(project: Project, moved: tuple[Path, bytes], cited: dict[str, bytes]) -> None:
    """Right after the refusal, before any replay: the plan's new file and rewrites are taken back, the editor's
    file is where the editor left it, nothing is recreated, and no plan is left interrupted."""
    folder = project.folder
    assert moved[0].read_bytes() == moved[1]
    assert not (folder / SHOULDER).exists()
    for path, data in cited.items():
        assert (folder / path).read_bytes() == data, path
    assert isinstance(replay(site_at(folder), ABORT), Finding)  # write.not_interrupted


def test_a_decision_moved_after_its_old_path_is_classified_is_a_conflict_and_takes_its_changes_back_at_once(
    project: Project,
) -> None:
    created = _cited(project)
    cited = {path: (project.folder / path).read_bytes() for path in (SPEC, BUSHINGS)}
    child = Child(project.folder, _retitle_arguments(created), f"classified({PINS})")
    child.wait()
    moved = _move(project.folder)

    reply = child.finish()

    assert (reply["status"], codes(reply)) == ("refused", ["write.conflict"]), reply
    _settled_back(project, (project.folder / SHOP, moved), cited)
    assert not (project.folder / PINS).exists()
    assert [name for name in project.decisions() if name.startswith("DR-003")] == ["DR-003-shop-pins.md"]


def test_a_cited_spec_moved_after_it_is_classified_is_never_recreated_nor_reported_as_rewritten(
    project: Project,
) -> None:
    created = _cited(project)
    pins = (project.folder / PINS).read_bytes()
    child = Child(project.folder, _retitle_arguments(created), f"classified({SPEC})")
    child.wait()
    aside = project.folder / "spec-aside.md"
    (project.folder / SPEC).rename(aside)

    reply = child.finish()

    assert (reply["status"], codes(reply)) == ("refused", ["write.conflict"]), reply
    assert "payload" not in reply
    assert not (project.folder / SPEC).exists()
    _settled_back(project, (aside, SPEC_TEXT.encode()), {PINS: pins})


def test_a_retitle_killed_after_its_new_file_moved_by_an_editor_to_a_third_slug_is_not_resumed(
    project: Project,
) -> None:
    """Resume finds the decision's id in a file that is neither the plan's old nor its new one: it recreates
    neither, removes nothing and stays interrupted."""
    created = _cited(project)
    child = Child(project.folder, _retitle_arguments(created), f"installed({SHOULDER})")
    child.wait()
    child.kill()
    third = project.folder / SHOP
    (project.folder / SHOULDER).rename(third)
    moved = third.read_bytes()
    resumed = copy(project.folder, "resume")

    resume = replay(site_at(resumed), RESUME)

    assert isinstance(resume, Replayed) and not resume.finished, resume
    assert [finding.code for finding in resume.findings] == ["write.conflict"]
    assert not (resumed / SHOULDER).exists()
    assert (resumed / SHOP).read_bytes() == moved and (resumed / PINS).is_file()


def _guided(result: dict[str, Any]) -> list[tuple[str, dict[str, Any], bool]]:
    return [(a["tool"], a["arguments"], a["needs_user"]) for a in result.get("next_actions", [])]


def test_a_retitle_whose_abort_was_killed_after_its_result_is_guided_to_abort_which_puts_its_start_back(
    project: Project,
) -> None:
    """Three processes: a retitle killed once its new file is installed, a ``write.replay`` abort killed once it
    stored its reply, then a new open. The stored abort fixes the direction, so the guide names abort, never resume;
    that call clears the intent and puts the decision and the documents that cite it back as the retitle found
    them."""
    created = _cited(project)
    before = {path: (project.folder / path).read_bytes() for path in (PINS, SPEC, BUSHINGS)}
    child = Child(project.folder, _retitle_arguments(created), f"installed({SHOULDER})")
    child.wait()
    child.kill()
    aborting = PlanChild(project.folder, lambda site: replay(site, ABORT), ["result.created"])
    aborting.wait_for("result.created")
    aborting.kill()
    assert project.call("project.open", {"folder": str(project.folder)})["status"] == "ok"

    guided = project.call("flow.guide", {})
    [(tool, arguments, needs_user)] = _guided(guided)
    followed = project.call(tool, arguments)

    assert (tool, arguments, needs_user) == ("write.replay", {"direction": "abort"}, False)
    assert (guided["status"], codes(guided)) == ("ok", ["write.result_recorded"])
    assert (followed["status"], intent_exists(project.folder)) == ("ok", False), followed
    assert {path: (project.folder / path).read_bytes() for path in before} == before
    assert not (project.folder / SHOULDER).exists()


def test_a_retitle_whose_new_file_an_editor_moved_to_a_third_slug_is_guided_to_abort_with_the_user(
    project: Project,
) -> None:
    """Resume refuses while a third file holds the decision's id, so the guide names abort, which needs the user,
    with the resume's ``write.conflict``, and writes nothing."""
    created = _cited(project)
    child = Child(project.folder, _retitle_arguments(created), f"installed({SHOULDER})")
    child.wait()
    child.kill()
    (project.folder / SHOULDER).rename(project.folder / SHOP)
    assert project.call("project.open", {"folder": str(project.folder)})["status"] == "ok"
    unchanged = _written(project.folder)

    guided = project.call("flow.guide", {})

    assert _guided(guided) == [("write.replay", {"direction": "abort"}, True)]
    assert (guided["status"], codes(guided)) == ("ok", ["write.conflict"])
    assert (_written(project.folder), intent_exists(project.folder)) == (unchanged, True)


def test_a_create_killed_after_its_install_is_left_to_the_next_open_and_the_guide_names_no_replay(
    project: Project,
) -> None:
    """A decision create is a one-path write that the next open finishes, with no write plan, so the guide names
    the stage guide's first step, never ``write.replay``."""
    _three(project)
    child = Child(project.folder, {"op_id": new_ulid(), "title": "Hinge pin"}, "decision.installed")
    child.wait()
    child.kill()

    guided = project.call("flow.guide", {})

    assert [tool for tool, _, _ in _guided(guided)] == ["env.doctor"]
    assert intent_exists(project.folder) is False


def test_a_retitle_killed_as_it_made_the_old_files_slot_then_moved_by_an_editor_never_counts_the_move_as_its_own(
    project: Project,
) -> None:
    """The slot record of the old file is there but its rename never happened: the replay removes the record, and
    that is no evidence of the plan's own deletion."""
    created = _cited(project)
    spec = (project.folder / SPEC).read_bytes()
    child = Child(project.folder, _retitle_arguments(created), f"slot.made({PINS})")
    child.wait()
    child.kill()
    moved = _move(project.folder)

    _replayed_both_ways(project.folder, moved, spec)


# --- git's pruning while a retitle is interrupted -------------------------------------------------------------


NOTES = "decisions/notes.md"
NOTES_TEXT = "Read [the pins](DR-003-press-fit-pivot-pins.md) first.\n"


def test_git_gc_while_a_retitle_is_interrupted_before_a_notes_rewrite_prunes_neither_side(
    project: Project,
) -> None:
    """``decisions/notes.md`` isn't source, so neither D nor T holds its blobs; the intent keeps both, so a replay
    after ``git gc --prune=now`` reaches the rewrite one way and the note's first bytes the other."""
    created = _three(project)
    (project.folder / NOTES).write_text(NOTES_TEXT, encoding="utf-8")
    child = Child(project.folder, _retitle_arguments(created), f"installed({SHOULDER})")
    child.wait()
    child.kill()
    resumed, aborted = copy(project.folder, "resume"), copy(project.folder, "abort")
    for each in (resumed, aborted):
        git(each, "-c", "gc.reflogExpire=now", "gc", "--prune=now", "--quiet")

    resume = replay(site_at(resumed), RESUME)
    abort = replay(site_at(aborted), ABORT)

    assert isinstance(resume, Replayed) and resume.finished, resume
    assert isinstance(abort, Replayed) and abort.finished, abort
    assert (resumed / NOTES).read_text(encoding="utf-8") == NOTES_TEXT.replace(
        "DR-003-press-fit-pivot-pins.md", "DR-003-pins-with-a-shoulder.md"
    )
    assert (aborted / NOTES).read_text(encoding="utf-8") == NOTES_TEXT


# --- a folder replaced by a link during a retitle's install ----------------------------------------------------


def test_a_decisions_folder_linked_away_after_the_install_opened_it_gets_nothing_there(
    project: Project,
) -> None:
    """The install writes through the descriptor of the folder it checked, so a link put in its place after the
    check doesn't redirect the new file, and the folder no longer at the path gets nothing: it is checked right
    before the publication (PR #1243 review r1, P0)."""
    created = _three(project)
    child = Child(project.folder, _retitle_arguments(created), f"folder.opened({SHOULDER})")
    child.wait()
    sibling = project.folder.parent / "sibling"
    sibling.mkdir()
    (project.folder / "decisions").rename(project.folder / "decisions-aside")
    (project.folder / "decisions").symlink_to(sibling, target_is_directory=True)

    reply = child.finish()

    assert reply["status"] == "refused", reply
    assert [(each["code"], each["path"]) for each in reply["findings"]] == [("write.path_outside", SHOULDER)]
    assert list(sibling.iterdir()) == []
    assert not (project.folder / "decisions-aside" / "DR-003-pins-with-a-shoulder.md").exists()


# --- a killed create in a folder that moved before the next open [C-17, V7-15] ---------------------------------


def _nested(run: tuple[Inputs, Any], root: Path) -> Project:
    """A project at ``hw/bracket`` in a new repository at ``root``, opened through the chain."""
    inputs, chain = run
    folder = repository(root) / "hw" / "bracket"
    folder.mkdir(parents=True)
    inputs.session.current = ServerSession()
    project = Project(chain, inputs.session, folder)
    arguments = {"folder": str(folder), "init": True, "adopt_repository": True}
    assert (opened := project.call("project.open", arguments))["status"] == "ok", opened
    return project


@pytest.mark.parametrize("back", [True, False], ids=["moved back", "relocated"])
def test_new_id_on_a_moved_folder_with_a_killed_create_is_pending_work_and_the_create_keeps_its_first_reply(
    run: tuple[Inputs, Any], tmp_path: Path, back: bool
) -> None:
    """A create of DR-004 is killed between its install and its result, and the folder moves. ``new_id`` there would
    store the reply under the new id before ``benchhand.toml`` names it, so it is ``project.pending_work`` with the
    plan and every ref left alone; the project, moved back or relocated under its own id, returns the first DR-004
    to a retry and gives no DR-005."""
    project = _nested(run, tmp_path / "repo")
    op_id, installed = _killed_create(project)
    moved = project.folder.parent / "moved"
    plans = [path.relative_to(project.folder) for path in pending_paths(project.folder)]
    os.rename(project.folder, moved)
    config = (moved / "benchhand.toml").read_bytes()
    before = listed_refs(tmp_path / "repo")

    refused = open_project(moved, new_id=True, adopt_repository=True)

    assert isinstance(refused, Refused) and refused.finding.code == "project.pending_work", refused
    assert len(plans) == 1 and [path.relative_to(moved) for path in pending_paths(moved)] == plans
    assert ((moved / "benchhand.toml").read_bytes(), listed_refs(tmp_path / "repo")) == (config, before)
    if back:
        os.rename(moved, project.folder)
    else:
        assert isinstance(relocated := open_project(moved, relocate=True), Opened), relocated
    folder = project.folder if back else moved
    inputs, chain = run
    again = open_through_chain_again(inputs, chain, folder).write(op_id, title="Hinge pin")

    assert again["status"] == "ok", again
    payload = again["payload"]
    assert (payload["decision"], payload["created"], payload["sha256"]) == ("DR-004", True, installed)
    held = sorted(path.name for path in (folder / "decisions").iterdir())
    assert [name for name in held if name.startswith(("DR-004", "DR-005"))] == ["DR-004-hinge-pin.md"]
    assert pending_paths(folder) == []


# --- a result whose B2 failed is synced again before its plan goes [C-17; ADR-0032, decision 23] ----------------


def _result_file(folder: Path, op_id: str) -> Path:
    """The loose file of ``op_id``'s result ref."""
    site = site_at(folder)
    return site.store.common_dir.joinpath(*result_ref(site, op_id).split("/"))


def _fail_created_sync(monkeypatch: pytest.MonkeyPatch, loose: Path) -> None:
    """The B2 that follows the create of the ref whose loose file is ``loose`` fails with ``EIO``."""
    real = store_refs.sync_file

    def failing(path: Path) -> None:
        if path == loose:
            raise OSError(errno.EIO, "injected")
        real(path)

    monkeypatch.setattr(store_refs, "sync_file", failing)


def _fail_found_sync(monkeypatch: pytest.MonkeyPatch, loose: Path) -> list[Path]:
    """The B2 a recovery runs again on the ref in place whose loose file is ``loose`` fails with ``EIO``; the
    list it returns names each attempt."""
    attempts: list[Path] = []
    real = store_refs._sync_ref_file

    def failing(fd: int, path: Path) -> None:
        if path == loose:
            attempts.append(path)
            raise OSError(errno.EIO, "injected")
        real(fd, path)

    monkeypatch.setattr(store_refs, "_sync_ref_file", failing)
    return attempts


def _installed_with_failed_b2(project: Project, monkeypatch: pytest.MonkeyPatch) -> tuple[str, Path]:
    """A create of DR-004 whose result's B2 fails: the call fails with its result ref and its plan in place."""
    _three(project)
    op_id = new_ulid()
    loose = _result_file(project.folder, op_id)
    with monkeypatch.context() as patched:
        _fail_created_sync(patched, loose)
        failed = project.write(op_id, title="Hinge pin")
    assert failed["status"] == "error", failed
    return op_id, loose


def _undetermined_with_failed_b2(project: Project, monkeypatch: pytest.MonkeyPatch) -> tuple[str, Path]:
    """A link install of DR-004 killed at its link and saved over by an editor, whose recovery's
    ``UndeterminedReply`` fails its B2: the retry fails with that result ref and the plan in place."""
    _no_rename(monkeypatch)
    _three(project)
    op_id = new_ulid()
    child = Child(project.folder, {"op_id": op_id, "title": "Hinge pin"}, "goal.linked")
    child.wait()
    child.kill()
    _save(project.folder)
    loose = _result_file(project.folder, op_id)
    with monkeypatch.context() as patched:
        _fail_created_sync(patched, loose)
        failed = project.write(op_id, title="Hinge pin")
    assert failed["status"] == "error", failed
    return op_id, loose


@pytest.mark.parametrize(
    "interrupted",
    [_installed_with_failed_b2, _undetermined_with_failed_b2],
    ids=["installed", "undetermined"],
)
def test_a_recovery_whose_result_ref_fails_its_b2_again_keeps_the_plan_and_never_returns_the_reply(
    project: Project, monkeypatch: pytest.MonkeyPatch, interrupted: Any
) -> None:
    """The write's result ref is in place, but its B2 failed. A retry whose recovery finds the ref syncs it again
    before the plan goes: a sync that fails again fails the retry with the plan kept, and once the sync runs, the
    retry gives the write's outcome: the first DR-004, or ``decision.outcome_unknown``. No DR-005 appears."""
    op_id, loose = interrupted(project, monkeypatch)
    assert loose.is_file() and len(pending_paths(project.folder)) == 1

    with monkeypatch.context() as patched:
        attempts = _fail_found_sync(patched, loose)
        retried = project.write(op_id, title="Hinge pin")

    assert (retried["status"], attempts) == ("error", [loose]), retried
    assert len(pending_paths(project.folder)) == 1
    again = project.write(op_id, title="Hinge pin")
    if interrupted is _installed_with_failed_b2:
        assert again["status"] == "ok", again
        installed = hashlib.sha256((project.folder / HINGE).read_bytes()).hexdigest()
        assert (again["payload"]["decision"], again["payload"]["sha256"]) == ("DR-004", installed)
    else:
        assert again["status"] == "refused" and "decision.outcome_unknown" in codes(again), again
    assert pending_paths(project.folder) == []
    assert [name for name in project.decisions() if name.startswith(("DR-004", "DR-005"))] == [
        "DR-004-hinge-pin.md"
    ]
