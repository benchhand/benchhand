# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""M2's acceptance flow through an installed `benchhand mcp` (design-v8.7 §14, "M2. Save twice and diff", and
M2.12's installed-server approval and retitle), which the rc.6 smoke (tests/test_acceptance_rc6.py) runs on a copy
of `lamp-fdm` and the M2 gate (tests/test_gate_m2.py) on a copy of the owner's gate-test record.

`run_m2` drives the server as an agent does, with tests/_rc_mcp.py's client, and keeps every reply. Around every
operation that writes, it also reads the copy's whole state (`State`): the bytes of every file of the record, the
commit `<W>/head` names and whether `<W>/intent` exists, read from the copy's own files and git refs, never from a
reply. `check_m2` compares each state to the one the operation should leave, derived from states the flow read
before it (fix2, the full-state checks): a save leaves the files as they were, with `<W>/head` at its commit, whose
tree holds exactly those files; a restore to a version leaves the files that state held when the flow saved it; a
one-path write leaves every file but its own as it was. Each step:

1. open the copy, with `init` when `project.not_found` names it, once no path in it resolves outside it;
2. `machine.list` names each machine the project uses and lacks, with `machine.new` as its next action; the guided
   `machine.new` with no fields is refused with the missing fields and writes nothing, and the call with each
   field's example creates the machine;
3. `version.save` saves the first version, A;
4. `record.edit` changes one field of a part (`Edit`), and `machine.edit` lowers the machine's `hotend_max_c`;
5. `version.save` saves the second version, B; `version.list` lists A and B; `version.diff` from A to B shows both
   changes, with their reasons and both sides;
6. an unsaved `record.edit` of the same field, and `version.diff` from B to `@working` shows it alone;
7. `record.write_decision` writes a proposed decision, and `record.read` reads it back: its title, status and body
   are the ones written, and the read's text is the file's bytes;
8. `version.restore` to A leaves A's files, `<W>/head` at A and no intent, keeping the unsaved edit and the
   decision under `.benchhand/recovered/`; a retry of its op_id gives its reply again and changes nothing;
9. M2.12: a second decision, approved with `record.approve_decision` and the digest `record.read` gave, holds the
   approval and every other field it had, and `record.read` gives the approval's digest again, so it is current; a
   third, linked from `spec.md` as the user's own edit, since `record.edit` edits only files with a contract, is
   retitled, which leaves one file of its id, holding every field but the title it had, and changes only the link
   line of `spec.md`. Neither is saved: `version.diff` from B to `@working` names the part's change and both
   decisions, as added entities;
10. the draft, as the flow left it, is copied, git dir included; a restore to B is killed with `SIGKILL` in the
    first copy once the part is installed, and in the second once the first decision's slot is checked. Each kill
    leaves the paths before its point at B, that path installed or gone, and the rest as the draft held them, with
    `<W>/head` at the restore's start, a commit whose tree holds exactly the draft's files. Each killed copy is
    copied once more;
11. in each killed copy, a new server's open warns `write.interrupted`, `flow.guide` names `write.replay` with
    `resume`, a save is refused, and `write.replay` with `resume` leaves B's files, `<W>/head` at B and no intent,
    keeping every decision under `.benchhand/recovered/`; in the first, `version.diff` from B to `@working` is then
    empty, with B's exact side, `record.read` of the part gives B's text, and `flow.guide` names `env.doctor`;
12. in each second copy, `write.replay` with `abort` leaves the draft's files, `<W>/head` at the restore's start
    and no intent, and a retry of the restore's op_id is `restore.aborted` and changes nothing. End of input exits
    0.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import signal
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pygit2
import tomlkit
from _rc_mcp import WAIT_S, Served, open_or_init
from benchhand_core.project.pause import PAUSE_AT, PAUSE_DIR, signal_file
from benchhand_core.project.ulid import new_ulid
from wait_support import wait_until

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
LOCAL = (".git", ".benchhand")
"""The folders of a project that hold git's and benchhand's state, not the record's files."""
SAVED = ".benchhand/version"
"""The folder of `.benchhand/` a save writes and its tree tracks: the version's entity documents and snapshots."""
GITIGNORE = ".gitignore"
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
INSTALLED = "installed"
CHECKED = "checked"
KILLS = ("installed", "checked")
"""The two killed restores, by the pause point each stops at: the part's install, and the first decision's check."""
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
    """What the copy holds at one point, read from its files and its git refs, never from a reply: the bytes of
    every file of the record, every file outside `.git/` and `.benchhand/`, by its path; the commit `<W>/head`
    names; and whether `<W>/intent` exists."""

    files: dict[str, bytes]
    head: str | None
    intent: bool

    @property
    def decisions(self) -> dict[str, bytes]:
        return {path: data for path, data in self.files.items() if path.startswith(f"{DECISIONS}/")}

    def with_files(self, changes: dict[str, bytes | None]) -> dict[str, bytes]:
        """This state's files with each path of `changes` set to its bytes, or removed for None."""
        files = dict(self.files)
        for path, data in changes.items():
            if data is None:
                files.pop(path, None)
            else:
                files[path] = data
        return files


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


