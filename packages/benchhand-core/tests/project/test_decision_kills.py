# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Decision writes stopped at their pause points in a real process (design-v8.7 §5 Decisions, steps 2, 4 and 5;
bead bhn-gp6tx.13) [INV-1, C-17].

A child forks from the test, builds the server's chain, opens the project and runs one ``record.write_decision``
with a pause point armed (:mod:`benchhand_core.project.pause`). The test acts at that point, then releases the
child or stops it with ``SIGKILL``, which runs no cleanup. A retitle killed after each path of its plan is finished
by ``--resume`` in one copy and by ``--abort`` in another (:func:`~benchhand_core.project.plan.replay`)."""

from __future__ import annotations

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
from benchhand_core.middleware import ServerSession
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.pause import PAUSE_AT, PAUSE_DIR, signal_file
from benchhand_core.project.plan import ABORT, RESUME, Replayed, replay
from benchhand_core.project.ulid import new_ulid
from git_support import plain_git, snapshot

from .decision_support import Inputs, Project, codes, server
from .decision_support import open_project as open_through_chain
from .plan_support import copy, site_at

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
    ``record.write_decision`` call with ``arguments``, with the pause point ``point`` armed."""

    def __init__(self, folder: Path, arguments: dict[str, Any], point: str) -> None:
        self.pauses = folder.parent / f"pauses-{new_ulid()}"
        self.pauses.mkdir()
        self.point = point
        outcome = self.pauses / "outcome.json"
        pid = os.fork()
        if pid == 0:  # the child: run, write the reply, and leave without any of pytest's cleanup
            status = 0
            try:
                os.environ[PAUSE_DIR], os.environ[PAUSE_AT] = str(self.pauses), point
                inputs, chain = server()
                child = Project(chain, inputs.session, folder)
                assert child.call("project.open", {"folder": str(folder)})["status"] == "ok"
                outcome.write_text(json.dumps(child.write(**arguments)))
            except BaseException:
                outcome.write_text(json.dumps({"error": traceback.format_exc()}))
                status = 1
            finally:
                os._exit(status)
        self.pid = pid
        self._outcome = outcome

    def wait(self) -> None:
        ready = signal_file(self.pauses, self.point, "ready")
        deadline = time.monotonic() + _WAIT_SECONDS
        while not ready.exists():
            done, _ = os.waitpid(self.pid, os.WNOHANG)
            if done:
                raise AssertionError(f"the child left before {self.point}: {self._outcome.read_text()}")
            if time.monotonic() > deadline:
                raise AssertionError(f"the child never reached {self.point}")
            time.sleep(0.002)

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
