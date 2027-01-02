# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``version.save``, ``version.list``, ``version.diff`` and ``version.restore`` through the shipped registry, wiring
and chain on the ``mcp`` surface (design-v8.7 §§4, 5, 8; bead bhn-gp6tx.12, M2.11).

The acceptance: create a machine, save, change one parameter, save again; the diff shows the old and new values with
the bump reason, and the first version's snapshot is unchanged. "One parameter" is read both ways here: a part's
parameter, changed with ``record.edit``, and a field of the machine, changed with ``machine.edit``, whose new
snapshot the next save records with ``machine.changed``. The project is a one-part bracket, opened with init in a
repository of its own, and the machine library lives in the test's home folder."""

from __future__ import annotations

import errno
import json
import os
import shutil
import tomllib
from collections.abc import Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_contracts.validation import violations
from benchhand_core.config.limits import ResolvedLimits, resolve_limits
from benchhand_core.config.load import ConfigRead
from benchhand_core.middleware import (
    CallContext,
    CallState,
    Chain,
    Envelope,
    JobServicePort,
    NoJobService,
    ServerSession,
    Surface,
    build_chain,
)
from benchhand_core.middleware.descriptors import defined_flags
from benchhand_core.middleware.digest import arguments_digest
from benchhand_core.project import pending_save, plan, refs, version_diff, version_list, versions
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.pause import signal_file
from benchhand_core.project.plan import ABORT, RESUME, Replayed, replay
from benchhand_core.project.ulid import new_ulid
from benchhand_core.storage import lock
from benchhand_core.storage.lock import hold_store_lock
from benchhand_core.tools import version_store
from git_support import git, plain_git
from project.decision_support import SessionSlot
from project.plan_support import Child, head, intent_exists, site_at
from project.restore_support import restoring
from project.save_support import drop_from_version
from repo_support import CHECKOUT
from wait_support import poll

__all__ = ["plain_git"]  # the autouse fixture, imported so pytest finds it

REPOSITORY = CHECKOUT
FLAGS = defined_flags(REPOSITORY / "packages" / "benchhand" / "src" / "benchhand" / "flags.json")
PART = "parts/P-0001/part.toml"
BRACKET = {
    "benchhand.toml": '[project]\ntitle = "Bracket"\nunits = "mm"\n\n[machines]\nfdm = "h2d"\n',
    "materials.toml": '[petg]\nname = "PETG"\ndensity_g_cm3 = 1.27\n',
    "spec.md": "A bracket.\n",
    PART: (
        'title = "Bracket"\nsupply = "make"\nmaterial = "petg"\nprocess = "fdm"\nmodel = "model.py"\n\n'
        "[parameters]\nwidth = 20.0\n"
    ),
    "parts/P-0001/model.py": "# the bracket's model\n",
}
H2D = {"build_volume_mm": [325, 320, 325], "nozzle_mm": [0.4], "hotend_max_c": 350}
VERSION_DIR = ".benchhand/version/"
_RACE_SECONDS = (
    3.0  # how long the racing restore is given to reach its pause before the lock is taken to hold it back
)


class _SessionSlot(SessionSlot):
    """The chain's session, swapped for each test: the registry holds the slot, so a test's ``project.open`` binds
    that test's session only."""

    @property
    def v8_layout(self) -> bool:
        return self.current.v8_layout


@dataclass
class Inputs:
    """A run's inputs whose home folder and session a test swaps, so the registry and chain are built once."""

    session: _SessionSlot = field(default_factory=_SessionSlot)
    home: Path | None = None
    project_root: Path | None = None
    config_files: tuple[ConfigRead, ...] = ()
    jobs: JobServicePort = field(default_factory=NoJobService)
    config_findings: tuple[Finding, ...] = ()
    environ: Mapping[str, str] = field(default_factory=dict)

    @property
    def limits(self) -> ResolvedLimits:
        return resolve_limits(())

    def config(self) -> BenchhandConfig:
        return BenchhandConfig()

    def report_config(self, call: CallState) -> None:
        return None


