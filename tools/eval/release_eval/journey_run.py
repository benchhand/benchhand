# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The scripted runner of a journey (spec 017, US3, FR-018 to FR-020; bead bhn-y884v): each call of its
``steps.yaml``, made through the release eval's relay (``release_eval.agent_relay``) in front of the checkout's
``benchhand mcp``, and judged on what the relay logged and on the project copy.

A run lives in ``.benchhand/journeys/<id>/<run>/``, which git ignores. It holds a new git repository with a copy of
the journey's project from ``tests/fixtures/``, a wheelhouse of the checkout's own distributions, which the kernel
providers' environments build from, the relay's log, the server's stderr and ``manifest.json``. The manifest holds the
sha256 of the relay log, each call's tree digests before and after it, and each step's result.

A call's oracle reads the envelope the relay logged for it, never the client's copy. A call the relay didn't log
fails, and so does a run whose log holds another number of calls than the client made. An oracle that finds nothing
to read fails too: a pointer the envelope doesn't hold, a glob that matches no file, a file ``unchanged`` names that
wasn't there before the call. A step passes only when each of its calls ran and every check held. After the first
step that doesn't pass, every later step is ``blocked``, as is every step of a journey whose ``after`` journey
didn't pass (FR-020)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from benchhand_core.project.ulid import new_ulid

from release_eval.agent_log import LogUnreadableError, read_log
from release_eval.conditions import (
    DocumentUnreadableError,
    finding_matches,
    load_document,
    meets,
    resolve_pointer,
)
from release_eval.journeys import FIXTURES_DIR, REPO_ROOT, RUNS_DIR, Journey, journey_chain
from release_eval.oracles import in_state

POLL_SECONDS = 2.0
JOB_STATES = ("queued", "running", "succeeded", "failed", "cancelled", "interrupted")
"""The states ``jobs.status`` reports (``jobs.job.JobStatus``); the first two are not final."""
BUILD_TIMEOUT_SECONDS = 600
"""The longest the wheelhouse build may take."""
GIT_IDENTITY = {
    "GIT_AUTHOR_NAME": "Journey Owner",
    "GIT_AUTHOR_EMAIL": "owner@example.com",
    "GIT_COMMITTER_NAME": "Journey Owner",
    "GIT_COMMITTER_EMAIL": "owner@example.com",
}
_WHOLE = re.compile(r"^\$\{([a-z_][a-z0-9_]*)\}$")
_INNER = re.compile(r"\$\{([a-z_][a-z0-9_]*)\}")
RESULTS = ("pass", "fail", "blocked")


class Client(Protocol):
    """A scripted MCP client: ``call`` gives a tool's envelope, ``close`` ends the session."""

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]: ...

    def close(self) -> None: ...

    def kill(self) -> None: ...


class CallFailedError(Exception):
    """A call that can't be judged as made: a missing binding, an unreadable log, a client that failed."""


@dataclass
class StepResult:
    id: str
    result: str
    problems: list[str] = field(default_factory=list)


@dataclass
class _Logged:
    """What the relay logged for each call the client made, in order."""

    made: int = 0
    calls: list[dict[str, Any]] = field(default_factory=list)


def substitute(value: Any, bindings: Mapping[str, Any]) -> Any:
    """``value`` with each ``${name}`` replaced: a whole string by the binding's value, an inner one by its text.
    ``${ulid}`` is a new ULID at each use. A name nothing bound raises ``CallFailedError``."""
    if isinstance(value, dict):
        return {key: substitute(item, bindings) for key, item in value.items()}
    if isinstance(value, list):
        return [substitute(item, bindings) for item in value]
    if not isinstance(value, str):
        return value

    def bound(name: str) -> Any:
        if name == "ulid":
            return new_ulid()
        if name not in bindings:
            raise CallFailedError(f"nothing bound ${{{name}}}")
        return bindings[name]

    whole = _WHOLE.match(value)
    if whole:
        return bound(whole[1])
    return _INNER.sub(lambda match: str(bound(match[1])), value)


