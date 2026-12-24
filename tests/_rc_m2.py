# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""M2's acceptance flow through an installed `benchhand mcp` (design-v8.7 §14, "M2. Save twice and diff"), which the
rc.6 smoke (tests/test_acceptance_rc6.py) runs on a copy of `lamp-fdm` and the M2 gate (tests/test_gate_m2.py) on a
copy of the owner's gate-test record.

`run_m2` drives the server as an agent does, with tests/_rc_mcp.py's client, and keeps every reply and the bytes it
needs; `check_m2` asserts what holds on any record. Each step:

1. open the copy, with `init` when `project.not_found` names it;
2. `machine.list` names each machine the project uses and lacks, with `machine.new` as its next action; the guided
   `machine.new` with no fields is refused with the missing fields and writes nothing, and the call with each
   field's example creates the machine;
3. `version.save` saves the first version, A;
4. `record.edit` changes one field of a part (`Edit`), and `machine.edit` lowers the machine's `hotend_max_c`;
5. `version.save` saves the second version, B; `version.list` lists A and B; `version.diff` from A to B shows both
   changes, with their reasons;
6. an unsaved `record.edit` of the same field, and `version.diff` from B to `@working` shows it alone;
7. `record.write_decision` writes a proposed decision, and `record.read` reads it;
8. `version.restore` to A puts A's bytes back, and keeps the unsaved edit and the decision, which A lacks, under
   `.benchhand/recovered/`;
9. a restore to B, killed with `SIGKILL` once the part is displaced: a new server's open warns `write.interrupted`,
   `flow.guide` names `write.replay` with `resume`, a save is refused, and `write.replay` with `resume` finishes at B;
10. a restore to A, killed once the part is installed: `write.replay` with `abort` puts B's bytes back, a retry of
    the restore's op_id is `restore.aborted`, and `version.diff` from B to `@working` is empty;
11. `record.read` of the part and `flow.guide`, which names `env.doctor` again; end of input exits 0.
"""

from __future__ import annotations

import hashlib
import shutil
import signal
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import tomlkit
from _rc_mcp import WAIT_S, Served, open_or_init
from benchhand_core.project.pause import PAUSE_AT, PAUSE_DIR, signal_file
from benchhand_core.project.ulid import new_ulid

M2_TOOLS = {
    "machine.edit",
    "machine.list",
    "machine.new",
    "record.edit",
    "record.write_decision",
    "version.diff",
    "version.list",
    "version.restore",
    "version.save",
    "write.replay",
}
"""The write and version tools of design-v8.7 §14's M2 rows, which the installed server must list."""
MACHINE_FIELD = "hotend_max_c"
"""The machine field step 4 edits: a required field of an FDM machine, so every FDM machine holds it."""
MACHINE_STEP = 50
"""How far step 4 lowers it, in degrees Celsius."""
WORKING = "@working"
RECOVERED = ".benchhand/recovered"


@dataclass(frozen=True)
class Edit:
    """One field of a part that steps 4 and 6 change: its value in the record, at B, and in the unsaved edit."""

    part: str
    kind: str
    """`parameter` for a `[parameters]` value, `part` for a top-level field of `part.toml`."""
    name: str
    start: Any
    second: Any
    unsaved: Any

    @property
    def path(self) -> str:
        return f"parts/{self.part}/part.toml"

    @property
    def key(self) -> str:
        return f"{self.part}/{self.name}" if self.kind == "parameter" else self.part

    @property
    def field(self) -> str:
        return "value" if self.kind == "parameter" else self.name

    def change(self, before: Any, after: Any) -> dict[str, Any]:
        """The entry `version.diff` gives for this field's change from `before` to `after`, less its reasons."""
        return {
            "kind": self.kind,
            "key": self.key,
            "field": self.field,
            "op": "changed",
            "before": before,
            "after": after,
        }

    def edited(self, text: str, value: Any) -> str:
        """`text`, a `part.toml`, with this field set to `value` and every other byte kept."""
        document = tomlkit.parse(text)
        table = document["parameters"] if self.kind == "parameter" else document
        table[self.name] = value  # type: ignore[index]
        return tomlkit.dumps(document)


def first_edit(project: Path) -> Edit:
    """The field of the record `project` the gate changes: the first number of the first made part's
    `[parameters]`, else that part's `title`, which every part has."""
    for path in sorted(project.glob("parts/*/part.toml")):
        part = tomllib.loads(path.read_text(encoding="utf-8"))
        if part.get("supply") != "make":
            continue
        for name, value in part.get("parameters", {}).items():
            if isinstance(value, int | float) and not isinstance(value, bool):
                return Edit(path.parent.name, "parameter", name, value, value + 0.5, value + 0.75)
        title = part["title"]
        return Edit(
            path.parent.name, "part", "title", title, f"{title} (M2 gate)", f"{title} (M2 gate, unsaved)"
        )
    raise AssertionError(f"{project} holds no made part")