@pytest.fixture(scope="module")
def run() -> tuple[Inputs, Chain]:
    inputs = Inputs()
    _registry, chain = build_chain(inputs, defined_flags=FLAGS, enabled_flags=())
    return inputs, chain


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The bracket opened with init in the repository its open creates, which sets ``[git] branch = "always"``, so
    each save moves the branch to its version, before any save."""
    root = tmp_path_factory.mktemp("template") / "bracket"
    root.mkdir()
    for path, text in BRACKET.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")
    assert isinstance(open_project(root.resolve(), init=True), Opened)
    return root.resolve()


@dataclass
class World:
    chain: Chain
    root: Path

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        context = CallContext(
            project_root=self.root,
            session_id="s",
            call_id="c",
            benchhand_version="0.0.0",
            surface=Surface.mcp,
        )
        result: Envelope = self.chain.call(tool, json.dumps(arguments).encode(), context)
        return result.model_dump(mode="json", exclude_none=True)

    def save(self, message: str, op_id: str | None = None) -> dict[str, Any]:
        return self.call("version.save", {"message": message, "op_id": op_id or new_ulid()})

    def edit_part(self, old: str, new: str) -> None:
        read = self.call("record.read", {"path": PART})["payload"]
        assert old in read["text"]
        text = read["text"].replace(old, new)
        edited = self.call("record.edit", {"path": PART, "start": read["sha256"], "text": text})
        assert edited["status"] == "ok", edited

    def version_tree(self, tag: str) -> dict[str, bytes]:
        """Every file under ``.benchhand/version/`` in the tree of the version ``tag``, by its path."""
        repo = pygit2.Repository(str(self.root))
        tree = repo.revparse_single(f"{tag}^{{commit}}").peel(pygit2.Tree)
        files: dict[str, bytes] = {}

        def walk(folder: pygit2.Tree, base: str) -> None:
            for entry in folder:
                path = f"{base}{entry.name}"
                if isinstance(entry, pygit2.Tree):
                    walk(entry, f"{path}/")
                else:
                    files[path] = repo[entry.id].peel(pygit2.Blob).data

        folder = tree[VERSION_DIR.rstrip("/")]
        assert isinstance(folder, pygit2.Tree)
        walk(folder, VERSION_DIR)
        return files


@pytest.fixture
def world(run: tuple[Inputs, Chain], template: Path, tmp_path: Path) -> World:
    """A copy of the template, its repository included, and a home with an empty machine library folder; the
    machine is created through ``machine.new``, as the acceptance has it."""
    inputs, chain = run
    inputs.home = tmp_path / "home"
    inputs.session.current = ServerSession()
    root = tmp_path / "bracket"
    shutil.copytree(template, root, symlinks=True)
    made = World(chain, root.resolve())
    created = made.call("machine.new", {"process": "fdm", "id": "h2d", "fields": H2D})
    assert created["status"] == "ok", created
    return made


def _codes(result: dict[str, Any]) -> list[str]:
    return [finding["code"] for finding in result.get("findings", [])]


def _ok(result: dict[str, Any]) -> dict[str, Any]:
    assert result["status"] == "ok", result
    return result["payload"]


PARAMETER_REASON = {"code": "semver.parameter_changed", "bump": "patch", "subject": "P-0001/width"}
MACHINE_REASON = {"code": "machine.changed", "bump": "patch", "subject": "fdm", "ambiguous": True}


def test_after_a_parameter_change_the_diff_shows_the_old_and_new_value_with_the_bump_reason(
    world: World,
) -> None:
    first = _ok(world.save("the first bracket"))
    world.edit_part("width = 20.0", "width = 22.5")
    second = _ok(world.save("a wider bracket"))

    assert (first["version"], second["version"]) == ("0.1.0", "0.1.1")
    # the branch moved to the version: the disposition's reason is null, as its contract has it, never left out
    assert second["disposition"] == {
        "outcome": "integrated",
        "reason": None,
        "worktree_conflicts": [],
        "recovered": [],
    }
    assert git(world.root, "rev-parse", "HEAD") == second["version_commit"]
    assert second["suggestion"] == {
        "previous": "0.1.0",
        "suggested": "0.1.1",
        "bump": "patch",
        "reasons": [PARAMETER_REASON],
    }
    diff = _ok(world.call("version.diff", {"from": "0.1.0", "to": "0.1.1"}))
    assert diff == {
        "from": {"version": "0.1.0", "version_commit": first["version_commit"]},
        "to": {"version": "0.1.1", "version_commit": second["version_commit"]},
        "changes": [
            {
                "kind": "parameter",
                "key": "P-0001/width",
                "field": "value",
                "op": "changed",
                "before": 20,
                "after": 22.5,
                "reasons": [PARAMETER_REASON],
            }
        ],
        "machines": [],
        "reasons": [PARAMETER_REASON],
        "bump": "patch",
    }


def test_the_first_versions_snapshot_is_unchanged_by_the_second_save(world: World) -> None:
    _ok(world.save("the first bracket"))
    before = world.version_tree("v0.1.0")
    world.edit_part("width = 20.0", "width = 22.5")
    _ok(world.save("a wider bracket"))

    assert world.version_tree("v0.1.0") == before
    parameter = json.loads(before[f"{VERSION_DIR}entities/parameter/P-0001/width.json"])
    assert parameter["value"] == 20
    assert json.loads(before[f"{VERSION_DIR}machines/fdm.json"])["machine"]["hotend_max_c"] == 350


def test_after_a_machine_edit_the_diff_shows_the_snapshot_field_with_machine_changed(world: World) -> None:
    _ok(world.save("the first bracket"))
    snapshot = world.version_tree("v0.1.0")[f"{VERSION_DIR}machines/fdm.json"]
    edited = world.call("machine.edit", {"id": "h2d", "fields": {"hotend_max_c": 300}})
    assert edited["status"] == "ok", edited
    second = _ok(world.save("the printer runs cooler"))

    assert (second["version"], second["suggestion"]["reasons"]) == ("0.1.1", [MACHINE_REASON])
    diff = _ok(world.call("version.diff", {"from": "0.1.0", "to": "0.1.1"}))
    assert (diff["changes"], diff["reasons"], diff["bump"]) == ([], [MACHINE_REASON], "patch")
    assert diff["machines"] == [
        {
            "process": "fdm",
            "field": "hotend_max_c",
            "op": "changed",
            "before": 350,
            "after": 300,
            "reasons": [MACHINE_REASON],
        }
    ]
    assert world.version_tree("v0.1.0")[f"{VERSION_DIR}machines/fdm.json"] == snapshot


def _disk(world: World) -> tuple[str, str, str, bytes, dict[str, tuple[int, int]]]:
    """What a read must leave alone: the repository's loose-object count, every ref (branches, tags and benchhand's),
    ``HEAD``, the index's bytes, and each project file's size and modification time, apart from the audit log every
    call appends to."""
    files = {
        str(path.relative_to(world.root)): (path.stat().st_size, path.stat().st_mtime_ns)
        for path in sorted(world.root.rglob("*"))
        if path.is_file()
        and ".git" not in path.relative_to(world.root).parts
        and ".benchhand/logs" not in path.relative_to(world.root).as_posix()
    }
    head = (world.root / ".git" / "HEAD").read_text(encoding="utf-8")
    index = (world.root / ".git" / "index").read_bytes()
    return git(world.root, "count-objects", "-v"), git(world.root, "for-each-ref"), head, index, files


def test_after_an_unsaved_parameter_edit_the_diff_against_working_shows_the_old_and_new_value(
    world: World,
) -> None:
    first = _ok(world.save("the first bracket"))
    world.edit_part("width = 20.0", "width = 22.5")
    before = _disk(world)

    diff = _ok(world.call("version.diff", {"from": "0.1.0", "to": "@working"}))

    assert diff == {
        "from": {"version": "0.1.0", "version_commit": first["version_commit"]},
        "to": {"version": "@working"},
        "changes": [
            {
                "kind": "parameter",
                "key": "P-0001/width",
                "field": "value",
                "op": "changed",
                "before": 20,
                "after": 22.5,
                "reasons": [PARAMETER_REASON],
            }
        ],
        "machines": [],
        "reasons": [PARAMETER_REASON],
        "bump": "patch",
    }
    assert _disk(world) == before


def test_working_is_either_side_of_the_diff_and_the_values_follow_it(world: World) -> None:
    first = _ok(world.save("the first bracket"))
    world.edit_part("width = 20.0", "width = 22.5")

    diff = _ok(world.call("version.diff", {"from": "@working", "to": "0.1.0"}))

    assert diff["from"] == {"version": "@working"}
    assert diff["to"] == {"version": "0.1.0", "version_commit": first["version_commit"]}
    assert [(each["before"], each["after"]) for each in diff["changes"]] == [(22.5, 20)]


def test_a_working_project_that_is_as_saved_has_no_change_and_no_bump(world: World) -> None:
    _ok(world.save("the first bracket"))

    diff = _ok(world.call("version.diff", {"from": "0.1.0", "to": "@working"}))

    assert (diff["changes"], diff["machines"], diff["reasons"], diff["bump"]) == ([], [], [], None)


def test_after_an_unsaved_machine_edit_the_diff_against_working_shows_the_snapshot_field(
    world: World,
) -> None:
    _ok(world.save("the first bracket"))
    edited = world.call("machine.edit", {"id": "h2d", "fields": {"hotend_max_c": 300}})
    assert edited["status"] == "ok", edited

    diff = _ok(world.call("version.diff", {"from": "0.1.0", "to": "@working"}))

    assert (diff["changes"], diff["reasons"], diff["bump"]) == ([], [MACHINE_REASON], "patch")
    assert diff["machines"] == [
        {
            "process": "fdm",
            "field": "hotend_max_c",
            "op": "changed",
            "before": 350,
            "after": 300,
            "reasons": [MACHINE_REASON],
        }
    ]


def test_a_working_machine_that_does_not_resolve_is_left_out_with_a_warning_never_read_as_removed(
    world: World,
) -> None:
    _ok(world.save("the first bracket"))
    config = world.root / "benchhand.toml"
    config.write_text(config.read_text(encoding="utf-8").replace('fdm = "h2d"', 'fdm = "nowhere"'))

    result = world.call("version.diff", {"from": "0.1.0", "to": "@working"})

    assert result["status"] == "ok", result
    assert result["payload"]["machines"] == [] and result["payload"]["bump"] is None
    assert "version.machine_not_compared" in _codes(result)


def test_a_working_project_a_save_would_refuse_is_that_finding_and_nothing_is_compared(world: World) -> None:
    _ok(world.save("the first bracket"))
    (world.root / PART).write_text("width = [", encoding="utf-8")

    result = world.call("version.diff", {"from": "0.1.0", "to": "@working"})

    assert result["status"] == "error" and "payload" not in result, result
    assert _codes(result) == ["save.invalid"]


def test_a_project_file_that_is_a_link_is_refused_and_never_read_through(world: World) -> None:
    _ok(world.save("the first bracket"))
    (world.root / "elsewhere.toml").write_text((world.root / PART).read_text(encoding="utf-8"))
    (world.root / PART).unlink()
    (world.root / PART).symlink_to("../../elsewhere.toml")

    result = world.call("version.diff", {"from": "0.1.0", "to": "@working"})

    assert (result["status"], _codes(result)) == ("error", ["record.path_refused"])


def test_a_saved_side_that_lost_its_snapshot_is_still_damaged_against_working(world: World) -> None:
    _ok(world.save("the first bracket"))
    drop_from_version(world.root, "v0.1.0", f"{VERSION_DIR}machines/fdm.json")

    result = world.call("version.diff", {"from": "0.1.0", "to": "@working"})

    assert (result["status"], _codes(result)) == ("error", ["version.snapshot_damaged"])


def test_a_saved_version_the_project_has_not_saved_is_unknown_beside_working(world: World) -> None:
    result = world.call("version.diff", {"from": "0.1.0", "to": "@working"})

    assert (result["status"], _codes(result)) == ("error", ["version.unknown"])


# --- the review's regressions (bead bhn-gp6tx.20, fix 1) ----------------------------------------------------------


def _config(world: World) -> Path:
    return world.root / "benchhand.toml"


def _append_config(world: World, text: str) -> None:
    config = _config(world)
    config.write_text(f"{config.read_text(encoding='utf-8')}\n{text}", encoding="utf-8")


@pytest.mark.parametrize("names", [("0.1.0", "@working"), ("@working", "0.1.0")], ids=["to", "from"])
def test_a_saved_side_that_lost_its_snapshot_is_damaged_though_the_working_machine_does_not_resolve(
    world: World, names: tuple[str, str]
) -> None:
    """The working machine doesn't resolve, so its comparison is left out; the saved side's snapshot is still
    read and checked, so the lost one is damage, never no change (fix 1, P1 1)."""
    _ok(world.save("the first bracket"))
    drop_from_version(world.root, "v0.1.0", f"{VERSION_DIR}machines/fdm.json")
    config = _config(world)
    config.write_text(config.read_text(encoding="utf-8").replace('fdm = "h2d"', 'fdm = "nowhere"'))

    result = world.call("version.diff", {"from": names[0], "to": names[1]})

    assert (result["status"], _codes(result), "payload" in result) == (
        "error",
        ["version.snapshot_damaged"],
        False,
    )


@pytest.mark.parametrize("target", ["missing", "spec.md"], ids=["dangling", "to-a-file"])
def test_a_parts_folder_swapped_for_a_link_to_no_folder_is_refused_never_read_as_every_part_removed(
    world: World, target: str
) -> None:
    _ok(world.save("the first bracket"))
    (world.root / "parts").rename(world.root / "elsewhere")
    (world.root / "parts").symlink_to(target)

    result = world.call("version.diff", {"from": "0.1.0", "to": "@working"})

    assert (result["status"], _codes(result), "payload" in result) == (
        "error",
        ["record.path_refused"],
        False,
    )
    assert result["findings"][0]["path"] == "parts"


def test_a_diff_of_working_while_a_restore_is_interrupted_is_write_interrupted_and_changes_nothing(
    world: World,
) -> None:
    """A restore killed with a file in its slot leaves a tree that is neither side of it: the live read is refused,
    never compared, and the intent, refs, index and files stay as the kill left them (fix 1, P1 3)."""
    _two_versions(world)
    point = "displaced(parts/P-0001/part.toml)"
    child = Child(world.root, restoring("0.1.0", new_ulid()), [point])
    child.wait_for(point)
    child.kill()
    before = _disk(world)

    result = world.call("version.diff", {"from": "0.1.0", "to": "@working"})

    assert (result["status"], _codes(result), "payload" in result) == ("error", ["write.interrupted"], False)
    assert (intent_exists(world.root), _disk(world)) == (True, before)


def test_while_a_restore_is_interrupted_the_guide_names_write_replay_resume_until_the_replay_finishes_it(
    world: World,
) -> None:
    """Every benchhand write waits for an interrupted plan, so the guide's next action is its replay, with resume, the
    default guidance, and the stage guide's first step once the replay finished it (M2.R seam)."""
    _two_versions(world)
    point = f"displaced({PART})"
    child = Child(world.root, restoring("0.1.0", new_ulid()), [point])
    child.wait_for(point)
    child.kill()
    assert world.call("project.open", {"folder": str(world.root)})["status"] == "ok"

    interrupted = world.call("flow.guide", {})
    replayed = world.call("write.replay", {"direction": "resume"})
    after = world.call("flow.guide", {})

    assert [(a["tool"], a["arguments"], a["needs_user"]) for a in interrupted["next_actions"]] == [
        ("write.replay", {"direction": "resume"}, False)
    ]
    assert (replayed["status"], intent_exists(world.root)) == ("ok", False)
    assert [a["tool"] for a in after["next_actions"]] == ["env.doctor"]