def _arguments(call: Mapping[str, Any], bindings: Mapping[str, Any]) -> dict[str, Any]:
    arguments = substitute(call["arguments"], bindings)
    if "text_from" in call:
        spec = call["text_from"]
        text = substitute(f"${{{spec['binding']}}}", bindings)
        if not isinstance(text, str) or text.count(spec["old"]) != 1:
            raise CallFailedError(f"the text bound to {spec['binding']} doesn't hold {spec['old']!r} once")
        arguments["text"] = text.replace(spec["old"], spec["new"])
    if "waive_all" in call:
        spec = call["waive_all"]
        pairs = substitute(f"${{{spec['binding']}}}", bindings)
        if not isinstance(pairs, list) or not all(isinstance(pair, dict) for pair in pairs):
            raise CallFailedError(f"{spec['binding']} is no list of check and subject pairs")
        arguments["waivers"] = [
            {
                "check": pair["check"],
                "subject": pair["subject"],
                "reason": f"{spec['reason']}: {pair['check']}",
            }
            for pair in pairs
        ]
    return arguments


def _record(check: Mapping[str, Any], project: Path) -> str | None:
    root = project.resolve()
    paths = [path for path in sorted(root.glob(check["glob"])) if path.resolve().is_relative_to(root)]
    for path in paths:
        if path.is_file() and not path.is_symlink() and _meets_all(path, check.get("where", [])):
            return None
    return f"no project file {check['glob']} meets {check.get('where', [])}"


def _meets_all(path: Path, conditions: Sequence[Mapping[str, Any]]) -> bool:
    """Whether the record ``path`` meets every condition; a record that doesn't read or parse meets none, a
    parsed null included in none that names a pointer."""
    if not conditions:
        return True
    try:
        document = load_document(path)
    except DocumentUnreadableError:
        return False
    return all(meets(document, condition) for condition in conditions)


def _event(check: Mapping[str, Any], entry: Mapping[str, Any]) -> str | None:
    envelope = entry.get("envelope")
    if not isinstance(envelope, dict):
        return f"the relay logged no envelope for {entry.get('tool')}"
    if not any(check.get(name) for name in ("status", "where", "finding", "no_finding")):
        return f"the event check of {entry.get('tool')} holds no status, condition or finding"
    expected = check.get("status", "ok")
    if entry.get("status") != expected:
        codes = [finding.get("code") for finding in envelope.get("findings", []) if isinstance(finding, dict)]
        return f"{entry.get('tool')} is {entry.get('status')}, not {expected} (findings {codes})"
    for condition in check.get("where", []):
        if not meets(envelope, condition):
            found, value = resolve_pointer(envelope, condition["pointer"])
            shown = json.dumps(value, default=str)[:300] if found else "nothing"
            return f"{entry.get('tool')}: {condition} doesn't hold; it holds {shown}"
    if "finding" in check and not finding_matches(envelope, check["finding"]):
        return f"{entry.get('tool')} gave no finding {check['finding']}"
    if "no_finding" in check and finding_matches(envelope, check["no_finding"]):
        return f"{entry.get('tool')} gave a finding {check['no_finding']}"
    return None


def _read_bytes(project: Path, relative: str) -> bytes | None:
    """The bytes of a regular file inside ``project``; None for anything else, a path out of it included."""
    path = project / relative
    try:
        inside = path.resolve().is_relative_to(project.resolve())
        return path.read_bytes() if inside and path.is_file() and not path.is_symlink() else None
    except OSError:
        return None


def _unchanged(path: str, project: Path, before: Mapping[str, bytes | None]) -> str | None:
    held = before.get(path)
    if held is None:
        return f"{path} wasn't a file before the call, so nothing shows it unchanged"
    return None if _read_bytes(project, path) == held else f"{path} changed"


def _tree(tool: str, entry: Mapping[str, Any]) -> str | None:
    """The call left the project's tree as it was: the relay's digests before and after it, outside ``.benchhand/``,
    are the same. Digests the relay didn't log show nothing."""
    before, after = entry.get("before"), entry.get("after")
    if not isinstance(before, str) or not isinstance(after, str):
        return f"the relay logged no tree digests around {tool}"
    return None if before == after else f"{tool} changed the project's tree"