def record_files(project: Path) -> dict[str, bytes]:
    """Every file of the record at `project` that a version tracks, by its path: each outside `.git/` and
    `.benchhand/`, and each under `.benchhand/version/`; a link is refused, since the record's files are regular
    files."""
    files: dict[str, bytes] = {}
    if (project / SAVED).is_dir():
        files.update({f"{SAVED}/{path}": data for path, data in record_files(project / SAVED).items()})
    for folder, names, found in os.walk(project):
        names[:] = sorted(name for name in names if Path(folder) != project or name not in LOCAL)
        for name in found:
            path = Path(folder, name)
            assert not path.is_symlink(), f"{path} is a link"
            files[path.relative_to(project).as_posix()] = path.read_bytes()
    return dict(sorted(files.items()))


def read_state(project: Path) -> State:
    refs = state_refs(project) if (project / ".git").exists() else {}
    return State(record_files(project), refs.get("head"), "intent" in refs)


def tree_files(project: Path, commit: str) -> dict[str, bytes]:
    """Every file the tree of `commit` holds, by its path."""
    repository = pygit2.Repository(str(project))
    files: dict[str, bytes] = {}

    def walk(tree: pygit2.Tree, prefix: str) -> None:
        for entry in tree:
            item = repository[entry.id]
            if isinstance(item, pygit2.Tree):
                walk(item, f"{prefix}{entry.name}/")
            else:
                files[f"{prefix}{entry.name}"] = item.peel(pygit2.Blob).data

    walk(repository[commit].peel(pygit2.Commit).tree, "")
    return dict(sorted(files.items()))


def decision_file(data: bytes) -> tuple[dict[str, Any], str]:
    """A decision file's front matter, read as TOML, and its body."""
    match = _DECISION.match(data.decode("utf-8"))
    assert match is not None, data
    return tomllib.loads(match["front"]), match["body"]


def assert_contained(project: Path) -> None:
    """No path in the copy `project` resolves outside it, so nothing the flow writes reaches the record it copied."""
    root = project.resolve()
    for path in project.rglob("*"):
        assert path.resolve().is_relative_to(root), f"{path} resolves outside the copy {root}"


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
class Killed:
    """One killed restore to B: the copy it ran in, the second copy of what it left, its op_id and exit status,
    and the path of the pause point it stopped at."""

    point: str
    path: str
    project: Path
    aborted: Path
    op_id: str = ""
    status: int | None = None


@dataclass
class M2Run:
    """The replies of `run_m2`, by step, and the copy's state around each operation that writes."""

    edit: Edit
    tools: list[dict[str, Any]] = field(default_factory=list)
    replies: dict[str, dict[str, Any]] = field(default_factory=dict)
    decision_bytes: dict[str, bytes] = field(default_factory=dict)
    """The bytes of each decision right after its write: `first`, `approved` and `retitled`."""
    states: dict[str, State] = field(default_factory=dict)
    """The copy's state right after each operation, by its step, and right before it as `before.<step>`; the
    states of a killed restore's copies are named with its pause point, as `resumed.installed`."""
    recovered: dict[str, list[str]] = field(default_factory=dict)
    """The files under `.benchhand/recovered/` that hold the unsaved edit and the first decision, read right after
    the restore to A."""
    kills: dict[str, Killed] = field(default_factory=dict)
    """Each killed restore, by its pause point's kind."""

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


def _step(
    run: M2Run, project: Path, step: str, call: Callable[[], dict[str, Any]], *, after: str | None = None
) -> dict[str, Any]:
    """The reply of `call`, kept as `step`, with the copy's state right before it as `before.<step>` and right
    after it as `after`, `step` by default."""
    run.states[f"before.{step}"] = read_state(project)
    run.replies[step] = reply = call()
    run.states[after or step] = read_state(project)
    return reply