@dataclass(frozen=True)
class Bench:
    """Where the flow runs: the venv of the installed wheels, the folder outside the checkout that servers start
    in, the home of their machine library and state, and the copy of the record."""

    venv: Path
    root: Path
    home: Path
    project: Path

    def served(self, extra: dict[str, str] | None = None) -> Served:
        return Served(self.venv, self.root, self.home, extra)

    def part(self, edit: Edit) -> bytes:
        """The edited part's bytes now, or none when no file is at its path."""
        path = self.project / edit.path
        return path.read_bytes() if path.exists() else b""


@dataclass
class M2Run:
    """The replies of `run_m2`, by step, and the bytes it read along the way."""

    edit: Edit
    tools: list[dict[str, Any]] = field(default_factory=list)
    replies: dict[str, dict[str, Any]] = field(default_factory=dict)
    part_bytes: dict[str, bytes] = field(default_factory=dict)
    """The part's bytes at A, at B, in the unsaved edit, after each restore and at the end."""
    decision_bytes: bytes = b""
    killed: dict[str, int | None] = field(default_factory=dict)
    """Each killed server's exit status, by the pause point it was killed at."""

    def versions(self) -> tuple[str, str]:
        """The names of the versions A and B."""
        return self.payload("save.A")["version"], self.payload("save.B")["version"]

    def payload(self, step: str) -> dict[str, Any]:
        envelope = self.replies[step]
        assert envelope["status"] == "ok", (step, envelope)
        return envelope["payload"]

    def codes(self, step: str) -> list[str]:
        return [finding["code"] for finding in self.replies[step]["findings"]]

    def actions(self, step: str) -> list[tuple[str, dict[str, Any]]]:
        return [(action["tool"], action["arguments"]) for action in self.replies[step]["next_actions"]]


def _read_edit_write(served: Served, run: M2Run, step: str, value: Any) -> None:
    read = served.call("record.read", {"path": run.edit.path})["payload"]
    text = run.edit.edited(read["text"], value)
    run.replies[step] = served.call(
        "record.edit", {"path": run.edit.path, "start": read["sha256"], "text": text}
    )


def _machines(served: Served, run: M2Run) -> str:
    """Steps 2: create each machine the project lacks through the guided `machine.new`; the id of its FDM one."""
    run.replies["machine.list"] = listed = served.call("machine.list", {})
    for number, (tool, arguments) in enumerate(run.actions("machine.list")):
        assert tool == "machine.new", listed
        run.replies[f"machine.new.guided.{number}"] = guided = served.call(tool, {**arguments, "fields": {}})
        fields = {missing["field"]: missing["example"] for missing in guided["payload"]["missing"]}
        run.replies[f"machine.new.{number}"] = served.call(tool, {**arguments, "fields": fields})
    in_use = served.call("machine.list", {})["payload"]["in_use"]
    fdm = [machine["id"] for machine in in_use if machine["process"] == "fdm"]
    assert fdm, f"the project uses no FDM machine, whose {MACHINE_FIELD} the M2 flow edits: {in_use}"
    return fdm[0]


def _first_two_versions(served: Served, run: M2Run, bench: Bench) -> None:
    """Steps 2 to 8, in the server `served` that opened the copy."""
    edit = run.edit
    machine = _machines(served, run)
    run.part_bytes["A"] = bench.part(edit)
    run.replies["save.A"] = served.call(
        "version.save", {"message": "The record as given", "op_id": new_ulid()}
    )
    _read_edit_write(served, run, "record.edit", edit.second)
    hotend = served.call("machine.show", {"id": machine})["payload"]["machine"][MACHINE_FIELD]
    run.replies["machine.edit"] = served.call(
        "machine.edit", {"id": machine, "fields": {MACHINE_FIELD: hotend - MACHINE_STEP}}
    )
    run.part_bytes["B"] = bench.part(edit)
    run.replies["save.B"] = served.call(
        "version.save", {"message": "One part field, one machine field", "op_id": new_ulid()}
    )
    a, b = run.versions()
    run.replies["version.list"] = served.call("version.list", {})
    run.replies["diff.A.B"] = served.call("version.diff", {"from": a, "to": b})
    _read_edit_write(served, run, "record.edit.unsaved", edit.unsaved)
    run.part_bytes["unsaved"] = bench.part(edit)
    run.replies["diff.B.working"] = served.call("version.diff", {"from": b, "to": WORKING})
    decision = {"op_id": new_ulid(), "title": "Check the M2 flow", "body": "Saved twice, diffed, restored.\n"}
    run.replies["record.write_decision"] = written = served.call(
        "record.write_decision", {**decision, "status": "proposed"}
    )
    run.replies["record.read.decision"] = served.call("record.read", {"path": written["payload"]["path"]})
    run.decision_bytes = (bench.project / written["payload"]["path"]).read_bytes()
    run.replies["restore.A"] = served.call("version.restore", {"version": a, "op_id": new_ulid()})
    run.part_bytes["restored.A"] = bench.part(edit)