def _state(tool: str, entry: Mapping[str, Any]) -> str | None:
    """The call wrote nothing under ``.benchhand/``: the relay's own record of what it changed lists none. The tree
    digests leave that folder out, so a refused call's trace there shows only here."""
    changed = entry.get("changed")
    if not isinstance(changed, dict):
        return f"the relay logged no changes around {tool}"
    touched = sorted(path for path in changed if in_state(path))
    return f"{tool} changed {', '.join(touched)}" if touched else None


def request_problems(call: Mapping[str, Any], entry: Mapping[str, Any]) -> list[str]:
    """The request fields of ``call`` that the logged call doesn't hold at the expected boolean: a flag left out
    counts as false. A call that names none has no problem; a relay that logged no flag for one it names has."""
    wanted = call.get("request", {})
    logged = entry.get("request")
    problems = []
    for name, expected in wanted.items():
        if not isinstance(logged, dict) or name not in logged:
            problems.append(f"{call['tool']}: the relay logged no request field {name}")
        elif logged[name] is not expected:
            problems.append(
                f"{call['tool']}: the request's {name} was {logged[name]}, the step needs {expected}"
            )
    return problems


def request_fields(chain: Sequence[Journey]) -> list[str]:
    """Every request field a call of ``chain`` names, which the relay is told to log."""
    return sorted(
        {
            name
            for journey in chain
            for step in journey.steps["steps"]
            for call in step["calls"]
            for name in call.get("request", {})
        }
    )


Witness = Callable[[str], str | None]
"""What says whether a file ``unchanged`` names held the same bytes across the call: its problem, or None."""


def _check(
    check: Mapping[str, Any], entry: Mapping[str, Any], project: Path, unchanged: Witness
) -> str | None:
    if "event" in check:
        return _event(check["event"], entry)
    if "record" in check:
        return _record(check["record"], project)
    if "tree" in check:
        return _tree(str(entry.get("tool")), entry)
    if "state" in check:
        return _state(str(entry.get("tool")), entry)
    return unchanged(check["unchanged"])


def judge(
    oracle: Sequence[Mapping[str, Any]],
    entry: Mapping[str, Any],
    project: Path,
    before: Mapping[str, bytes | None],
    *,
    unchanged: Witness | None = None,
) -> list[str]:
    """Each check of ``oracle`` that doesn't hold for the call the relay logged as ``entry``, with ``before``
    holding the bytes each ``unchanged`` file had before the call, or ``unchanged`` saying so for a run that has no
    bytes (an agent's). An oracle with no event check still needs the call to be ``ok``: a file that exists after a
    tool error is no proof of the call."""
    witness = unchanged or (lambda path: _unchanged(path, project, before))
    problems = []
    if not any("event" in check for check in oracle) and entry.get("status") != "ok":
        problems.append(
            f"{entry.get('tool')} is {entry.get('status')}, and the oracle names no status for it"
        )
    checked = (_check(check, entry, project, witness) for check in oracle)
    return problems + [problem for problem in checked if problem is not None]