def _edit_part(served: Served, run: M2Run, project: Path, step: str, value: Any) -> None:
    """`record.read` of the part, then `record.edit` of it with the field set to `value`."""
    read = served.call("record.read", {"path": run.edit.path})["payload"]
    text = run.edit.edited(read["text"], value)
    arguments = {"path": run.edit.path, "start": read["sha256"], "text": text}
    _step(run, project, step, lambda: served.call("record.edit", arguments))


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
    arguments = {"op_id": new_ulid(), **request}
    _step(run, bench.project, f"write.{name}", lambda: served.call("record.write_decision", arguments))
    path = run.payload(f"write.{name}")["path"]
    run.decision_bytes[name] = (bench.project / path).read_bytes()
    run.replies[f"read.{name}"] = served.call("record.read", {"path": path})
    return path


def _save(served: Served, run: M2Run, project: Path, name: str, message: str) -> None:
    arguments = {"message": message, "op_id": new_ulid()}
    _step(run, project, f"save.{name}", lambda: served.call("version.save", arguments))


def _first_two_versions(served: Served, run: M2Run, bench: Bench) -> None:
    """Steps 2 to 6, in the server `served` that opened the copy."""
    edit, project = run.edit, bench.project
    machine = _machines(served, run)
    _save(served, run, project, "A", "The record as given")
    _edit_part(served, run, project, "record.edit", edit.second)
    hotend = served.call("machine.show", {"id": machine})["payload"]["machine"][MACHINE_FIELD]
    arguments = {"id": machine, "fields": {MACHINE_FIELD: hotend - MACHINE_STEP}}
    _step(run, project, "machine.edit", lambda: served.call("machine.edit", arguments))
    _save(served, run, project, "B", "One part field, one machine field")
    a, b = run.versions()
    run.replies["version.list"] = served.call("version.list", {})
    run.replies["diff.A.B"] = served.call("version.diff", {"from": a, "to": b})
    _edit_part(served, run, project, "record.edit.unsaved", edit.unsaved)
    run.replies["diff.B.working"] = served.call("version.diff", {"from": b, "to": WORKING})


def _first_restore(served: Served, run: M2Run, bench: Bench) -> None:
    """Steps 7 and 8, in the same server."""
    a = run.versions()[0]
    _write_decision(served, run, bench, "first", FIRST)
    arguments = {"version": a, "op_id": new_ulid()}
    _step(run, bench.project, "restore.A", lambda: served.call("version.restore", arguments))
    run.recovered = {
        "unsaved": recovered(bench.project, run.states["before.restore.A"].files[run.edit.path]),
        "first": recovered(bench.project, run.decision_bytes["first"]),
    }
    _step(run, bench.project, "restore.A.retried", lambda: served.call("version.restore", arguments))


def _append_link(project: Path, link: str) -> None:
    """The user's edit of `spec.md`: `link` appended, to a regular file inside the copy, through no link."""
    spec = project / SPEC
    assert not spec.is_symlink() and spec.is_file(), f"{spec} isn't a regular file"
    assert spec.resolve().parent == project.resolve(), f"{spec} resolves outside the copy"
    descriptor = os.open(spec, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW)
    try:
        os.write(descriptor, link.encode("utf-8"))
    finally:
        os.close(descriptor)


def _approve_and_retitle(served: Served, run: M2Run, bench: Bench) -> None:
    """Step 9, in the same server."""
    project = bench.project
    _write_decision(served, run, bench, "approved", APPROVED)
    written = run.payload("write.approved")
    approve = {
        "op_id": new_ulid(),
        "id": written["decision"],
        "decision_sha256": run.payload("read.approved")["decision_sha256"],
        **APPROVAL,
    }
    _step(run, project, "approve", lambda: served.call("record.approve_decision", approve))
    run.replies["read.accepted"] = served.call("record.read", {"path": written["path"]})
    path = _write_decision(served, run, bench, "retitled", RETITLED)
    written = run.payload("write.retitled")
    link = f"\nThe M2 gate's decision: [{written['decision']}]({path}).\n"

    def linked() -> dict[str, Any]:
        _append_link(project, link)
        return {}

    _step(run, project, "spec.linked", linked)
    retitle = {
        "op_id": new_ulid(),
        "decision_id": written["decision"],
        "sha256": written["sha256"],
        "title": NEW_TITLE,
    }
    _step(run, project, "retitle", lambda: served.call("record.write_decision", retitle), after="draft")
    run.replies["diff.B.draft"] = served.call("version.diff", {"from": run.versions()[1], "to": WORKING})