def _guided(result: dict[str, Any]) -> list[tuple[str, dict[str, Any], bool]]:
    return [(a["tool"], a["arguments"], a["needs_user"]) for a in result.get("next_actions", [])]


def _restore_killed_at_displace(world: World) -> None:
    point = f"displaced({PART})"
    child = Child(world.root, restoring("0.1.0", new_ulid()), [point])
    child.wait_for(point)
    child.kill()


def test_a_restore_whose_abort_was_killed_after_its_result_is_guided_to_abort_which_puts_its_start_back(
    world: World,
) -> None:
    """Three processes: a restore killed once the part is displaced, a ``write.replay`` abort killed once it stored
    its reply, then a new open. The stored abort fixes the direction, so the guide names abort, never resume; that
    call clears the intent and puts the bytes the restore found back, with ``<W>/head`` at its start."""
    _, _, second = _two_versions(world)
    before = (world.root / PART).read_bytes()
    _restore_killed_at_displace(world)
    aborting = Child(world.root, lambda site: replay(site, ABORT), ["result.created"])
    aborting.wait_for("result.created")
    aborting.kill()
    opened = world.call("project.open", {"folder": str(world.root)})
    assert opened["status"] == "ok", opened

    guided = world.call("flow.guide", {})
    [(tool, arguments, needs_user)] = _guided(guided)
    followed = world.call(tool, arguments)

    assert (tool, arguments, needs_user) == ("write.replay", {"direction": "abort"}, False)
    assert (guided["status"], _codes(guided)) == ("ok", ["write.result_recorded"])
    assert (followed["status"], intent_exists(world.root)) == ("ok", False), followed
    assert ((world.root / PART).read_bytes(), head(world.root)) == (before, second["version_commit"])
    assert [a["tool"] for a in world.call("flow.guide", {})["next_actions"]] == ["env.doctor"]