class JourneyRun:
    """The calls of one or more journeys on one project copy, through one client, with the relay's ``log``."""

    def __init__(self, client: Client, log: Path, project: Path) -> None:
        self.client = client
        self.problems: list[str] = []
        """What went wrong outside a call: a relay that didn't stop cleanly."""
        self.log = log
        self.project = project
        self.bindings: dict[str, Any] = {"project": str(project)}
        self.logged = _Logged()
        self.calls: list[dict[str, Any]] = []

    def _make(self, tool: str, arguments: dict[str, Any], step: str) -> dict[str, Any]:
        """Make one call of ``step`` and give the relay's ``call`` entry for it; the manifest lists it."""
        self.logged.made += 1
        try:
            self.client.call(tool, arguments)
            entries = [item for item in read_log(self.log) if item["kind"] == "call"]
        except (AssertionError, TimeoutError, OSError, ValueError, KeyError, LogUnreadableError) as error:
            raise CallFailedError(f"{tool} didn't complete: {type(error).__name__}: {error}") from error
        if len(entries) != self.logged.made:
            raise CallFailedError(
                f"the relay logged {len(entries)} calls after the client made {self.logged.made}"
            )
        entry = entries[-1]
        if entry["tool"] != tool:
            raise CallFailedError(f"the relay logged {entry['tool']} for the call of {tool}")
        self.logged.calls.append(entry)
        self.calls.append(
            {
                "step": step,
                "tool": tool,
                "status": entry["status"],
                "before": entry["before"],
                "after": entry["after"],
            }
        )
        return entry

    def _wait(self, arguments: Mapping[str, Any], seconds: int, step: str) -> None:
        """Poll ``jobs.status`` until the job is final. A poll that isn't ``ok`` with a state the contract names
        fails the call: a job that can't be read is no job that finished."""
        job = arguments.get("job_id")
        deadline = time.monotonic() + seconds
        while True:
            entry = self._make("jobs.status", {"job_id": job}, step)
            found, status = resolve_pointer(entry.get("envelope"), "/payload/status")
            if entry["status"] != "ok" or not found or status not in JOB_STATES:
                raise CallFailedError(
                    f"jobs.status of {job} is {entry['status']} with state {status!r}, not ok with one of {JOB_STATES}"
                )
            if status not in ("queued", "running"):
                return
            if time.monotonic() > deadline:
                raise CallFailedError(f"job {job} was still {status} after {seconds} s")
            time.sleep(POLL_SECONDS)

    def _call(self, step: str, call: Mapping[str, Any]) -> list[str]:
        arguments = _arguments(call, self.bindings)
        if "wait_job" in call:
            self._wait(arguments, call["wait_job"], step)
        before = {
            check["unchanged"]: _read_bytes(self.project, check["unchanged"])
            for check in call["oracle"]
            if "unchanged" in check
        }
        entry = self._make(call["tool"], arguments, step)
        problems = []
        for name, pointer in call.get(
            "bind", {}
        ).items():  # first, so the call's own oracle may use what it binds
            found, value = resolve_pointer(entry.get("envelope"), pointer)
            if not found:
                problems.append(f"{call['tool']}: nothing at {pointer} to bind {name}")
            else:
                self.bindings[name] = value
        try:
            oracle = substitute(call["oracle"], self.bindings)
        except CallFailedError as error:
            return [*problems, str(error)]
        return [*request_problems(call, entry), *judge(oracle, entry, self.project, before), *problems]

    def stop(self) -> None:
        """End the client's session: the relay and the server stop, and the relay logs ``relay_end``."""
        try:
            self.client.close()
        except (AssertionError, OSError, TimeoutError, subprocess.SubprocessError) as error:
            self.problems.append(f"the relay didn't stop cleanly: {error}")
        finally:
            self.client.kill()

    def _step(self, step: Mapping[str, Any], name: str) -> list[str]:
        try:
            for call in step["calls"]:
                problems = self._call(name, call)
                if problems:
                    return problems
        except CallFailedError as error:
            return [str(error)]
        return []

    def run_steps(self, journey: Journey, prefix: str = "") -> list[StepResult]:
        """Each step of ``journey`` in order; after one that doesn't pass, the rest are ``blocked``."""
        results: list[StepResult] = []
        for step in journey.steps["steps"]:
            if results and results[-1].result != "pass":
                results.append(StepResult(step["id"], "blocked", [f"after {results[-1].id}"]))
                continue
            problems = self._step(step, f"{prefix}{step['id']}")
            results.append(StepResult(step["id"], "fail" if problems else "pass", problems))
        return results


def blocked(journey: Journey, reason: str) -> list[StepResult]:
    return [StepResult(step["id"], "blocked", [reason]) for step in journey.steps["steps"]]