def _killed_restore(bench: Bench, project: Path, version: str, point: str) -> tuple[str, int | None]:
    """A restore of `version` in `project`, in a server of its own, stopped with SIGKILL at the pause point
    `point`: the restore's op_id and the server's exit status."""
    pauses = bench.root / f"pauses-{len(list(bench.root.glob('pauses-*')))}"
    pauses.mkdir()
    served = bench.served({PAUSE_DIR: str(pauses), PAUSE_AT: point})
    op_id = new_ulid()
    try:
        assert served.call("project.open", {"folder": str(project)})["status"] == "ok"
        served.send(
            "tools/call", {"name": "version.restore", "arguments": {"version": version, "op_id": op_id}}
        )
        ready = signal_file(pauses, point, "ready")
        # The server writes the ready file from its own process; a server that ends first ends the wait too.
        wait_until(
            lambda: ready.exists() or served.returncode is not None,
            WAIT_S,
            what=f"the restore to reach {point}",
        )
        assert ready.exists(), f"the restore never reached {point}"
    finally:
        served.kill()
    return op_id, served.returncode


def copy_state(source: Path, target: Path) -> Path:
    """A copy of the project `source`, its git dir and benchhand's state included, with no link, contained."""
    shutil.copytree(source, target, symlinks=False)
    assert_contained(target)
    return target


def _killed(run: M2Run, bench: Bench) -> None:
    """Step 10: the draft copied, then a restore to B killed in each copy, each copied once more."""
    draft = run.states["draft"]
    first_decision = sorted(draft.decisions)[0]
    paths = {INSTALLED: run.edit.path, CHECKED: first_decision}
    projects = {INSTALLED: bench.project, CHECKED: copy_state(bench.project, bench.root / "draft-checked")}
    for kind in KILLS:
        project, point = projects[kind], f"{kind}({paths[kind]})"
        killed = Killed(point, paths[kind], project, bench.root / f"{project.name}-aborted")
        killed.op_id, killed.status = _killed_restore(bench, project, run.versions()[1], point)
        run.states[f"killed.{kind}"] = read_state(project)
        copy_state(project, killed.aborted)
        run.kills[kind] = killed


def _resumed(run: M2Run, bench: Bench, kind: str) -> None:
    """Step 11, in the killed restore's first copy."""
    b, project = run.versions()[1], run.kills[kind].project
    served = bench.served()
    try:
        run.replies[f"open.interrupted.{kind}"] = served.call("project.open", {"folder": str(project)})
        run.replies[f"guide.interrupted.{kind}"] = served.call("flow.guide", {})
        save = {"message": "Blocked", "op_id": new_ulid()}
        _step(run, project, f"save.blocked.{kind}", lambda: served.call("version.save", save))
        step = f"replay.resume.{kind}"
        _step(run, project, step, lambda: served.call("write.replay", {"direction": "resume"}))
        run.states[f"resumed.{kind}"] = run.states[step]
        if kind == INSTALLED:
            run.replies["diff.B.resumed"] = served.call("version.diff", {"from": b, "to": WORKING})
            run.replies["record.read.end"] = served.call("record.read", {"path": run.edit.path})
            run.replies["guide.end"] = served.call("flow.guide", {})
        served.close()
    finally:
        served.kill()


def _aborted(run: M2Run, bench: Bench, kind: str) -> None:
    """Step 12, in the killed restore's second copy."""
    killed = run.kills[kind]
    served = bench.served()
    try:
        run.replies[f"open.interrupted.again.{kind}"] = served.call(
            "project.open", {"folder": str(killed.aborted)}
        )
        step = f"replay.abort.{kind}"
        _step(run, killed.aborted, step, lambda: served.call("write.replay", {"direction": "abort"}))
        run.states[f"aborted.{kind}"] = run.states[step]
        retry = {"version": run.versions()[1], "op_id": killed.op_id}
        _step(run, killed.aborted, f"restore.retried.{kind}", lambda: served.call("version.restore", retry))
        served.close()
    finally:
        served.kill()