@pytest.mark.parametrize(
    ("point", "expected", "refusals"),
    [
        (
            f"displaced({PART})",
            [("write.replay", {"direction": "abort"}, True)],
            ["write.checkout_changed"],
        ),
        ("head.moved", [], ["write.checkout_changed", "write.result_recorded"]),
    ],
    ids=["before-its-result", "after-its-result"],
)
def test_after_git_switch_the_guide_never_names_resume_for_an_interrupted_restore(
    world: World, point: str, expected: list[tuple[str, dict[str, Any], bool]], refusals: list[str]
) -> None:
    """Resume after ``git switch`` is ``write.checkout_changed``: the guide names abort, which goes back on the
    user's write, so it needs the user, and once the restore stored its resume, which abort can't reverse, it names
    no action and gives both refusals."""
    _two_versions(world)
    child = Child(world.root, restoring("0.1.0", new_ulid()), [point])
    child.wait_for(point)
    child.kill()
    git(world.root, "switch", "-q", "-c", "elsewhere")
    assert world.call("project.open", {"folder": str(world.root)})["status"] == "ok"
    disk = _disk(world)

    guided = world.call("flow.guide", {})

    assert (guided["status"], _guided(guided), _codes(guided)) == ("ok", expected, refusals)
    assert (_disk(world), intent_exists(world.root)) == (disk, True)
    texts = [finding["message"] for finding in guided["findings"]]
    texts += [action["reason"] for action in guided["next_actions"]]
    # Once the restore stored its resume, abort can't run, so nothing the guide gives says to abort (fix2, P1).
    assert expected or not [text for text in texts if "--abort" in text], texts