def _killed_restore(bench: Bench, version: str, point: str) -> tuple[str, int | None]:
    """A restore of `version` in a server of its own, stopped with SIGKILL at the pause point `point`: the
    restore's op_id and the server's exit status."""
    pauses = bench.root / f"pauses-{len(list(bench.root.glob('pauses-*')))}"
    pauses.mkdir()
    served = bench.served({PAUSE_DIR: str(pauses), PAUSE_AT: point})
    op_id = new_ulid()
    try:
        assert served.call("project.open", {"folder": str(bench.project)})["status"] == "ok"
        served.send(
            "tools/call", {"name": "version.restore", "arguments": {"version": version, "op_id": op_id}}
        )
        ready = signal_file(pauses, point, "ready")
        deadline = time.monotonic() + WAIT_S
        while not ready.exists() and time.monotonic() < deadline and served.returncode is None:
            time.sleep(0.01)  # the server writes the ready file from its own process
        assert ready.exists(), f"the restore never reached {point}"
    finally:
        served.kill()
    return op_id, served.returncode


def _resumed(run: M2Run, bench: Bench) -> None:
    """Step 9."""
    displaced = f"displaced({run.edit.path})"
    _, run.killed[displaced] = _killed_restore(bench, run.versions()[1], displaced)
    run.part_bytes["killed.displaced"] = bench.part(run.edit)
    served = bench.served()
    try:
        run.replies["open.interrupted"] = served.call("project.open", {"folder": str(bench.project)})
        run.replies["guide.interrupted"] = served.call("flow.guide", {})
        run.replies["save.blocked"] = served.call("version.save", {"message": "Blocked", "op_id": new_ulid()})
        run.replies["replay.resume"] = served.call("write.replay", {"direction": "resume"})
        run.part_bytes["resumed"] = bench.part(run.edit)
        served.close()
    finally:
        served.kill()


def _aborted(run: M2Run, bench: Bench) -> None:
    """Steps 10 and 11."""
    installed = f"installed({run.edit.path})"
    a, b = run.versions()
    op_id, run.killed[installed] = _killed_restore(bench, a, installed)
    run.part_bytes["killed.installed"] = bench.part(run.edit)
    served = bench.served()
    try:
        run.replies["open.interrupted.again"] = served.call("project.open", {"folder": str(bench.project)})
        run.replies["replay.abort"] = served.call("write.replay", {"direction": "abort"})
        run.replies["restore.retried"] = served.call("version.restore", {"version": a, "op_id": op_id})
        run.replies["diff.B.aborted"] = served.call("version.diff", {"from": b, "to": WORKING})
        run.replies["record.read.end"] = served.call("record.read", {"path": run.edit.path})
        run.replies["guide.end"] = served.call("flow.guide", {})
        run.part_bytes["end"] = bench.part(run.edit)
        served.close()
    finally:
        served.kill()


def run_m2(venv: Path, root: Path, project: Path, edit: Edit) -> M2Run:
    """M2's flow on the copy `project` of a record, through the `benchhand mcp` of `venv`, with servers started in
    `root` and a home of their own under it."""
    bench = Bench(venv, root, root / "home", project)
    bench.home.mkdir()
    run = M2Run(edit)
    served = bench.served()
    try:
        run.tools = served.request("tools/list", {})["tools"]
        run.replies["project.open"] = open_or_init(served, project)
        _first_two_versions(served, run, bench)
        served.close()
    finally:
        served.kill()
    _resumed(run, bench)
    _aborted(run, bench)
    return run


def recovered(project: Path, data: bytes) -> list[str]:
    """The files under the project's `.benchhand/recovered/` that hold exactly `data`."""
    return sorted(
        path.relative_to(project).as_posix()
        for path in (project / RECOVERED).rglob("*")
        if path.is_file() and path.read_bytes() == data
    )


def copied(source: Path, target: Path) -> Path:
    """A copy of the record `source` at `target`, without its `.git/` and benchhand's local state, resolved."""
    shutil.copytree(source, target, symlinks=True, ignore=shutil.ignore_patterns(".git", ".benchhand"))
    return target.resolve()