def run_m2(venv: Path, root: Path, project: Path, edit: Edit) -> M2Run:
    """M2's flow on the copy `project` of a record, through the `benchhand mcp` of `venv`, with servers started in
    `root` and a home of their own under it. A copy with a path that resolves outside it is refused before any
    server starts."""
    assert_contained(project)
    bench = Bench(venv, root, root / "home", project)
    bench.home.mkdir()
    run = M2Run(edit)
    served = bench.served()
    try:
        run.tools = served.request("tools/list", {})["tools"]
        run.replies["project.open"] = open_or_init(served, project)
        _first_two_versions(served, run, bench)
        _first_restore(served, run, bench)
        _approve_and_retitle(served, run, bench)
        served.close()
    finally:
        served.kill()
    _killed(run, bench)
    for kind in KILLS:
        _resumed(run, bench, kind)
        _aborted(run, bench, kind)
    return run


def recovered(project: Path, data: bytes) -> list[str]:
    """The files under the project's `.benchhand/recovered/` that hold exactly `data`."""
    return sorted(
        path.relative_to(project).as_posix()
        for path in (project / RECOVERED).rglob("*")
        if path.is_file() and path.read_bytes() == data
    )


def copied(source: Path, target: Path) -> Path:
    """A copy of the record `source` at `target`, without its `.git/` and benchhand's local state, resolved. A link
    in the record is copied as the file or folder it names, so nothing the flow writes reaches the record or what
    it links to, and no path of the copy resolves outside it."""
    shutil.copytree(source, target, symlinks=False, ignore=shutil.ignore_patterns(*LOCAL))
    resolved = target.resolve()
    assert_contained(resolved)
    return resolved


# The checks


def _expect(run: M2Run, step: str, expected: State) -> None:
    """The copy's state after `step` is `expected`, file by file, then `<W>/head` and the intent."""
    after = run.states[step]
    paths = sorted(set(after.files) | set(expected.files))
    differ = [path for path in paths if after.files.get(path) != expected.files.get(path)]
    assert not differ, f"{step} left these files other than expected: {differ}"
    assert (after.head, after.intent) == (expected.head, expected.intent), step


def _unchanged(run: M2Run, step: str, changes: dict[str, bytes | None] | None = None) -> None:
    """`step` changed no file but those of `changes`, to their bytes, and neither `<W>/head` nor the intent."""
    before = run.states[f"before.{step}"]
    _expect(run, step, State(before.with_files(changes or {}), before.head, before.intent))


def _saves_own(path: str) -> bool:
    """Whether a save writes `path`: `.gitignore`, for its lines, and the version's documents."""
    return path == GITIGNORE or path.startswith(f"{SAVED}/")


def _restored(base: dict[str, bytes], saved: dict[str, bytes]) -> dict[str, bytes]:
    """The files a restore from `base` to a version leaves, given `saved`, the files the flow read right after it
    saved that version: each of the version's own files, the record's, as it was saved, and a save's own files as
    `base` holds them, since a restore installs only the files the version captured (project/restore.py)."""
    own = {path: data for path, data in base.items() if _saves_own(path)}
    return dict(
        sorted({**own, **{path: data for path, data in saved.items() if not _saves_own(path)}}.items())
    )


def _untracked(run: M2Run, project: Path) -> set[str]:
    """The record's files that no version tracks, since they aren't source: those A's commit leaves out."""
    return set(run.states["save.A"].files) - set(tree_files(project, run.commits()[0]))


def _differ(run: M2Run, project: Path, commit: str, files: dict[str, bytes]) -> list[str]:
    """The paths where the tree of the draft commit `commit` doesn't hold `files`: a draft is the capture of the
    record's source (project/capture.py), so neither the record's untracked files nor a save's own are in it. None
    when it holds exactly the rest."""
    untracked = _untracked(run, project)
    tree = tree_files(project, commit)
    wanted = {p: d for p, d in files.items() if p not in untracked and not _saves_own(p)}
    return sorted(path for path in set(tree) | set(wanted) if tree.get(path) != wanted.get(path))


def _check_saves(run: M2Run, project: Path) -> None:
    """Each save leaves every file but its own as it was, with `<W>/head` at its version commit and no intent; its
    own are `.gitignore` and the version's documents. Its commit's tree holds every file then, but the record's
    files that aren't source (project/capture.py), which are the same at both saves: only Markdown files at the
    record's top level other than `spec.md`, such as its README."""
    untracked: list[list[str]] = []
    for name, commit in zip(("A", "B"), run.commits(), strict=True):
        step = f"save.{name}"
        before, after = run.states[f"before.{step}"], run.states[step]
        saved = tree_files(project, commit)
        assert {path for path in saved if _saves_own(path)} >= {GITIGNORE, f"{SAVED}/checks.json"}, sorted(
            saved
        )
        source = {path: data for path, data in before.files.items() if not _saves_own(path)}
        _expect(
            run, step, State({**source, **{p: d for p, d in saved.items() if _saves_own(p)}}, commit, False)
        )
        assert {path: after.files.get(path) for path in saved} == saved, (
            f"{step}'s tree isn't the files it saved"
        )
        untracked.append(sorted(set(after.files) - set(saved)))
    assert untracked[0] == untracked[1], untracked
    source = [path for path in untracked[0] if "/" in path or not path.endswith(".md") or path == SPEC]
    assert not source, f"the saves left source out of their trees: {source}"


