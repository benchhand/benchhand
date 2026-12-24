# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""M2's acceptance flow through an installed `benchhand mcp` (design-v8.7 §14, "M2. Save twice and diff", and
M2.12's installed-server approval and retitle), which the rc.6 smoke (tests/test_acceptance_rc6.py) runs on a copy
of `lamp-fdm` and the M2 gate (tests/test_gate_m2.py) on a copy of the owner's gate-test record.

`run_m2` drives the server as an agent does, with tests/_rc_mcp.py's client, and keeps every reply; at each point
that matters it also reads the copy itself (`State`): the edited part's bytes, `spec.md`'s, every file under
`decisions/`, the commit `<W>/head` names and whether `<W>/intent` exists, read from the copy's own git refs, never
from a reply. `check_m2` asserts what holds on any record. Each step:

1. open the copy, with `init` when `project.not_found` names it;
2. `machine.list` names each machine the project uses and lacks, with `machine.new` as its next action; the guided
   `machine.new` with no fields is refused with the missing fields and writes nothing, and the call with each
   field's example creates the machine;
3. `version.save` saves the first version, A;
4. `record.edit` changes one field of a part (`Edit`), and `machine.edit` lowers the machine's `hotend_max_c`;
5. `version.save` saves the second version, B; `version.list` lists A and B; `version.diff` from A to B shows both
   changes, with their reasons;
6. an unsaved `record.edit` of the same field, and `version.diff` from B to `@working` shows it alone;
7. `record.write_decision` writes a proposed decision, and `record.read` reads it back: its title, status and body
   are the ones written, and the read's text is the file's bytes;
8. `version.restore` to A: right after it, the part holds A's bytes, the decision is gone, the unsaved edit and the
   decision are kept under `.benchhand/recovered/`, and `<W>/head` names A;
9. M2.12: a second decision, approved with `record.approve_decision` and the digest `record.read` gave, holds the
   approval; a third, linked from `spec.md` as the user's own edit, since `record.edit` edits only files with a
   contract, is retitled, which leaves one file of its id and
   rewrites the link. Neither is saved, so the working copy differs from B on the part, `spec.md` and both decisions;
10. a restore to B, killed with `SIGKILL` once the part is installed: the decisions, before it in path order, are
    gone, the part holds B's bytes, `spec.md`, after it, is unchanged, and `<W>/head` names the restore's start, a
    commit whose tree holds the files the restore found. The killed copy is copied once more, git dir included;
11. in the first copy, a new server's open warns `write.interrupted`, `flow.guide` names `write.replay` with
    `resume`, a save is refused, and `write.replay` with `resume` finishes at B: every file is B's, the decisions are
    kept under `.benchhand/recovered/`, `<W>/head` names B and the intent is gone; then `version.diff` from B to
    `@working` is empty, `record.read` of the part gives B's text, and `flow.guide` names `env.doctor` again;
12. in the second copy, `write.replay` with `abort` puts every file back as the restore found it, with `<W>/head`
    at the draft and no intent, and a retry of the restore's op_id is `restore.aborted`. End of input exits 0.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import signal
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pygit2
import tomlkit
from _rc_mcp import WAIT_S, Served, open_or_init
from benchhand_core.project.pause import PAUSE_AT, PAUSE_DIR, signal_file
from benchhand_core.project.ulid import new_ulid