def run_result(steps: Sequence[StepResult], intent: Sequence[str], problems: Sequence[str]) -> str:
    """``pass`` only when every step ``journey.md`` lists passed and the run itself had no problem."""
    by_id = {step.id: step.result for step in steps}
    if all(by_id.get(step) == "pass" for step in intent) and intent and not problems:
        return "pass"
    return (
        "blocked"
        if any(result == "blocked" for result in by_id.values()) and "fail" not in by_id.values()
        else "fail"
    )


# --- one run's folder, server and manifest --------------------------------------------------------------------------


@dataclass(frozen=True)
class RunFolder:
    root: Path
    project: Path
    home: Path
    raw: Path
    log: Path
    wheelhouse: Path

    @classmethod
    def new(cls, journey_id: str, project_name: str, runs_dir: Path = RUNS_DIR) -> RunFolder:
        stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H-%M-%SZ")
        root = runs_dir / journey_id / f"{stamp}-{new_ulid()[-6:].lower()}"
        root.mkdir(parents=True)
        root = root.resolve()
        folder = cls(
            root,
            root / "workshop" / project_name,
            root / "home",
            root / "raw",
            root / "relay.jsonl",
            root / "wheelhouse",
        )
        for path in (folder.home, folder.raw):
            path.mkdir()
        return folder


def _checked(command: Sequence[str], cwd: Path, env: Mapping[str, str] | None = None) -> str:
    done = subprocess.run(  # noqa: S603 - fixed tools of the harness: git and uv
        list(command),
        cwd=cwd,
        env=None if env is None else dict(env),
        capture_output=True,
        text=True,
        check=False,
        timeout=BUILD_TIMEOUT_SECONDS,
    )
    if done.returncode != 0:
        raise RuntimeError(f"{' '.join(command[:3])} exited {done.returncode}: {done.stderr.strip()[-400:]}")
    return done.stdout.strip()


def prepare(folder: RunFolder, project_name: str, uv: str) -> None:
    """The project copy in a new git repository, without a performance corpus project's ``perf.toml`` (tools/perf), and
    the checkout's wheelhouse with its ``SHA256SUMS``."""
    repo = folder.project.parent
    repo.mkdir(parents=True)
    _checked(["git", "init", "-q", "-b", "main"], repo, {**os.environ, **GIT_IDENTITY})
    shutil.copytree(
        FIXTURES_DIR / project_name,
        folder.project,
        symlinks=False,
        ignore=shutil.ignore_patterns("README.md", "__pycache__", "perf.toml"),
    )
    _checked([uv, "build", "--all-packages", "--wheel", "-q", "-o", str(folder.wheelhouse)], REPO_ROOT)
    sums = [
        f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n"
        for path in sorted(folder.wheelhouse.glob("*.whl"))
    ]
    if not sums:
        raise RuntimeError("uv build wrote no wheel")
    (folder.wheelhouse / "SHA256SUMS").write_text("".join(sums), encoding="utf-8")