def _check_edits(run: M2Run) -> None:
    """Each `record.edit` changes the part's field alone, and `machine.edit` no file of the record."""
    edit = run.edit
    for step, value in (("record.edit", edit.second), ("record.edit.unsaved", edit.unsaved)):
        before = run.states[f"before.{step}"].files[edit.path].decode("utf-8")
        assert run.replies[step]["status"] == "ok", run.replies[step]
        _unchanged(run, step, {edit.path: edit.edited(before, value).encode("utf-8")})
    _unchanged(run, "machine.edit")


def _side(version: str, commit: str) -> dict[str, str]:
    return {"version": version, "version_commit": commit}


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
    assert (diff["from"], diff["to"]) == (
        _side(a["version"], a["version_commit"]),
        _side(b["version"], b["version_commit"]),
    )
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
    assert (working["from"], working["to"]) == (
        _side(b["version"], b["version_commit"]),
        {"version": WORKING},
    )
    assert [{k: v for k, v in c.items() if k != "reasons"} for c in working["changes"]] == [
        edit.change(edit.second, edit.unsaved)
    ]
    assert working["machines"] == []


def _check_written(run: M2Run, name: str, request: dict[str, Any]) -> dict[str, Any]:
    """The decision `name` holds what `request` asked for, on disk and in its write's reply, its write changed no
    other file, and `record.read` gives its bytes: its front matter."""
    written, data = run.payload(f"write.{name}"), run.decision_bytes[name]
    _unchanged(run, f"write.{name}", {written["path"]: data})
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
    """Step 8: the restore to A leaves the files the flow read when it saved A (`_restored`), `<W>/head` at A and
    no intent, and
    the retry of its op_id gives its reply and changes nothing."""
    restored = run.payload("restore.A")
    a = run.commits()[0]
    assert (restored["direction"], restored["version"], restored["to"]) == ("resume", run.versions()[0], a)
    before = run.states["before.restore.A"].files
    _expect(run, "restore.A", State(_restored(before, run.states["save.A"].files), a, False))
    assert run.recovered["unsaved"], "the restore to A kept no copy of the unsaved edit"
    assert run.recovered["first"], "the restore to A kept no copy of the decision A lacks"
    assert run.payload("restore.A.retried") == restored
    _unchanged(run, "restore.A.retried")


def _check_approval(run: M2Run) -> None:
    """Step 9's approval: the file holds every field it had, with the status and the approval for the digest
    `record.read` gave; no other file changed; the reply's digest is the file's, and `record.read` of it gives the
    approval's digest again, so the approval is current."""
    before = _check_written(run, "approved", APPROVED)
    written, approved = run.payload("write.approved"), run.payload("approve")
    digest = run.payload("read.approved")["decision_sha256"]
    assert (approved["decision"], approved["path"], approved["status"]) == (
        written["decision"],
        written["path"],
        "accepted",
    )
    data = run.states["approve"].files[written["path"]]
    _unchanged(run, "approve", {written["path"]: data})
    front, body = decision_file(data)
    approval = front.pop("approval")
    assert (front, body) == ({**before, "status": "accepted"}, APPROVED["body"]), data
    stamp = approval.pop("at", "")
    # An explicit `by` is recorded as given and says so: `by_source` is `call` (store/approval 0.2.0).
    assert approval == {**APPROVAL, "by_source": "call", "decision_sha256": digest}, approval
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", stamp), stamp
    assert approved["sha256"] == hashlib.sha256(data).hexdigest()
    reread = run.payload("read.accepted")
    assert (reread["sha256"], reread["decision_sha256"]) == (approved["sha256"], digest), reread