def _check_versions(run: M2Run) -> tuple[str, str]:
    edit = run.edit
    a, b = run.payload("save.A"), run.payload("save.B")
    assert (a["published"], b["published"], b["suggestion"]["previous"]) == (True, True, a["version"])
    listed = run.payload("version.list")["versions"]
    assert [(v["version"], v["previous"]) for v in listed] == [
        (a["version"], None),
        (b["version"], a["version"]),
    ]
    diff = run.payload("diff.A.B")
    assert [{k: v for k, v in c.items() if k != "reasons"} for c in diff["changes"]] == [
        edit.change(edit.start, edit.second)
    ]
    assert diff["changes"][0]["reasons"], diff
    [machine] = diff["machines"]
    assert (machine["field"], machine["op"], machine["before"] - machine["after"]) == (
        MACHINE_FIELD,
        "changed",
        MACHINE_STEP,
    )
    assert "machine.changed" in [reason["code"] for reason in machine["reasons"]]
    assert diff["bump"] == b["suggestion"]["bump"] is not None
    working = run.payload("diff.B.working")
    assert working["to"] == {"version": WORKING}
    assert [{k: v for k, v in c.items() if k != "reasons"} for c in working["changes"]] == [
        edit.change(edit.second, edit.unsaved)
    ]
    assert working["machines"] == []
    return a["version"], b["version"]


def _check_decision(run: M2Run) -> None:
    written = run.payload("record.write_decision")
    assert (written["status"], written["created"]) == ("proposed", True)
    read = run.payload("record.read.decision")
    assert (read["path"], read["sha256"]) == (written["path"], hashlib.sha256(run.decision_bytes).hexdigest())


def _check_restores(run: M2Run, project: Path, versions: tuple[str, str]) -> None:
    edit, killed = run.edit, -signal.SIGKILL
    restored = run.payload("restore.A")
    assert (restored["direction"], restored["version"]) == ("resume", versions[0])
    assert run.part_bytes["restored.A"] == run.part_bytes["A"]
    assert recovered(project, run.part_bytes["unsaved"]), "the restore kept no copy of the unsaved edit"
    assert not (project / run.payload("record.write_decision")["path"]).exists()
    assert recovered(project, run.decision_bytes), "the restore kept no copy of the decision A lacks"

    assert run.killed == {f"displaced({edit.path})": killed, f"installed({edit.path})": killed}
    assert run.part_bytes["killed.displaced"] == b"", "the kill after the displace left the part in place"
    assert run.codes("open.interrupted") == ["write.interrupted"]
    assert run.actions("guide.interrupted") == [("write.replay", {"direction": "resume"})]
    assert (run.replies["save.blocked"]["status"], run.codes("save.blocked")) == (
        "error",
        ["write.interrupted"],
    )
    resumed = run.payload("replay.resume")
    assert (resumed["direction"], resumed["finished"]) == ("resume", True)
    assert resumed["to"] == run.payload("save.B")["version_commit"]
    assert run.part_bytes["resumed"] == run.part_bytes["B"]

    assert run.part_bytes["killed.installed"] == run.part_bytes["A"], "the kill came before the install"
    assert run.codes("open.interrupted.again") == ["write.interrupted"]
    aborted = run.payload("replay.abort")
    assert (aborted["direction"], aborted["finished"]) == ("abort", True)
    retried = run.replies["restore.retried"]
    assert (retried["status"], run.codes("restore.retried")) == ("error", ["restore.aborted"])
    after = run.payload("diff.B.aborted")
    assert (after["changes"], after["machines"], after["bump"]) == ([], [], None)
    assert run.part_bytes["end"] == run.part_bytes["B"]


def check_m2(run: M2Run, project: Path) -> None:
    """What M2's flow gives on any record: each step's reply, by its payload and finding codes."""
    assert M2_TOOLS <= {tool["name"] for tool in run.tools}
    assert run.replies["project.open"]["status"] == "ok", run.replies["project.open"]
    assert run.replies["machine.list"]["status"] == "ok"
    for step, envelope in run.replies.items():
        if step.startswith("machine.new.guided."):
            assert (envelope["status"], envelope["payload"]["written"]) == ("refused", False), envelope
            assert set(run.codes(step)) == {"machine.field_missing"}
        elif step.startswith("machine.new."):
            assert run.payload(step)["written"] is True
    assert run.payload("machine.edit")["changed"] == [MACHINE_FIELD]
    versions = _check_versions(run)
    _check_decision(run)
    _check_restores(run, project, versions)
    end = run.payload("record.read.end")
    assert (end["path"], end["sha256"]) == (run.edit.path, hashlib.sha256(run.part_bytes["B"]).hexdigest())
    assert run.replies["guide.end"]["status"] == "ok"
    assert [tool for tool, _ in run.actions("guide.end")] == ["env.doctor"]