M2_TOOLS = {
    "machine.edit",
    "machine.list",
    "machine.new",
    "record.approve_decision",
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
SPEC = "spec.md"
DECISIONS = "decisions"
FIRST = {"title": "Check the M2 flow", "body": "Saved twice, diffed, restored.\n", "status": "proposed"}
APPROVED = {
    "title": "Approve the M2 flow",
    "body": "Approved through the installed server.\n",
    "status": "proposed",
}
APPROVAL = {"by": "The M2 gate", "channel": "chat", "quote": "Yes, approve it", "status": "accepted"}
RETITLED = {
    "title": "Retitle the M2 flow",
    "body": "Linked from spec.md, then retitled.\n",
    "status": "proposed",
}
NEW_TITLE = "Renamed by the M2 gate"
NEW_SLUG = "renamed-by-the-m2-gate"
_STATE_REF = re.compile(r"refs/benchhand/[^/]+/wt/[^/]+/(?P<kind>head|intent)")
_DECISION = re.compile(r"\A\+\+\+\n(?P<front>.*?\n)\+\+\+\n(?P<body>.*)\Z", re.DOTALL)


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
class State:
    """What the copy holds at one point, read from its files and its git refs, never from a reply: the edited
    part's bytes (none when no file is there), `spec.md`'s, each file under `decisions/` by its path, the commit
    `<W>/head` names, and whether `<W>/intent` exists."""

    part: bytes
    spec: bytes
    decisions: dict[str, bytes]
    head: str | None
    intent: bool

    def files(self, edit: Edit) -> dict[str, bytes]:
        """The part, `spec.md` and the decisions, by path; the part only when a file is there."""
        files = {SPEC: self.spec, **self.decisions}
        return {**files, edit.path: self.part} if self.part else files


def state_refs(project: Path) -> dict[str, str]:
    """The commit each of the copy's worktree state refs `head` and `intent` names, by kind; the copy has one
    worktree, so each kind is at most one ref."""
    repository = pygit2.Repository(str(project))
    found: dict[str, str] = {}
    for name in repository.references:
        if (match := _STATE_REF.fullmatch(name)) is not None:
            assert match["kind"] not in found, f"{project} holds more than one worktree's {match['kind']}"
            found[match["kind"]] = str(repository.references[name].target)
    return found


def read_state(project: Path, edit: Edit) -> State:
    part = project / edit.path
    refs = state_refs(project)
    folder = project / DECISIONS
    decisions = (
        {f"{DECISIONS}/{path.name}": path.read_bytes() for path in sorted(folder.iterdir()) if path.is_file()}
        if folder.is_dir()
        else {}
    )
    return State(
        part.read_bytes() if part.exists() else b"",
        (project / SPEC).read_bytes(),
        decisions,
        refs.get("head"),
        "intent" in refs,
    )


def tree_files(project: Path, commit: str, paths: list[str]) -> dict[str, bytes]:
    """The bytes the tree of `commit` holds at each of `paths` that it holds, by path."""
    repository = pygit2.Repository(str(project))
    tree = repository[commit].peel(pygit2.Commit).tree
    files: dict[str, bytes] = {}
    for path in paths:
        if path in tree:
            files[path] = repository[tree[path].id].peel(pygit2.Blob).data
    return files


def decision_file(data: bytes) -> tuple[dict[str, Any], str]:
    """A decision file's front matter, read as TOML, and its body."""
    match = _DECISION.match(data.decode("utf-8"))
    assert match is not None, data
    return tomllib.loads(match["front"]), match["body"]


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


@dataclass
class M2Run:
    """The replies of `run_m2`, by step, and what it read of the copy along the way."""

    edit: Edit
    tools: list[dict[str, Any]] = field(default_factory=list)
    replies: dict[str, dict[str, Any]] = field(default_factory=dict)
    part_bytes: dict[str, bytes] = field(default_factory=dict)
    """The part's bytes at A, at B, in the unsaved edit, and at the end."""
    decision_bytes: dict[str, bytes] = field(default_factory=dict)
    """The bytes of each decision right after its write: `first`, `approved` and `retitled`."""
    states: dict[str, State] = field(default_factory=dict)
    """What the copy holds at A, right after the restore to A, before the killed restore, at its kill, after the
    resume and after the abort."""
    recovered: dict[str, list[str]] = field(default_factory=dict)
    """The files under `.benchhand/recovered/` that hold the unsaved edit and the first decision, read right after
    the restore to A."""
    killed: dict[str, int | None] = field(default_factory=dict)
    """Each killed server's exit status, by the pause point it was killed at."""
    restore_op: str = ""
    """The op_id of the killed restore."""
    aborted: Path | None = None
    """The second copy of the killed restore, the one `write.replay` aborts."""

    def versions(self) -> tuple[str, str]:
        """The names of the versions A and B."""
        return self.payload("save.A")["version"], self.payload("save.B")["version"]

    def commits(self) -> tuple[str, str]:
        """The commits of the versions A and B."""
        return self.payload("save.A")["version_commit"], self.payload("save.B")["version_commit"]

    def payload(self, step: str) -> dict[str, Any]:
        envelope = self.replies[step]
        assert envelope["status"] == "ok", (step, envelope)
        return envelope["payload"]

    def codes(self, step: str) -> list[str]:
        return [finding["code"] for finding in self.replies[step]["findings"]]

    def actions(self, step: str) -> list[tuple[str, dict[str, Any]]]:
        return [(action["tool"], action["arguments"]) for action in self.replies[step]["next_actions"]]


def _edit_part(served: Served, run: M2Run, step: str, value: Any) -> None:
    """`record.read` of the part, then `record.edit` of it with the field set to `value`."""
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


def _write_decision(served: Served, run: M2Run, bench: Bench, name: str, request: dict[str, Any]) -> str:
    """`record.write_decision` of `request` as the step `write.<name>`, then `record.read` of the file it names as
    `read.<name>`; the file's path."""
    run.replies[f"write.{name}"] = served.call("record.write_decision", {"op_id": new_ulid(), **request})
    path = run.payload(f"write.{name}")["path"]
    run.decision_bytes[name] = (bench.project / path).read_bytes()
    run.replies[f"read.{name}"] = served.call("record.read", {"path": path})
    return path


def _first_two_versions(served: Served, run: M2Run, bench: Bench) -> None:
    """Steps 2 to 8, in the server `served` that opened the copy."""
    edit = run.edit
    machine = _machines(served, run)
    run.states["A"] = read_state(bench.project, edit)
    run.part_bytes["A"] = run.states["A"].part
    run.replies["save.A"] = served.call(
        "version.save", {"message": "The record as given", "op_id": new_ulid()}
    )
    _edit_part(served, run, "record.edit", edit.second)
    hotend = served.call("machine.show", {"id": machine})["payload"]["machine"][MACHINE_FIELD]
    run.replies["machine.edit"] = served.call(
        "machine.edit", {"id": machine, "fields": {MACHINE_FIELD: hotend - MACHINE_STEP}}
    )
    run.part_bytes["B"] = read_state(bench.project, edit).part
    run.replies["save.B"] = served.call(
        "version.save", {"message": "One part field, one machine field", "op_id": new_ulid()}
    )
    a, b = run.versions()
    run.replies["version.list"] = served.call("version.list", {})
    run.replies["diff.A.B"] = served.call("version.diff", {"from": a, "to": b})
    _edit_part(served, run, "record.edit.unsaved", edit.unsaved)
    run.part_bytes["unsaved"] = read_state(bench.project, edit).part
    run.replies["diff.B.working"] = served.call("version.diff", {"from": b, "to": WORKING})
    _write_decision(served, run, bench, "first", FIRST)
    run.replies["restore.A"] = served.call("version.restore", {"version": a, "op_id": new_ulid()})
    run.states["restored.A"] = read_state(bench.project, edit)
    run.recovered = {
        "unsaved": recovered(bench.project, run.part_bytes["unsaved"]),
        "first": recovered(bench.project, run.decision_bytes["first"]),
    }


def _approve_and_retitle(served: Served, run: M2Run, bench: Bench) -> None:
    """Step 9, in the same server."""
    _write_decision(served, run, bench, "approved", APPROVED)
    written = run.payload("write.approved")
    run.replies["approve"] = served.call(
        "record.approve_decision",
        {
            "op_id": new_ulid(),
            "id": written["decision"],
            "decision_sha256": run.payload("read.approved")["decision_sha256"],
            **APPROVAL,
        },
    )
    path = _write_decision(served, run, bench, "retitled", RETITLED)
    written = run.payload("write.retitled")
    link = f"\nThe M2 gate's decision: [{written['decision']}]({path}).\n"
    spec = bench.project / SPEC  # record.edit edits only files with a contract: spec.md is the user's to edit
    spec.write_text(spec.read_text(encoding="utf-8") + link, encoding="utf-8")
    run.replies["retitle"] = served.call(
        "record.write_decision",
        {
            "op_id": new_ulid(),
            "decision_id": written["decision"],
            "sha256": written["sha256"],
            "title": NEW_TITLE,
        },
    )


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


def _killed(run: M2Run, bench: Bench) -> None:
    """Step 10: the restore to B killed once the part is installed, and the second copy of what it left."""
    installed = f"installed({run.edit.path})"
    run.states["draft"] = read_state(bench.project, run.edit)
    run.restore_op, run.killed[installed] = _killed_restore(bench, run.versions()[1], installed)
    run.states["killed"] = read_state(bench.project, run.edit)
    run.aborted = bench.root / f"{bench.project.name}-aborted"
    shutil.copytree(bench.project, run.aborted, symlinks=True)


def _resumed(run: M2Run, bench: Bench) -> None:
    """Step 11, in the first copy."""
    b = run.versions()[1]
    served = bench.served()
    try:
        run.replies["open.interrupted"] = served.call("project.open", {"folder": str(bench.project)})
        run.replies["guide.interrupted"] = served.call("flow.guide", {})
        run.replies["save.blocked"] = served.call("version.save", {"message": "Blocked", "op_id": new_ulid()})
        run.replies["replay.resume"] = served.call("write.replay", {"direction": "resume"})
        run.states["resumed"] = read_state(bench.project, run.edit)
        run.replies["diff.B.resumed"] = served.call("version.diff", {"from": b, "to": WORKING})
        run.replies["record.read.end"] = served.call("record.read", {"path": run.edit.path})
        run.replies["guide.end"] = served.call("flow.guide", {})
        run.part_bytes["end"] = read_state(bench.project, run.edit).part
        served.close()
    finally:
        served.kill()


def _aborted(run: M2Run, bench: Bench) -> None:
    """Step 12, in the second copy."""
    assert run.aborted is not None
    served = bench.served()
    try:
        run.replies["open.interrupted.again"] = served.call("project.open", {"folder": str(run.aborted)})
        run.replies["replay.abort"] = served.call("write.replay", {"direction": "abort"})
        run.states["aborted"] = read_state(run.aborted, run.edit)
        run.replies["restore.retried"] = served.call(
            "version.restore", {"version": run.versions()[1], "op_id": run.restore_op}
        )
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
        _approve_and_retitle(served, run, bench)
        served.close()
    finally:
        served.kill()
    _killed(run, bench)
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


# The checks


def _check_versions(run: M2Run) -> None:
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


def _check_written(run: M2Run, name: str, request: dict[str, Any]) -> dict[str, Any]:
    """The decision `name` holds what `request` asked for, on disk and in its write's reply, and `record.read`
    gives its bytes: its front matter."""
    written, data = run.payload(f"write.{name}"), run.decision_bytes[name]
    front, body = decision_file(data)
    assert (front["id"], front["title"], front["status"], body) == (
        written["decision"],
        request["title"],
        request["status"],
        request["body"],
    ), (name, data)
    assert (written["title"], written["status"], written["created"]) == (
        request["title"],
        request["status"],
        True,
    )
    assert written["path"].startswith(f"{DECISIONS}/{written['decision']}-"), written
    read = run.payload(f"read.{name}")
    digest = hashlib.sha256(data).hexdigest()
    assert (read["path"], read["sha256"], read["text"]) == (written["path"], digest, data.decode("utf-8"))
    return front


def _check_first_restore(run: M2Run) -> None:
    """Step 8, as the copy held it right after the restore to A."""
    restored, first = run.payload("restore.A"), run.payload("write.first")["path"]
    a = run.commits()[0]
    assert (restored["direction"], restored["version"], restored["to"]) == ("resume", run.versions()[0], a)
    after = run.states["restored.A"]
    assert after.part == run.part_bytes["A"], "the restore to A left another part"
    assert first not in after.decisions, "the restore to A left the decision A lacks"
    assert (after.head, after.intent) == (a, False)
    assert run.recovered["unsaved"], "the restore to A kept no copy of the unsaved edit"
    assert run.recovered["first"], "the restore to A kept no copy of the decision A lacks"


def _check_approval(run: M2Run) -> None:
    """Step 9's approval: the reply and the file both hold it, for the digest `record.read` gave."""
    _check_written(run, "approved", APPROVED)
    written, approved = run.payload("write.approved"), run.payload("approve")
    digest = run.payload("read.approved")["decision_sha256"]
    assert (approved["decision"], approved["path"], approved["status"]) == (
        written["decision"],
        written["path"],
        "accepted",
    )
    data = run.states["draft"].decisions[written["path"]]
    front, body = decision_file(data)
    assert (front["status"], body, approved["sha256"]) == (
        "accepted",
        APPROVED["body"],
        hashlib.sha256(data).hexdigest(),
    )
    assert {key: front["approval"][key] for key in APPROVAL} == APPROVAL
    assert front["approval"]["decision_sha256"] == digest


def _check_retitle(run: M2Run) -> None:
    """Step 9's retitle: one file of the decision's id, at the new title's path, with the link in `spec.md` moved
    to it."""
    _check_written(run, "retitled", RETITLED)
    written, retitled = run.payload("write.retitled"), run.payload("retitle")
    identifier, old = written["decision"], written["path"]
    new = f"{DECISIONS}/{identifier}-{NEW_SLUG}.md"
    assert (retitled["decision"], retitled["path"], retitled["title"]) == (identifier, new, NEW_TITLE)
    assert SPEC in retitled["rewritten"], retitled
    draft = run.states["draft"]
    assert [path for path in draft.decisions if path.startswith(f"{DECISIONS}/{identifier}-")] == [new]
    front, body = decision_file(draft.decisions[new])
    assert (front["id"], front["title"], front["status"], body) == (
        identifier,
        NEW_TITLE,
        "proposed",
        RETITLED["body"],
    )
    spec = draft.spec.decode("utf-8")
    assert f"]({new})" in spec and f"]({old})" not in spec, spec


def _check_killed(run: M2Run, project: Path) -> None:
    """Step 10: the files at the kill, with the part installed, and `<W>/head` at the restore's start, a commit
    whose tree holds the files the restore found; the retitle's plan moved it past A."""
    edit, draft, killed = run.edit, run.states["draft"], run.states["killed"]
    assert run.killed == {f"installed({edit.path})": -signal.SIGKILL}
    assert not draft.intent
    assert draft.decisions and draft.spec != run.states["A"].spec and draft.part == run.part_bytes["A"]
    assert killed.decisions == {}, "the decisions, before the part in path order, were still in place"
    assert killed.part == run.part_bytes["B"], "the kill came before the part's install"
    assert killed.spec == draft.spec, "the kill came after spec.md's install"
    assert killed.intent and killed.head is not None and killed.head != run.commits()[1]
    assert tree_files(project, killed.head, [*draft.files(edit)]) == draft.files(edit), (
        "the draft lost a file"
    )


def _check_resumed(run: M2Run, project: Path) -> None:
    """Step 11."""
    b, resumed = run.commits()[1], run.states["resumed"]
    assert run.codes("open.interrupted") == ["write.interrupted"]
    assert run.actions("guide.interrupted") == [("write.replay", {"direction": "resume"})]
    assert (run.replies["save.blocked"]["status"], run.codes("save.blocked")) == (
        "error",
        ["write.interrupted"],
    )
    replayed = run.payload("replay.resume")
    assert (replayed["direction"], replayed["finished"], replayed["to"]) == ("resume", True, b)
    assert (resumed.part, resumed.spec, resumed.decisions) == (run.part_bytes["B"], run.states["A"].spec, {})
    assert (resumed.head, resumed.intent) == (b, False)
    for path, data in run.states["draft"].decisions.items():
        assert recovered(project, data), f"the resume kept no copy of {path}, which B lacks"
    after = run.payload("diff.B.resumed")
    assert (after["changes"], after["machines"], after["bump"]) == ([], [], None)
    end, data = run.payload("record.read.end"), run.part_bytes["B"]
    assert run.part_bytes["end"] == data
    digest = hashlib.sha256(data).hexdigest()
    assert (end["path"], end["sha256"], end["text"]) == (run.edit.path, digest, data.decode("utf-8"))
    assert run.replies["guide.end"]["status"] == "ok"
    assert [tool for tool, _ in run.actions("guide.end")] == ["env.doctor"]


def _check_aborted(run: M2Run) -> None:
    """Step 12."""
    draft, killed, aborted = run.states["draft"], run.states["killed"], run.states["aborted"]
    assert run.codes("open.interrupted.again") == ["write.interrupted"]
    replayed = run.payload("replay.abort")
    assert (replayed["direction"], replayed["finished"], replayed["to"]) == ("abort", True, killed.head)
    assert aborted.files(run.edit) == draft.files(run.edit), "the abort left files the restore didn't find"
    assert (aborted.head, aborted.intent) == (killed.head, False)
    retried = run.replies["restore.retried"]
    assert (retried["status"], run.codes("restore.retried")) == ("error", ["restore.aborted"])


def check_m2(run: M2Run, project: Path) -> None:
    """What M2's flow gives on any record: each step's reply, by its payload and finding codes, and what the copy
    held at each point."""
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
    _check_versions(run)
    _check_written(run, "first", FIRST)
    _check_first_restore(run)
    _check_approval(run)
    _check_retitle(run)
    _check_killed(run, project)
    _check_resumed(run, project)
    _check_aborted(run)