def _check_retitle(run: M2Run, project: Path) -> None:
    """Step 9's retitle: the decision's file moves to the new title's path, holding every field it had but the
    title; `spec.md` changes in its link line alone; no other file changes; the reply's digest is the new file's."""
    before = _check_written(run, "retitled", RETITLED)
    written, retitled = run.payload("write.retitled"), run.payload("retitle")
    identifier, old = written["decision"], written["path"]
    new = f"{DECISIONS}/{identifier}-{NEW_SLUG}.md"
    linked = run.states["before.retitle"]
    spec = linked.files[SPEC]
    assert spec == run.states["before.spec.linked"].files[SPEC] + (
        f"\nThe M2 gate's decision: [{identifier}]({old}).\n".encode()
    )
    _unchanged(run, "spec.linked", {SPEC: spec})
    data = run.states["draft"].files.get(new, b"")
    rewritten = spec.replace(f"]({old}).\n".encode(), f"]({new}).\n".encode())
    assert rewritten.count(f"]({new})".encode()) == 1 and rewritten != spec
    goal = run.states["draft"].head
    assert goal is not None and goal != linked.head, "the retitle's plan left <W>/head where it was"
    _expect(run, "draft", State(linked.with_files({old: None, new: data, SPEC: rewritten}), goal, False))
    wrong = _differ(run, project, goal, run.states["draft"].files)
    assert not wrong, f"the retitle's goal isn't the files it left: {wrong}"
    assert (retitled["decision"], retitled["path"], retitled["title"]) == (identifier, new, NEW_TITLE)
    assert (retitled["rewritten"], retitled["sha256"]) == ([SPEC], hashlib.sha256(data).hexdigest()), retitled
    front, body = decision_file(data)
    assert (front, body) == ({**before, "title": NEW_TITLE}, RETITLED["body"]), data


def _check_draft_diff(run: M2Run) -> None:
    """The diff from B to `@working` while both new decisions exist: B's exact side and `@working`, the part's
    field back at A's value, and each decision as an added entity holding its id, title and status."""
    b, commit = run.versions()[1], run.commits()[1]
    diff, edit = run.payload("diff.B.draft"), run.edit
    assert (diff["from"], diff["to"]) == (_side(b, commit), {"version": WORKING})
    decisions = [c for c in diff["changes"] if c["kind"] == "decision"]
    others = [
        {k: v for k, v in c.items() if k != "reasons"} for c in diff["changes"] if c["kind"] != "decision"
    ]
    assert others == [edit.change(edit.second, edit.start)], diff
    expected = {
        run.payload("write.approved")["decision"]: (APPROVED["title"], "accepted"),
        run.payload("write.retitled")["decision"]: (NEW_TITLE, "proposed"),
    }
    assert [(c["key"], c["op"], "before" in c, c.get("field")) for c in decisions] == [
        (key, "added", False, None) for key in sorted(expected)
    ], decisions
    held = {c["key"]: (c["after"]["title"], c["after"]["status"]) for c in decisions}
    assert held == expected, decisions
    assert diff["machines"] == [] and diff["bump"] is not None and diff["reasons"], diff


def _at_kill(run: M2Run, kind: str) -> dict[str, bytes]:
    """The files a restore from the draft to B leaves when killed at its `kind` point: each path the two differ in
    before the point's path, in path order, at B; that path at B once installed, or gone once its slot is checked;
    every other file as the draft held it."""
    draft, killed = run.states["draft"].files, run.kills[kind]
    goal = _restored(draft, run.states["save.B"].files)
    changed = sorted(path for path in set(draft) | set(goal) if draft.get(path) != goal.get(path))
    assert killed.path in changed, (killed.path, changed)
    at_goal = [path for path in changed if path < killed.path or (path == killed.path and kind == INSTALLED)]
    files = {path: data for path, data in draft.items() if path not in at_goal}
    files.update({path: goal[path] for path in at_goal if path in goal})
    if kind == CHECKED:
        files.pop(killed.path)
    return dict(sorted(files.items()))


def _check_killed(run: M2Run) -> None:
    """Step 10: each kill leaves the files `_at_kill` names, an intent, and `<W>/head` at the restore's start, a
    commit whose tree holds exactly the draft's files. At the check, the first decision is gone and the second
    still there."""
    draft = run.states["draft"]
    assert not draft.intent and len(draft.decisions) == 2
    for kind in KILLS:
        killed, state = run.kills[kind], run.states[f"killed.{kind}"]
        assert killed.status == -signal.SIGKILL, killed
        start = state.head
        assert start is not None and start not in run.commits()
        _expect(run, f"killed.{kind}", State(_at_kill(run, kind), start, True))
        wrong = _differ(run, killed.project, start, draft.files)
        assert not wrong, f"the {kind} kill's start isn't the draft: {wrong}"
    first, second = sorted(draft.decisions)
    checked = run.states[f"killed.{CHECKED}"].files
    assert first not in checked and checked.get(second) == draft.files[second]