def test_a_restore_that_starts_and_finishes_during_the_capture_never_reads_as_a_part_removed(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A restore to 0.1.0 starts as the live capture begins and runs to its end before the diff's second look at
    the intent. It has the part's file displaced while the capture walks, so a lock-free read sees the part gone
    and no intent left after. The diff holds the project's store lock for the capture, so the restore waits for it
    (or the diff refuses with ``storage.busy``): the part is never reported removed (fix 2, P0)."""
    _two_versions(world)
    point = f"displaced({PART})"
    real = version_diff.project_files
    child: list[Child] = []
    ran: list[bool] = []

    def racing(*arguments: Any) -> Any:
        restore = Child(world.root, restoring("0.1.0", new_ulid()), [point])
        child.append(restore)
        ready = signal_file(restore.pauses, point, "ready")
        poll(ready.exists, _RACE_SECONDS)  # a restore the lock holds back never gets there
        read = real(*arguments)
        if ready.exists():
            restore.release(point)
            ran.append(bool(restore.finish()["finished"]))
        return read

    monkeypatch.setattr(version_diff, "project_files", racing)

    result = world.call("version.diff", {"from": "0.1.0", "to": "@working"})

    if not ran:  # the lock held the restore back until the diff let go of it
        child[0].release(point)
        assert child[0].finish()["finished"]
    changes = result.get("payload", {}).get("changes", [])
    assert [change for change in changes if change["op"] == "removed"] == []
    assert (result["status"], _codes(result)) in [("ok", []), ("error", ["storage.busy"])]
    assert ran in ([], [True])


def test_a_diff_of_working_beside_a_held_store_lock_is_storage_busy_and_a_saved_diff_is_not(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The live read waits for the project's store lock and refuses past its wait with the lock's finding; a diff
    of two saved versions takes no lock, so it reads on while a restore or a save holds it."""
    _two_versions(world)
    monkeypatch.setattr(lock, "LOCK_WAIT_SECONDS", 0.2)
    site = site_at(world.root)

    with hold_store_lock(site.store.common_dir, site.project_id):
        busy = world.call("version.diff", {"from": "0.1.0", "to": "@working"})
        saved = world.call("version.diff", {"from": "0.1.0", "to": "0.1.1"})

    assert (busy["status"], _codes(busy), "payload" in busy) == ("error", ["storage.busy"], False)
    assert (saved["status"], _codes(saved)) == ("ok", [])
    assert _ok(world.call("version.diff", {"from": "0.1.0", "to": "@working"}))["changes"]


@pytest.mark.parametrize(
    ("damage", "code"),
    [("unlink", "record.missing"), ("link", "save.input_outside")],
    ids=["missing", "a link"],
)
def test_a_declared_build_input_a_save_would_refuse_is_that_finding_against_working(
    world: World, damage: str, code: str
) -> None:
    """``[build.inputs]`` names a font no entity holds: deleting it, or replacing it with a link, is what a save
    refuses, so the diff gives that finding, never no change (fix 1, P1 4)."""
    _append_config(world, '[build.inputs]\nfont = "assets/font.ttf"\n')
    (world.root / "assets").mkdir()
    font = world.root / "assets" / "font.ttf"
    font.write_bytes(b"\x00\x01")
    (world.root / "assets" / "other.ttf").write_bytes(b"\x00\x02")
    _ok(world.save("the first bracket"))
    font.unlink()
    if damage == "link":
        font.symlink_to("other.ttf")

    result = world.call("version.diff", {"from": "0.1.0", "to": "@working"})

    assert (result["status"], _codes(result), "payload" in result) == ("error", [code], False)
    assert result["findings"][0]["subject"] == "font"


DECISION = (
    '+++\nid = "DR-001"\ntitle = "Print the bracket"\nstatus = "proposed"\ndate = "2026-12-22"\n+++\n'
    "The bracket is printed.\n"
)


def _decisions(diff: dict[str, Any]) -> list[dict[str, Any]]:
    return [change for change in diff["changes"] if change["kind"] == "decision"]


def test_a_project_file_only_the_saved_config_makes_source_is_kept_against_working_as_the_next_save_keeps_it(
    world: World,
) -> None:
    """``decisions/custom.md`` is source through ``[source] extra`` alone; with the rule dropped and the file as it
    was, the next save still keeps it from the last version's rules, so the diff shows no decision removed, and the
    saved-to-saved diff agrees (fix 1, P1 5)."""
    config = _config(world)
    plain = config.read_text(encoding="utf-8")
    _append_config(world, '[source]\nextra = ["decisions/custom.md"]\n')
    (world.root / "decisions").mkdir()
    (world.root / "decisions" / "custom.md").write_text(DECISION, encoding="utf-8")
    _ok(world.save("the first bracket"))
    assert f"{VERSION_DIR}entities/decision/DR-001.json" in world.version_tree("v0.1.0")
    config.write_text(plain, encoding="utf-8")

    working = _ok(world.call("version.diff", {"from": "0.1.0", "to": "@working"}))

    assert _decisions(working) == []
    world.edit_part("width = 20.0", "width = 22.5")
    _ok(world.save("a wider bracket"))
    saved = _ok(world.call("version.diff", {"from": "0.1.0", "to": "0.1.1"}))
    assert _decisions(saved) == []
    assert f"{VERSION_DIR}entities/decision/DR-001.json" in world.version_tree("v0.1.1")


def test_working_against_itself_is_read_once_and_has_no_change(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An editor write right after the first read can't make ``@working`` differ from itself (fix 1, P1 6)."""
    _ok(world.save("the first bracket"))
    real = version_diff.project_files
    reads: list[object] = []

    def editing(*arguments: Any) -> Any:
        read = real(*arguments)
        reads.append(read)
        part = world.root / PART
        part.write_text(
            part.read_text(encoding="utf-8").replace("width = 20.0", "width = 22.5"), encoding="utf-8"
        )
        return read

    monkeypatch.setattr(version_diff, "project_files", editing)

    diff = _ok(world.call("version.diff", {"from": "@working", "to": "@working"}))

    assert (len(reads), diff["changes"], diff["machines"], diff["reasons"], diff["bump"]) == (
        1,
        [],
        [],
        [],
        None,
    )
    assert diff["from"] == diff["to"] == {"version": "@working"}


def test_a_config_that_names_another_project_by_the_time_of_the_read_is_project_changed(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``benchhand.toml`` is replaced by one with another project id between the open and the read: the read is
    never credited to the opened project (fix 1, P1 7)."""
    _ok(world.save("the first bracket"))
    real = version_diff.project_files
    project = BenchhandConfig.model_validate(
        tomllib.loads(_config(world).read_text(encoding="utf-8"))
    ).project
    opened_id = None if project is None else project.id
    assert opened_id is not None

    def switching(*arguments: Any) -> Any:
        config = _config(world)
        config.write_text(config.read_text(encoding="utf-8").replace(opened_id, new_ulid()), encoding="utf-8")
        return real(*arguments)

    monkeypatch.setattr(version_diff, "project_files", switching)

    result = world.call("version.diff", {"from": "0.1.0", "to": "@working"})

    assert (result["status"], _codes(result), "payload" in result) == ("error", ["project.changed"], False)


def test_working_entity_documents_past_the_count_a_version_is_read_under_are_too_large(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The working side's entity documents are held to the caps a saved version's are read under (fix 1, P2)."""
    monkeypatch.setattr(versions, "DOCUMENTS_CAP", 1)

    result = world.call("version.diff", {"from": "@working", "to": "@working"})

    assert (result["status"], _codes(result), "payload" in result) == ("error", ["record.too_large"], False)


SIDE = "https://benchhand.dev/contracts/version/diff.schema.json#/$defs/DiffSide"


@pytest.mark.parametrize(
    ("side", "valid"),
    [
        ({"version": "0.1.0", "version_commit": "a" * 40}, True),
        ({"version": "@working"}, True),
        ({"version": "0.1.0"}, False),
        ({"version": "@working", "version_commit": "a" * 40}, False),
    ],
    ids=["saved", "working", "saved-with-no-commit", "working-with-a-commit"],
)
def test_a_diff_side_is_a_saved_version_with_its_commit_or_working_with_none(
    side: dict[str, str], valid: bool
) -> None:
    assert (violations(SIDE, side) == []) is valid


def test_version_list_gives_each_version_with_its_summary_and_bump_and_the_one_the_next_save_follows(
    world: World,
) -> None:
    first = _ok(world.save("the first bracket"))
    world.edit_part("width = 20.0", "width = 22.5")
    second = _ok(world.save("a wider bracket"))

    listed = world.call("version.list", {})

    assert listed["findings"] == []
    versions = _ok(listed)["versions"]
    assert [
        (
            each["version"],
            each["tag"],
            each["version_commit"],
            each["previous"],
            each["summary"],
            each["author"],
        )
        for each in versions
    ] == [
        ("0.1.0", "v0.1.0", first["version_commit"], None, "the first bracket", "agent"),
        ("0.1.1", "v0.1.1", second["version_commit"], "0.1.0", "a wider bracket", "agent"),
    ]
    assert "bump" not in versions[0]
    assert versions[1]["bump"] == {"suggested": "patch", "chosen": "patch", "reasons": 1}  # bead bhn-bpgpx
    assert (_ok(listed)["previous"], _ok(listed)["total"]) == ("0.1.1", 2)


def test_version_list_of_a_project_with_no_version_is_empty(world: World) -> None:
    assert _ok(world.call("version.list", {})) == {"versions": [], "total": 0, "previous": None}


def test_a_save_retried_with_its_op_id_returns_the_first_reply_and_makes_no_second_version(
    world: World,
) -> None:
    op_id = new_ulid()
    first = _ok(world.save("the first bracket", op_id))
    world.edit_part("width = 20.0", "width = 22.5")

    again = _ok(world.save("the first bracket", op_id))

    assert again == {**first, "retried": True}
    assert first["retried"] is False
    assert git(world.root, "tag", "--list") == "v0.1.0"


def test_a_save_with_nothing_changed_is_save_no_change_and_makes_no_version(world: World) -> None:
    _ok(world.save("the first bracket"))

    result = world.save("nothing new")

    assert (result["status"], _codes(result)[0]) == ("error", "save.no_change")
    assert git(world.root, "tag", "--list") == "v0.1.0"


def test_a_save_whose_message_is_only_white_space_is_refused_before_anything_is_written(world: World) -> None:
    result = world.save("\u00a0\u2003")

    assert (result["status"], _codes(result)) == ("error", ["chain.validation.argument_invalid"])
    assert git(world.root, "tag", "--list") == ""


def test_a_diff_naming_a_version_the_project_has_not_saved_is_version_unknown(world: World) -> None:
    _ok(world.save("the first bracket"))

    result = world.call("version.diff", {"from": "0.1.0", "to": "0.2.0"})

    assert (result["status"], _codes(result)) == ("error", ["version.unknown"])


def test_version_restore_puts_the_first_versions_files_back_and_a_retry_returns_the_same_reply(
    world: World,
) -> None:
    first = _ok(world.save("the first bracket"))
    world.edit_part("width = 20.0", "width = 22.5")
    _ok(world.save("a wider bracket"))
    op_id = new_ulid()

    restored = _ok(world.call("version.restore", {"version": "0.1.0", "op_id": op_id}))

    assert restored == {"direction": "resume", "to": first["version_commit"], "version": "0.1.0"}
    assert (world.root / PART).read_text(encoding="utf-8") == BRACKET[PART]
    again = world.call("version.restore", {"version": "0.1.1", "op_id": op_id})
    assert _ok(again) == restored
    assert (world.root / PART).read_text(encoding="utf-8") == BRACKET[PART]


def test_version_restore_of_a_version_the_project_has_not_saved_changes_nothing(world: World) -> None:
    result = world.call("version.restore", {"version": "0.1.0", "op_id": new_ulid()})

    assert (result["status"], _codes(result)) == ("error", ["restore.version_unknown"])
    assert (world.root / PART).read_text(encoding="utf-8") == BRACKET[PART]


# --- the review's regressions (bead bhn-gp6tx.12, fix 1) ----------------------------------------------------------


def _refs(world: World) -> str:
    return git(world.root, "for-each-ref", "refs/benchhand/")


def _two_versions(world: World) -> tuple[dict[str, Any], str, dict[str, Any]]:
    """0.1.0, then 0.1.1 after a parameter change with the same printer: the first payload, the op_id of the
    second save and its payload."""
    first = _ok(world.save("the first bracket"))
    world.edit_part("width = 20.0", "width = 22.5")
    op_id = new_ulid()
    return first, op_id, _ok(world.save("a wider bracket", op_id))


def _fault(point: str, number: int, text: str) -> AbstractContextManager[None]:
    def hook(name: str) -> None:
        if name == point:
            raise OSError(number, text)

    return fault_hook(hook)


def test_a_restore_retried_before_the_replay_of_its_kill_after_the_result_is_interrupted(
    world: World,
) -> None:
    """Killed after its result and before ``<W>/head`` moved and the intent went: the retry with its op_id is an
    error, write.interrupted, and moves nothing; once --resume finished it, the same op_id is ok, to T."""
    first = _ok(world.save("the first bracket"))
    world.edit_part("width = 20.0", "width = 22.5")
    _ok(world.save("a wider bracket"))
    op_id = new_ulid()
    child = Child(world.root, restoring("0.1.0", op_id), ["result.created"])
    child.wait_for("result.created")
    child.kill()
    d = head(world.root)
    refs = _refs(world)

    early = world.call("version.restore", {"version": "0.1.0", "op_id": op_id})

    assert (early["status"], _codes(early)) == ("error", ["write.interrupted"])
    assert (head(world.root), intent_exists(world.root), _refs(world)) == (d, True, refs)
    resumed = replay(site_at(world.root), RESUME)
    assert isinstance(resumed, Replayed) and resumed.finished, resumed
    again = _ok(world.call("version.restore", {"version": "0.1.0", "op_id": op_id}))
    assert again == {"direction": "resume", "to": first["version_commit"], "version": "0.1.0"}
    assert (head(world.root), intent_exists(world.root)) == (first["version_commit"], False)


def test_a_restore_whose_intent_delete_failed_its_sync_is_an_error_until_a_retry_syncs_it(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """EIO at the B2 of the intent's delete, after the ref is gone: the call is an error with ``<W>/head`` at T and no
    intent. A retry with the fault still there runs that B2 again and is the error too; once the fault is gone, the
    retry is the first reply, to T, and no ref moves (ADR-0032 decision 23)."""
    first, _, _ = _two_versions(world)
    op_id = new_ulid()
    barriers: list[str] = []
    real = refs.sync_deleted

    def failing(store: Any, name: str) -> None:
        if name.endswith("/intent"):
            barriers.append(name)
            raise refs.RefSyncError(name, False, OSError(errno.EIO, "Input/output error"))
        real(store, name)

    for module in (refs, plan):  # delete_ref's own B2, and the retry's
        monkeypatch.setattr(module, "sync_deleted", failing, raising=False)
    restoring_it = {"version": "0.1.0", "op_id": op_id}

    failed = world.call("version.restore", restoring_it)

    assert (failed["status"], _codes(failed)) == ("error", ["store.sync_failed"]), failed
    assert (head(world.root), intent_exists(world.root), len(barriers)) == (first["version_commit"], False, 1)
    refs_after = _refs(world)
    still = world.call("version.restore", restoring_it)
    assert (still["status"], _codes(still), len(barriers)) == ("error", ["store.sync_failed"], 2), still
    monkeypatch.undo()
    again = _ok(world.call("version.restore", restoring_it))
    assert again == {"direction": "resume", "to": first["version_commit"], "version": "0.1.0"}
    assert (head(world.root), _refs(world)) == (first["version_commit"], refs_after)


def test_a_restore_retried_after_an_abort_gives_the_abort_and_its_draft(world: World) -> None:
    _ok(world.save("the first bracket"))
    world.edit_part("width = 20.0", "width = 22.5")
    _ok(world.save("a wider bracket"))
    op_id = new_ulid()
    point = "displaced(parts/P-0001/part.toml)"
    child = Child(world.root, restoring("0.1.0", op_id), [point])
    child.wait_for(point)
    child.kill()
    aborted = replay(site_at(world.root), ABORT)
    assert isinstance(aborted, Replayed) and aborted.finished, aborted

    retried = world.call("version.restore", {"version": "0.1.0", "op_id": op_id})

    assert (retried["status"], _codes(retried)) == ("error", ["restore.aborted"])
    assert retried["payload"] == {"direction": "abort", "to": aborted.to, "version": None}
    assert "width = 22.5" in (world.root / PART).read_text(encoding="utf-8")


def test_a_restore_retried_after_its_tag_was_deleted_still_names_its_version(world: World) -> None:
    first, _, _ = _two_versions(world)
    op_id = new_ulid()
    restored = _ok(world.call("version.restore", {"version": "0.1.0", "op_id": op_id}))
    git(world.root, "tag", "-d", "v0.1.0")

    again = world.call("version.restore", {"version": "0.1.0", "op_id": op_id})

    assert (
        _ok(again) == restored == {"direction": "resume", "to": first["version_commit"], "version": "0.1.0"}
    )


def test_enospc_before_the_commit_point_is_an_error_with_published_false_and_no_tag(world: World) -> None:
    with _fault("step5.objects", errno.ENOSPC, "No space left on device"):
        result = world.save("the first bracket")

    assert (result["status"], _codes(result)[0], result["payload"]) == (
        "error",
        "save.write_failed",
        {"published": False},
    )
    assert git(world.root, "tag", "--list") == ""


def test_eio_after_the_commit_point_is_published_and_a_retry_returns_the_same_tag_object(
    world: World,
) -> None:
    op_id = new_ulid()
    with _fault("step8.recorded", errno.EIO, "Input/output error"):
        result = world.save("the first bracket", op_id)

    assert (result["status"], _codes(result)[0], result["payload"]) == (
        "error",
        "save.write_failed",
        {"published": True},
    )
    assert git(world.root, "tag", "--list") == "v0.1.0"
    tag_object = git(world.root, "rev-parse", "refs/tags/v0.1.0")
    retried = _ok(world.save("the first bracket", op_id))
    assert (retried["version"], retried["tag_object"], retried["retried"], retried["published"]) == (
        "0.1.0",
        tag_object,
        True,
        True,
    )
    assert git(world.root, "tag", "--list") == "v0.1.0"


def test_a_save_whose_record_delete_failed_its_sync_is_an_error_until_a_retry_syncs_it(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """EIO at the B2 of ``<W>/pending-save``'s delete, after the ref is gone: the save's own HEAD.lock is still
    there, so a retry with the fault still there settles it, runs that B2 again and is the error too; once the
    fault is gone, the retry is the first save's tag object, and no ref moves (ADR-0032 decision 23)."""
    op_id = new_ulid()
    barriers: list[str] = []
    real = refs.sync_deleted

    def failing(store: Any, name: str) -> None:
        if name.endswith("/pending-save"):
            barriers.append(name)
            raise refs.RefSyncError(name, False, OSError(errno.EIO, "Input/output error"))
        real(store, name)

    for module in (refs, pending_save):  # delete_ref's own B2, and the settlement's
        monkeypatch.setattr(module, "sync_deleted", failing)

    failed = world.save("the first bracket", op_id)

    assert (failed["status"], _codes(failed), failed["payload"], len(barriers)) == (
        "error",
        ["store.sync_failed"],
        {"published": True},
        1,
    ), failed
    tag_object, refs_after = git(world.root, "rev-parse", "refs/tags/v0.1.0"), _refs(world)
    still = world.save("the first bracket", op_id)
    assert (still["status"], _codes(still), len(barriers)) == ("error", ["store.sync_failed"], 2), still
    monkeypatch.undo()
    again = _ok(world.save("the first bracket", op_id))
    assert (again["tag_object"], again["retried"]) == (tag_object, True)
    assert (git(world.root, "tag", "--list"), _refs(world)) == ("v0.1.0", refs_after)


def test_a_save_retried_after_its_tag_was_deleted_is_result_stale_and_makes_no_tag(world: World) -> None:
    _, op_id, _ = _two_versions(world)
    git(world.root, "tag", "-d", "v0.1.1")
    head_before, refs = git(world.root, "rev-parse", "HEAD"), _refs(world)

    result = world.save("a wider bracket", op_id)

    assert (result["status"], _codes(result), result["payload"]) == (
        "error",
        ["save.result_stale"],
        {"published": False},
    )
    assert git(world.root, "tag", "--list") == "v0.1.0"
    assert (git(world.root, "rev-parse", "HEAD"), _refs(world)) == (head_before, refs)


def test_a_save_under_a_restores_op_id_is_refused_before_any_tag(world: World) -> None:
    _two_versions(world)
    op_id = new_ulid()
    _ok(world.call("version.restore", {"version": "0.1.0", "op_id": op_id}))
    world.edit_part("width = 20.0", "width = 25.0")
    tags, refs = git(world.root, "tag", "--list"), _refs(world)

    result = world.save("a still wider bracket", op_id)

    assert (result["status"], _codes(result), result["payload"]) == (
        "error",
        ["write.record_invalid"],
        {"published": False},
    )
    assert (git(world.root, "tag", "--list"), _refs(world)) == (tags, refs)


@pytest.mark.parametrize(
    ("path", "code"),
    [
        (f"{VERSION_DIR}machines/fdm.json", "version.snapshot_damaged"),
        (f"{VERSION_DIR}entities/parameter/P-0001/width.json", "version.entities_damaged"),
    ],
    ids=["snapshot", "entity document"],
)
def test_a_diff_of_a_version_that_lost_a_file_its_manifest_names_is_damaged_never_equal(
    world: World, path: str, code: str
) -> None:
    _two_versions(world)
    drop_from_version(world.root, "v0.1.1", path)

    result = world.call("version.diff", {"from": "0.1.0", "to": "0.1.1"})

    assert (result["status"], _codes(result)) == ("error", [code])


def test_an_op_id_past_128_bits_is_refused_at_op_id_before_the_body(world: World) -> None:
    for tool, arguments in (
        ("version.save", {"message": "a save"}),
        ("version.restore", {"version": "0.1.0"}),
    ):
        result = world.call(tool, {**arguments, "op_id": "8" + "0" * 25})
        assert (result["status"], _codes(result)) == ("error", ["chain.validation.argument_invalid"]), result
        assert result["findings"][0]["argument"]["pointer"] == "/op_id", result


def test_a_version_of_33_characters_is_refused_at_its_argument_and_one_of_32_is_saved(world: World) -> None:
    """``version.save``'s ``version`` holds at most 32 characters, the most a sheet's revision holds."""
    before = _all_refs(world)

    refused = world.call(
        "version.save", {"message": "a save", "op_id": new_ulid(), "version": "2.0." + "9" * 29}
    )
    assert (refused["status"], _codes(refused)) == ("error", ["chain.validation.argument_invalid"]), refused
    assert refused["findings"][0]["argument"]["pointer"] == "/version", refused
    assert _all_refs(world) == before

    kept = world.call(
        "version.save", {"message": "a save", "op_id": new_ulid(), "version": "2.0." + "9" * 28}
    )
    assert _ok(kept)["version"] == "2.0." + "9" * 28


def test_the_audit_digest_of_a_save_or_a_restore_leaves_the_op_id_out() -> None:
    registry, _chain = build_chain(Inputs(), defined_flags=FLAGS, enabled_flags=())
    listed = registry.view(Surface.mcp)
    for tool, arguments in (
        ("version.save", {"message": "a save"}),
        ("version.restore", {"version": "0.1.0"}),
    ):
        key = listed[tool].idempotency_key
        digests = {arguments_digest({**arguments, "op_id": new_ulid()}, key) for _ in range(2)}
        assert len(digests) == 1, tool


def test_version_list_past_its_cap_lists_the_newest_and_names_how_many_it_left_out(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _two_versions(world)
    world.edit_part("width = 22.5", "width = 25.0")
    _ok(world.save("a still wider bracket"))
    monkeypatch.setattr(version_list, "LISTED_CAP", 2)

    listed = world.call("version.list", {})

    assert [each["version"] for each in _ok(listed)["versions"]] == ["0.1.1", "0.1.2"]
    assert (_codes(listed), _ok(listed)["previous"]) == (["version.list_capped"], "0.1.2")


# --- what isn't a file where the record keeps one (beads bhn-5pxe2, bhn-m4tnt) -------------------------------------


def _all_refs(world: World) -> str:
    return git(world.root, "for-each-ref", "refs/")


def _damage(world: World, path: str, how: str) -> None:
    """Put a folder, a FIFO or a link to ``elsewhere.toml`` where the file ``path`` was."""
    target = world.root / path
    target.unlink()
    if how == "folder":
        target.mkdir()
        (target / "notes.txt").write_text("a file inside the folder\n", encoding="utf-8")
    elif how == "fifo":
        os.mkfifo(target)
    else:
        target.symlink_to(world.root / "elsewhere.toml")


@pytest.mark.parametrize("how", ["folder", "fifo"])
@pytest.mark.parametrize("path", [PART, "parts/P-0001/model.py", "materials.toml", "spec.md"])
def test_a_saved_file_that_became_a_folder_or_a_fifo_is_refused_never_saved_as_absent(
    world: World, path: str, how: str
) -> None:
    _ok(world.save("the first bracket"))
    _damage(world, path, how)
    refs = _all_refs(world)

    result = world.save("the bracket without its file")

    assert result["status"] == "error", result
    assert [(each["code"], each["path"]) for each in result["findings"]] == [("record.path_refused", path)]
    assert _all_refs(world) == refs
    assert [each["version"] for each in _ok(world.call("version.list", {}))["versions"]] == ["0.1.0"]


@pytest.mark.parametrize("ignored", [False, True])
@pytest.mark.parametrize("how", ["folder", "fifo"])
def test_a_saved_glob_file_that_became_a_folder_or_a_fifo_is_refused_never_saved_as_absent(
    world: World, how: str, ignored: bool
) -> None:
    path = "assets/notes.txt"
    (world.root / "assets").mkdir()
    (world.root / path).write_text("the bracket's notes\n", encoding="utf-8")
    _ok(world.save("the first bracket"))
    _damage(world, path, how)
    if ignored:  # a rule hides it now: still never taken as deleted while something else sits there
        with (world.root / ".gitignore").open("a", encoding="utf-8") as rules:
            rules.write(f"/{path}\n")
    refs = _all_refs(world)

    result = world.save("the bracket without its notes")

    assert result["status"] == "error", result
    assert [(each["code"], each["path"]) for each in result["findings"]] == [("record.path_refused", path)]
    assert _all_refs(world) == refs
    assert [each["version"] for each in _ok(world.call("version.list", {}))["versions"]] == ["0.1.0"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root searches a folder whatever its mode")
def test_a_saved_glob_file_replaced_by_a_folder_below_an_ignored_unsearchable_folder_is_unreadable_never_absent(
    world: World,
) -> None:
    folder = world.root / "assets" / "private"
    folder.mkdir(parents=True)
    (folder / "notes.txt").write_text("the bracket's notes\n", encoding="utf-8")
    _ok(world.save("the first bracket"))
    (folder / "notes.txt").unlink()
    (folder / "notes.txt").mkdir()
    with (world.root / ".gitignore").open("a", encoding="utf-8") as rules:
        rules.write("/assets/private/\n")
    refs = _all_refs(world)
    folder.chmod(0)
    try:
        result = world.save("the bracket without its notes")
    finally:
        folder.chmod(0o755)

    assert result["status"] == "error", result
    assert [each["code"] for each in result["findings"]] == ["record.unreadable"]
    assert _all_refs(world) == refs
    assert [each["version"] for each in _ok(world.call("version.list", {}))["versions"]] == ["0.1.0"]


def test_a_new_folder_that_only_matches_a_glob_is_saved(world: World) -> None:
    _ok(world.save("the first bracket"))
    (world.root / "assets" / "photos").mkdir(parents=True)
    (world.root / "assets" / "photos" / "side.txt").write_text("a side view\n", encoding="utf-8")

    _ok(world.save("the bracket with photos"))


def test_a_folder_named_as_a_record_file_the_project_never_held_is_refused(world: World) -> None:
    (world.root / "interfaces.toml").mkdir()
    refs = _all_refs(world)

    result = world.save("the first bracket")

    assert result["status"] == "error", result
    assert [(each["code"], each["path"]) for each in result["findings"]] == [
        ("record.path_refused", "interfaces.toml")
    ]
    assert _all_refs(world) == refs


@pytest.mark.parametrize("path", [PART, "materials.toml"])
def test_a_project_file_that_became_a_link_is_refused_by_the_save_and_writes_nothing(
    world: World, path: str
) -> None:
    _ok(world.save("the first bracket"))
    (world.root / "elsewhere.toml").write_text((world.root / path).read_text(encoding="utf-8"))
    _damage(world, path, "link")
    refs = _all_refs(world)

    result = world.save("the bracket through a link")

    assert result["status"] == "error", result
    assert [(each["code"], each["path"]) for each in result["findings"]] == [("record.path_refused", path)]
    assert _all_refs(world) == refs


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
@pytest.mark.parametrize("path", [PART, "materials.toml"])
def test_record_edit_of_an_unreadable_file_is_record_unreadable_and_writes_nothing(
    world: World, path: str
) -> None:
    read = _ok(world.call("record.read", {"path": path}))
    target = world.root / path
    benchhand = sorted(each.relative_to(world.root) for each in (world.root / ".benchhand").rglob("*"))
    target.chmod(0)
    try:
        result = world.call("record.edit", {"path": path, "start": read["sha256"], "text": read["text"]})
    finally:
        target.chmod(0o644)

    assert result["status"] == "error", result
    assert [(each["code"], each["path"]) for each in result["findings"]] == [("record.unreadable", path)]
    assert target.read_text(encoding="utf-8") == read["text"]
    assert (
        sorted(each.relative_to(world.root) for each in (world.root / ".benchhand").rglob("*")) == benchhand
    )


def test_each_save_check_that_didn_t_pass_is_an_envelope_finding_the_failing_first_and_the_rest_counted() -> (
    None
):
    """PR #1818 r1: a save's check evidence sat only in ``payload.checks``, which the cut may stand in for whole.
    Each check that didn't pass is a finding, which the cut pages and never evicts for its summary."""

    def check(n: int, status: CheckResultStatus) -> CheckResult:
        return CheckResult(
            milestone=CheckResultMilestone.save,
            check="assembly_lint",
            subject=f"S-{n}",
            status=status,
            message="m",
        )

    checks = [
        check(0, CheckResultStatus.warn),
        check(1, CheckResultStatus.pass_),
        *(check(n, CheckResultStatus.fail) for n in range(2, 62)),
    ]

    found = version_store._check_findings(checks)  # noqa: SLF001

    named = [each for each in found if each.code == version_store.CHECK_NOT_PASSED]
    assert len(named) == version_store.CHECKS_NAMED
    assert all(each.severity is Severity.error for each in named)  # the 60 failing come before the warning
    assert named[0].subject == "assembly_lint/S-2"
    (counted,) = [each for each in found if each.code == version_store.CHECKS_NOT_PASSED_COUNTED]
    assert counted.message.startswith("11 more save checks")
    assert [each.severity for each in version_store._check_findings(checks[:2])] == [Severity.warning]  # noqa: SLF001