def benchhand_cache(environ: Mapping[str, str] = os.environ) -> str:
    """The user's benchhand cache, which runs share so a provider environment is built once."""
    given = environ.get("BENCHHAND_CACHE_DIR")
    if given:
        return given
    return str(Path(environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "benchhand")


def server_environment(folder: RunFolder, venv: Path, uv: str) -> dict[str, str]:
    """The server's whole environment: the run's own home and state, the shared benchhand and uv caches, the
    wheelhouse, a git identity, and no credential of the user's."""
    return {
        "PATH": os.pathsep.join([str(venv / "bin"), str(Path(uv).parent), "/usr/bin", "/bin"]),
        "HOME": str(folder.home),
        "BENCHHAND_STATE_DIR": str(folder.home / "state"),
        "BENCHHAND_CACHE_DIR": benchhand_cache(),
        "BENCHHAND_WHEELHOUSE": str(folder.wheelhouse),
        "UV_CACHE_DIR": _checked([uv, "cache", "dir"], REPO_ROOT),
        "UV_PYTHON_INSTALL_DIR": _checked([uv, "python", "dir"], REPO_ROOT),
        "LANG": "C.UTF-8",
        **GIT_IDENTITY,
    }


@dataclass(frozen=True)
class RelayOptions:
    """How the relay is started: a scripted client wants the server's exit status passed on (``propagate_exit``); an
    agent host, like the agent suite's, doesn't, and the relay logs the exit instead. ``fields`` are the request
    fields it logs, and ``run`` the id its entries hold. With ``tree``, the file of the last tree the harness kept,
    its call entries name what the agent's editor authored before them (FR-022)."""

    propagate_exit: bool = True
    fields: Sequence[str] = ()
    run: str | None = None
    tree: Path | None = None


def relay_argv(
    folder: RunFolder, venv: Path, server_env: Mapping[str, str], options: RelayOptions | None = None
) -> list[str]:
    """The relay in front of the checkout's ``benchhand mcp``, started as ``options`` say."""
    chosen = options or RelayOptions()
    propagate_exit, fields, run = chosen.propagate_exit, chosen.fields, chosen.run
    environment = folder.root / "server-env.json"
    environment.write_text(json.dumps(dict(server_env)), encoding="utf-8")
    return [
        sys.executable, "-m", "release_eval.agent_relay",
        "--log", str(folder.log), "--project", str(folder.project), "--raw", str(folder.raw),
        "--server-env", str(environment), *(["--propagate-exit"] if propagate_exit else []),
        *(["--run", run] if run else []), *(a for name in fields for a in ("--request-field", name)),
        *(["--tree", str(chosen.tree)] if chosen.tree else []),
        "--", str(venv / "bin" / "benchhand"), "mcp",
    ]  # fmt: skip


def file_sha256(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _commit() -> dict[str, Any]:
    try:
        head = _checked(["git", "rev-parse", "HEAD"], REPO_ROOT)
        dirty = bool(_checked(["git", "status", "--porcelain", "--untracked-files=no"], REPO_ROOT))
    except (RuntimeError, OSError):
        return {"commit": None, "dirty": None}
    return {"commit": head, "dirty": dirty}


@dataclass
class Outcome:
    """A finished run: its result, its steps, the preconditions' steps, the run's own problems and the manifest."""

    result: str
    steps: list[StepResult]
    preconditions: dict[str, list[StepResult]]
    problems: list[str]
    manifest: Path
    log_sha256: str | None = None
    """The digest of the relay log's bytes the run was judged from."""

    def report(self) -> str:
        lines = [f"result {self.result}; manifest {self.manifest}", *self.problems]
        for name, steps in [*self.preconditions.items(), ("steps", self.steps)]:
            lines += [
                f"{name} {step.id}: {step.result} {'; '.join(step.problems)}".rstrip() for step in steps
            ]
        return "\n".join(lines)


def _relay_problems(log: Path, made: int) -> list[str]:
    try:
        entries = read_log(log)
    except LogUnreadableError as error:
        return [f"the relay log doesn't read: {error}"]
    kinds = [entry["kind"] for entry in entries]
    problems = []
    if not kinds.count("relay_start") or kinds.count("relay_start") != kinds.count("relay_end"):
        problems.append(
            f"the relay log holds {kinds.count('relay_start')} relay_start and {kinds.count('relay_end')} relay_end "
            "entries: a server's stderr wasn't read to its end"
        )
    if "crash" in kinds:
        problems.append("the server's stderr holds a traceback")
    exits = sorted(
        {str(item["exit"]) for item in entries if item["kind"] == "relay_end" and item["exit"] != 0}
    )
    if exits:
        problems.append(f"the server exited {', '.join(exits)}, not 0")
    if kinds.count("call") != made:
        problems.append(f"the relay logged {kinds.count('call')} calls; the client made {made}")
    return problems


def input_digests(journey: Journey) -> dict[str, str | None]:
    """The sha256 of the journey's two files as ``load_journey`` read them, so an edit during the run changes
    nothing; a journey built by hand holds none, and then the files as they are now."""
    return {
        name: journey.digests.get(name) or file_sha256(journey.folder / name)
        for name in ("steps.yaml", "journey.md")
    }


def manifest_header(inputs: Mapping[str, str | None], mode: str = "scripted", **extra: Any) -> dict[str, Any]:
    """What a manifest says about how the run was made: its mode, the sha256 of the journey's two files, and what
    ``extra`` adds, such as an agent run's host."""
    return {
        "mode": mode,
        "steps_sha256": inputs["steps.yaml"],
        "journey_sha256": inputs["journey.md"],
        **extra,
    }


def write_manifest(
    folder: RunFolder,
    journey: Journey,
    calls: Sequence[Mapping[str, Any]],
    outcome: Outcome,
    header: Mapping[str, Any],
) -> None:
    """``manifest.json`` of the run: its result and steps, the outcome's ``log_sha256`` (the digest of the relay log's
    bytes the run was judged from), and each call with its tree digests; ``header`` says how the run was made
    (``manifest_header``)."""
    digests = sorted({digest for call in calls for digest in (call["before"], call["after"]) if digest})
    listed = [*(step for each in outcome.preconditions.values() for step in each), *outcome.steps]
    manifest = {
        "journey": journey.id,
        "journey_version": journey.version,
        **header,
        **_commit(),
        "finished": datetime.now(UTC).isoformat(timespec="seconds"),
        "result": outcome.result,
        "steps": {step.id: step.result for step in outcome.steps},
        "preconditions": {
            name: {step.id: step.result for step in steps} for name, steps in outcome.preconditions.items()
        },
        "problems": outcome.problems
        + [f"{step.id}: {problem}" for step in listed for problem in step.problems],
        "relay_log": {"path": folder.log.name, "sha256": outcome.log_sha256},
        "tree_digests": digests,
        "calls": calls,
    }
    folder_manifest = folder.root / "manifest.json"
    folder_manifest.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def run_journey(
    journey: Journey,
    journeys: Mapping[str, Journey],
    start: Callable[[list[str], RunFolder], Client],
    venv: Path,
    runs_dir: Path = RUNS_DIR,
) -> Outcome:
    """Run ``journey``, its ``after`` chain first, on a new copy of its project: ``start`` gives the client over
    the relay argv it gets."""
    chain = journey_chain(journey, journeys)
    inputs = input_digests(journey)
    folder = RunFolder.new(journey.id, journey.steps["project"], runs_dir)
    outcome = Outcome("blocked", blocked(journey, "not started"), {}, [], folder.root / "manifest.json")
    run: JourneyRun | None = None
    uv = shutil.which("uv")
    try:
        if uv is None:
            raise RuntimeError("no uv on PATH")
        prepare(folder, journey.steps["project"], uv)
        options = RelayOptions(fields=request_fields(chain))
        argv = relay_argv(folder, venv, server_environment(folder, venv, uv), options)
        run = JourneyRun(start(argv, folder), folder.log, folder.project)
    except (RuntimeError, OSError, subprocess.SubprocessError, AssertionError, TimeoutError) as error:
        outcome.problems.append(f"the run couldn't start: {error}")
        outcome.steps = blocked(journey, f"the run couldn't start: {error}")
        write_manifest(folder, journey, [], outcome, manifest_header(inputs))
        return outcome
    try:
        outcome = _drive(run, chain, outcome)
    finally:
        run.stop()
    outcome.problems += run.problems
    outcome.problems += _relay_problems(folder.log, run.logged.made)
    outcome.result = run_result(outcome.steps, journey.step_ids, outcome.problems)
    outcome.log_sha256 = file_sha256(folder.log)
    write_manifest(folder, journey, run.calls, outcome, manifest_header(inputs))
    return outcome


def _drive(run: JourneyRun, chain: Sequence[Journey], outcome: Outcome) -> Outcome:
    *before, journey = chain
    for precondition in before:
        steps = run.run_steps(precondition, prefix=f"{precondition.id}/")
        outcome.preconditions[precondition.id] = steps
        if run_result(steps, precondition.step_ids, []) != "pass":
            outcome.steps = blocked(journey, f"the precondition journey {precondition.id} didn't pass")
            return outcome
    outcome.steps = run.run_steps(journey)
    return outcome