def _check_resumed(run: M2Run, kind: str) -> None:
    """Step 11 in the `kind` kill's first copy: B's files, `<W>/head` at B and no intent, with every decision B
    lacks kept under `.benchhand/recovered/`."""
    b, project = run.commits()[1], run.kills[kind].project
    assert run.codes(f"open.interrupted.{kind}") == ["write.interrupted"]
    assert run.actions(f"guide.interrupted.{kind}") == [("write.replay", {"direction": "resume"})]
    blocked = f"save.blocked.{kind}"
    assert (run.replies[blocked]["status"], run.codes(blocked)) == ("error", ["write.interrupted"])
    _unchanged(run, blocked)
    replayed = run.payload(f"replay.resume.{kind}")
    assert (replayed["direction"], replayed["finished"], replayed["to"]) == ("resume", True, b)
    goal = _restored(run.states["draft"].files, run.states["save.B"].files)
    _expect(run, f"resumed.{kind}", State(goal, b, False))
    for path, data in run.states["draft"].decisions.items():
        assert recovered(project, data), f"the {kind} resume kept no copy of {path}, which B lacks"


def _check_end(run: M2Run) -> None:
    """Step 11's end, in the first kill's copy: the diff from B to `@working` is empty with B's exact side,
    `record.read` gives B's part, and the guide names `env.doctor` again."""
    version, commit = run.versions()[1], run.commits()[1]
    after = run.payload("diff.B.resumed")
    assert (after["from"], after["to"]) == (_side(version, commit), {"version": WORKING})
    assert (after["changes"], after["machines"], after["reasons"], after["bump"]) == ([], [], [], None)
    end, data = run.payload("record.read.end"), run.states["save.B"].files[run.edit.path]
    digest = hashlib.sha256(data).hexdigest()
    assert (end["path"], end["sha256"], end["text"]) == (run.edit.path, digest, data.decode("utf-8"))
    assert run.replies["guide.end"]["status"] == "ok"
    assert [tool for tool, _ in run.actions("guide.end")] == ["env.doctor"]


def _check_aborted(run: M2Run, kind: str) -> None:
    """Step 12 in the `kind` kill's second copy: the draft's files, `<W>/head` at the restore's start and no
    intent; the retry of the restore's op_id is `restore.aborted` and changes nothing."""
    start = run.states[f"killed.{kind}"].head
    assert run.codes(f"open.interrupted.again.{kind}") == ["write.interrupted"]
    replayed = run.payload(f"replay.abort.{kind}")
    assert (replayed["direction"], replayed["finished"], replayed["to"]) == ("abort", True, start)
    _expect(run, f"aborted.{kind}", State(run.states["draft"].files, start, False))
    retried = f"restore.retried.{kind}"
    assert (run.replies[retried]["status"], run.codes(retried)) == ("error", ["restore.aborted"])
    _unchanged(run, retried)


def check_m2(run: M2Run, project: Path) -> None:
    """What M2's flow gives on any record: each step's reply, by its payload and finding codes, and the copy's
    whole state after each operation that writes."""
    assert M2_TOOLS <= {tool["name"] for tool in run.tools}
    assert run.replies["project.open"]["status"] == "ok", run.replies["project.open"]
    assert run.replies["machine.list"]["status"] == "ok"
    for step, envelope in run.replies.items():
        if step.startswith("machine.new.guided."):
            assert (envelope["status"], envelope["payload"]["written"]) == ("refused", False), envelope
            errors = {each["code"] for each in envelope["findings"] if each["severity"] == "error"}
            assert errors == {"machine.field_missing"}, envelope["findings"]
            warned = {each["code"] for each in envelope["findings"] if each["severity"] == "warning"}
            # a recommended field left out only warns
            assert warned <= {"machine.field_unset"}, envelope["findings"]
        elif step.startswith("machine.new."):
            assert run.payload(step)["written"] is True
    assert run.payload("machine.edit")["changed"] == [MACHINE_FIELD]
    _check_saves(run, project)
    _check_edits(run)
    _check_versions(run)
    _check_written(run, "first", FIRST)
    _check_first_restore(run)
    _check_approval(run)
    _check_retitle(run, project)
    _check_draft_diff(run)
    _check_killed(run)
    for kind in KILLS:
        _check_resumed(run, kind)
        _check_aborted(run, kind)
    _check_end(run)
