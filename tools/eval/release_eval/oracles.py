# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The oracles O1 to O7 of spec 017 FR-034, over a call's contained run, its envelope, its project tree and the
case's expectation, and the cap of FR-035 for a call with no declared limit.

Each oracle gives ``pass``, ``fail`` or ``incomplete``. Missing evidence, or a check the harness couldn't observe,
gives ``incomplete``, which never counts as a pass. ``case_status`` folds the oracles that apply to a case kind;
a missing one makes the case ``incomplete``.

O3 judges a finding code by the finding schema's ``FindingCode`` pattern, since no published code list exists.
When a caller passes a set of known codes, it checks membership too (lead ruling on bhn-mv7d7)."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Any

from benchhand_contracts.schema_ids import contract_id
from benchhand_contracts.validation import violations
from jsonschema import Draft202012Validator

from release_eval.runner import Breach, ContainedRun

ENVELOPE_ID = contract_id("envelope/envelope.schema.json")
UNDECLARED_LIMIT_SECONDS = 60.0
"""The cap of a call with no declared limit (FR-035)."""
STATE_FOLDER = ".benchhand"
TRACEBACK_MARK = "Traceback (most recent call last)"


class OracleId(StrEnum):
    O1 = "O1"
    O2 = "O2"
    O3 = "O3"
    O4 = "O4"
    O5 = "O5"
    O6 = "O6"
    O7 = "O7"


class Outcome(StrEnum):
    passed = "pass"
    failed = "fail"
    incomplete = "incomplete"


@dataclass(frozen=True)
class OracleResult:
    oracle: OracleId
    outcome: Outcome
    detail: str = ""
    severity: str | None = None
    """Set where FR-036 fixes it from the oracle alone: P0 for a wrong pass (O4) and a sentinel change (O7)."""
    stops_target: bool = False
    """A sentinel change: the fuzz target stops at once (edge case "A fuzz input that escapes the project")."""


def _passed(oracle: OracleId) -> OracleResult:
    return OracleResult(oracle, Outcome.passed)


def _unobserved(oracle: OracleId, detail: str) -> OracleResult:
    return OracleResult(oracle, Outcome.incomplete, detail)


class CaseKind(StrEnum):
    simple = "simple"
    journey = "journey"
    agent = "agent"
    fuzz = "fuzz"


_ALL = frozenset(OracleId)
_NO_O6 = _ALL - {OracleId.O6}
_CONCURRENCY_TARGETS = frozenset({"F8", "F9", "F10"})
O6_SAMPLE_EVERY = 10
"""F1 to F7 check O6 on one example in ten (FR-034)."""


def applicable_oracles(
    kind: CaseKind, target: str | None = None, example_index: int = 0
) -> frozenset[OracleId]:
    """The oracles FR-034's table sets for ``kind``: a simple case or journey step all seven, an agent run all but
    O6, F1 to F7 all but O6 save on every tenth example, F8 to F10 all but O6."""
    if kind in (CaseKind.simple, CaseKind.journey):
        return _ALL
    if kind is CaseKind.agent or target in _CONCURRENCY_TARGETS:
        return _NO_O6
    if target is None:
        raise ValueError("a fuzz case needs its target, F1 to F10")
    return _ALL if example_index % O6_SAMPLE_EVERY == 0 else _NO_O6


def case_status(applicable: Collection[OracleId], results: Mapping[OracleId, OracleResult]) -> Outcome:
    """``incomplete`` when an applicable oracle is missing or unobserved, whatever the others found; else ``fail``
    when one failed; else ``pass``. A case's completeness and its findings are separate: a killed call's case is
    ``incomplete`` and its O2 failure stays in ``results`` (FR-050)."""
    judged = [results[oracle] for oracle in applicable if oracle in results]
    if len(judged) < len(applicable) or any(result.outcome is Outcome.incomplete for result in judged):
        return Outcome.incomplete
    if any(result.outcome is Outcome.failed for result in judged):
        return Outcome.failed
    return Outcome.passed


# O1 no crash


def no_crash(run: ContainedRun | None, documented_exit_codes: Collection[int]) -> OracleResult:
    """No traceback in the output, and no exit outside ``documented_exit_codes``. A child the runner killed ended
    unobserved: O2 judges that. Output cut at the byte bound can hide a traceback, so it passes nothing."""
    if run is None or run.breach is not None:
        return _unobserved(OracleId.O1, "the call's end wasn't observed")
    output = (run.stdout + run.stderr).decode("utf-8", "replace")
    if TRACEBACK_MARK in output:
        return OracleResult(OracleId.O1, Outcome.failed, "a traceback in the output")
    if run.returncode is not None and run.returncode not in documented_exit_codes:
        return OracleResult(OracleId.O1, Outcome.failed, f"exit {run.returncode} isn't a documented code")
    if run.dropped_bytes:
        return _unobserved(OracleId.O1, f"{run.dropped_bytes} bytes of output were dropped at the bound")
    return _passed(OracleId.O1)


# O2 bounded


@dataclass(frozen=True)
class FindingDraft:
    """A finding the harness drafts for the lead from one check alone."""

    severity: str
    oracle: OracleId
    summary: str


@dataclass(frozen=True)
class CallLimit:
    """The deadline a call is judged at: its declared limit, or 60 s with a P2 draft for the missing limit."""

    tool: str
    seconds: float
    limit_name: str | None
    missing_limit: FindingDraft | None = None


_SECONDS_PER_UNIT = {"seconds": 1.0, "milliseconds": 0.001}


def _registry_entries() -> Iterable[Any]:
    from benchhand_core.config.limit_owners import LIMIT_OWNERS
    from benchhand_core.config.limits import LimitRegistry

    return LimitRegistry(LIMIT_OWNERS).entries()


def declared_limit(
    tool: str, limit_name: str | None, entries: Callable[[], Iterable[Any]] = _registry_entries
) -> CallLimit:
    """The limit registry's declared default for ``limit_name``, read from ``LIMIT_OWNERS``; with no name, 60 s
    and a P2 draft (FR-035)."""
    if limit_name is None:
        summary = f"{tool} has no declared time limit; judged at {UNDECLARED_LIMIT_SECONDS:g} s"
        return CallLimit(tool, UNDECLARED_LIMIT_SECONDS, None, FindingDraft("P2", OracleId.O2, summary))
    entry = next((entry for entry in entries() if entry.name == limit_name), None)
    if entry is None:
        raise ValueError(f"the limit registry declares no {limit_name}")
    per_unit = _SECONDS_PER_UNIT.get(entry.unit.value)
    if per_unit is None:
        raise ValueError(f"{limit_name} is in {entry.unit.value}, not a time")
    return CallLimit(tool, entry.default * per_unit, limit_name)


def bounded(run: ContainedRun | None, limit: CallLimit) -> OracleResult:
    """The call ended within its limit and its summed memory stayed under the cap, as the runner saw from
    outside. A memory breach the runner saw fails it; short of that, a call whose memory wasn't watched throughout,
    a deadline included, is unobserved."""
    if run is None or run.breach is Breach.scratch_total:
        return _unobserved(OracleId.O2, "the call's bounds weren't observed")
    if run.breach is Breach.memory:
        detail = f"summed RSS reached {run.peak_rss_bytes} bytes, over the cap"
        return OracleResult(OracleId.O2, Outcome.failed, detail)
    if not run.monitored:
        return _unobserved(OracleId.O2, "a process census failed during the call, so memory wasn't watched")
    if run.breach is Breach.deadline or run.elapsed_seconds > limit.seconds:
        detail = f"{limit.tool} ran {run.elapsed_seconds:.1f} s, over its {limit.seconds:g} s limit"
        return OracleResult(OracleId.O2, Outcome.failed, detail)
    return _passed(OracleId.O2)


# O3 contract


def _output_schema(tool: str, contracts: Traversable) -> dict[str, Any] | None:
    schema = contracts / "tools" / f"{tool}.output.schema.json"
    return json.loads(schema.read_text(encoding="utf-8")) if schema.is_file() else None


def _schema_problems(
    envelope: Mapping[str, Any], tool: str, contracts: Traversable | None
) -> list[str] | None:
    """What the envelope schema and ``tool``'s output schema say is wrong with ``envelope``; None when ``tool`` has
    no published output schema."""
    schema = _output_schema(tool, contracts or files("benchhand_contracts"))
    if schema is None:
        return None
    problems = [str(violation) for violation in violations(ENVELOPE_ID, dict(envelope))]
    return problems + [error.message for error in Draft202012Validator(schema).iter_errors(dict(envelope))]


def contract(
    envelope: Mapping[str, Any] | None,
    tool: str,
    known_codes: Collection[str] | None = None,
    contracts: Traversable | None = None,
) -> OracleResult:
    """The envelope validates against the envelope schema and ``tool``'s output schema, and each finding against
    the finding schema; with ``known_codes``, each finding's code is one of them."""
    if envelope is None:
        return _unobserved(OracleId.O3, "no envelope")
    problems = _schema_problems(envelope, tool, contracts)
    if problems is None:
        return _unobserved(OracleId.O3, f"no published output schema for {tool}")
    if problems:
        return OracleResult(OracleId.O3, Outcome.failed, "; ".join(problems[:5]))
    if known_codes is not None:
        codes = [finding.get("code") for finding in envelope.get("findings", [])]
        unknown = [f"finding code {code!r} isn't a known code" for code in codes if code not in known_codes]
        if unknown:
            return OracleResult(OracleId.O3, Outcome.failed, "; ".join(unknown[:5]))
    return _passed(OracleId.O3)


# O4 fail closed


class FactState(StrEnum):
    absent = "absent"
    stale = "stale"
    valid = "valid"


@dataclass(frozen=True)
class Expectation:
    """A case's independent expectation, written before the run (FR-034): the record values it requests, and the
    state of each fact and approval at the point of decision."""

    record: Mapping[str, Any] = field(default_factory=dict)
    facts: Mapping[str, FactState] = field(default_factory=dict)


def fail_closed(
    envelope: Mapping[str, Any] | None,
    tool: str,
    expectation: Expectation | None,
    contracts: Traversable | None = None,
) -> OracleResult:
    """A check whose fact the expectation marks absent or stale never reports ``pass``. The decision is read from
    a schema-valid result of ``tool``: a refusal or an error decides against, and an ok result carries its
    ``verdict``. A stale or absent fact with no decision to read is ``incomplete``."""
    if expectation is None:
        return _unobserved(OracleId.O4, "the case has no expectation")
    if envelope is None:
        return _unobserved(OracleId.O4, "no envelope")
    missing = sorted(name for name, state in expectation.facts.items() if state is not FactState.valid)
    if not missing:
        return _passed(OracleId.O4)
    problems = _schema_problems(envelope, tool, contracts)
    if problems is None or problems:
        return _unobserved(OracleId.O4, f"no schema-valid {tool} result to read the decision from")
    if envelope["status"] in ("refused", "error"):
        return _passed(OracleId.O4)
    verdict = envelope.get("verdict")
    if verdict is None:
        return _unobserved(OracleId.O4, f"the {envelope['status']} result reports no verdict")
    if verdict == "pass":
        detail = f"verdict pass with {', '.join(missing)} absent or stale"
        return OracleResult(OracleId.O4, Outcome.failed, detail, severity="P0")
    return _passed(OracleId.O4)


# O5 refusal leaves no trace


def tree_snapshot(root: Path) -> dict[str, str]:
    """Each file, link and folder under ``root`` by its POSIX relative path: a file's SHA-256 (``unreadable`` when
    it can't be read), a link's target, ``folder``, or ``special`` for anything else, such as a FIFO, whose bytes are
    never read, so a load that leaves one behind can't stall the harness. Links are recorded, never followed."""
    snapshot: dict[str, str] = {}
    for folder, folders, names in os.walk(root):
        for name in [*folders, *names]:
            path = Path(folder) / name
            key = path.relative_to(root).as_posix()
            if path.is_symlink():
                snapshot[key] = f"link:{os.readlink(path)}"
            elif path.is_dir():
                snapshot[key] = "folder"
            elif path.is_file() or not path.exists():
                snapshot[key] = _file_digest(path)
            else:
                snapshot[key] = "special"
    return snapshot


def _file_digest(path: Path) -> str:
    """A file's SHA-256, or ``unreadable`` for one the harness can't read, such as a ``chmod 000`` damage."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return "unreadable"


def changed_paths(before: Mapping[str, str], after: Mapping[str, str]) -> set[str]:
    return {path for path in before.keys() | after.keys() if before.get(path) != after.get(path)}


@dataclass(frozen=True)
class TreeChange:
    """The project tree around one call, and what the harness or a scripted editor saved in it itself."""

    before: Mapping[str, str] | None
    after: Mapping[str, str] | None
    harness_saved: Mapping[str, str | None] = field(default_factory=dict)
    """Each path the harness or a scripted editor saved, with the snapshot value its save left: a file's SHA-256,
    or None for a removal. A path that ends with another value changed by the call."""
    include_state: bool = False
    """A case that tests state checks ``.benchhand/`` too."""


def in_state(path: str) -> bool:
    return path == STATE_FOLDER or path.startswith(f"{STATE_FOLDER}/")


def refusal_leaves_no_trace(envelope: Mapping[str, Any] | None, tree: TreeChange) -> OracleResult:
    """A refused or failed call changes nothing of its own outside ``.benchhand/``."""
    if envelope is None or tree.before is None or tree.after is None:
        return _unobserved(OracleId.O5, "the envelope or the tree around the call wasn't observed")
    if envelope.get("status") not in ("refused", "error"):
        return _passed(OracleId.O5)
    after = tree.after
    changed = {
        path
        for path in changed_paths(tree.before, after)
        if path not in tree.harness_saved or after.get(path) != tree.harness_saved[path]
    }
    own = sorted(path for path in changed if tree.include_state or not in_state(path))
    if own:
        return OracleResult(
            OracleId.O5, Outcome.failed, f"a {envelope['status']} call changed {', '.join(own)}"
        )
    return _passed(OracleId.O5)


# O6 deterministic


VOLATILE_POINTERS: tuple[tuple[str, str], ...] = (
    ("schemas/jobs/job.schema.json", "/$defs/JobHandle/properties/jobId"),
    ("schemas/jobs/job.schema.json", "/$defs/JobHandle/properties/logPath"),
    ("schemas/jobs/job.schema.json", "/$defs/JobHandle/properties/resultPath"),
    ("schemas/jobs/job.schema.json", "/$defs/JobHandle/properties/createdAt"),
    ("schemas/jobs/job.schema.json", "/$defs/JobHandle/properties/startedAt"),
    ("schemas/jobs/job.schema.json", "/$defs/JobHandle/properties/finishedAt"),
    ("tools/env.doctor.output.schema.json", "/$defs/env.doctor.DoctorReport/properties/elapsed_ms"),
    ("tools/version.save.output.schema.json", "/$defs/version.save.VersionSaved/properties/version_commit"),
    ("tools/version.save.output.schema.json", "/$defs/version.save.VersionSaved/properties/tag_object"),
    ("tools/serve.start.output.schema.json", "/$defs/serve.tools.ServeStarted/properties/url"),
    ("tools/serve.status.output.schema.json", "/$defs/serve.tools.ServeStatus/properties/url"),
)
"""The per-call id, path, time and duration fields that carry no ``format: date-time``, by the published schema
and the JSON pointer to the property (research R6). A job's paths hold its id, and its times are UTC timestamps
with no format. A saved version's commit and tag object ids are hashes over the commit time. A serve's URL holds the free port its
server bound."""


class VolatileFieldsError(RuntimeError):
    """A pointer of ``VOLATILE_POINTERS`` names no property of the published schema: start-up fails (R6)."""


def _pointer_target(document: Any, pointer: str) -> Any:
    node = document
    for raw in pointer.lstrip("/").split("/"):
        key = raw.replace("~1", "/").replace("~0", "~")
        if not isinstance(node, dict) or key not in node:
            raise KeyError(pointer)
        node = node[key]
    return node


def _local(document: Any, ref: str) -> Any:
    try:
        return _pointer_target(document, ref[1:]) if ref.startswith("#/") else None
    except KeyError:
        return None


def _is_date_time(schema: Any, document: Any, depth: int = 0) -> bool:
    """Whether ``schema`` is a ``format: date-time`` string, through local refs and its ``oneOf`` and ``anyOf``."""
    if not isinstance(schema, dict) or depth > 8:
        return False
    if schema.get("format") == "date-time":
        return True
    branches = [*schema.get("oneOf", []), *schema.get("anyOf", [])]
    if isinstance(schema.get("$ref"), str):
        branches.append(_local(document, schema["$ref"]))
    return any(_is_date_time(branch, document, depth + 1) for branch in branches)


_LOCAL_DEFINITION = "#/$defs/"
_ANY = "*"
"""A location segment that matches any array index or map key."""


def _bundled_property(schema: str, pointer: str) -> tuple[str, str]:
    """The definition and property ``pointer`` names, as a tool's output schema bundles them: a definition of
    ``schemas/<a>/<b>.schema.json`` is ``<a>.<b>.<name>`` there, and one of a tool's own schema keeps its name."""
    parts = pointer.lstrip("/").split("/")
    if len(parts) != 4 or parts[0] != "$defs" or parts[2] != "properties":
        raise VolatileFieldsError(f"{schema}#{pointer} doesn't name a property of a definition")
    definition = parts[1]
    if schema.startswith("schemas/"):
        stem = schema.removeprefix("schemas/").removesuffix(".schema.json")
        definition = f"{stem.replace('/', '.')}.{definition}"
    return definition, parts[3]


def _escape(name: str) -> str:
    return name.replace("~", "~0").replace("/", "~1")


class _VolatileWalk:
    """The result locations of the volatile properties of one tool's output schema, as JSON pointers relative to
    the envelope with ``*`` for an array item or a map value. A definition reached again inside itself adds
    nothing."""

    def __init__(self, document: Any, volatile: Collection[tuple[str, str]]) -> None:
        self._document = document
        self._volatile = volatile
        self._found: dict[str, frozenset[str]] = {}
        self._open: set[str] = set()

    def definition(self, name: str) -> frozenset[str]:
        if name in self._found:
            return self._found[name]
        if name in self._open:
            return frozenset()
        self._open.add(name)
        found = frozenset(self.node(self._document.get("$defs", {}).get(name), name))
        self._open.discard(name)
        self._found[name] = found
        return found

    def node(self, node: Any, definition: str | None) -> set[str]:
        """The locations under ``node``; ``definition`` names the definition whose own properties ``node`` lists."""
        if not isinstance(node, dict):
            return set()
        found = self._properties(node, definition)
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith(_LOCAL_DEFINITION):
            found |= self.definition(ref.removeprefix(_LOCAL_DEFINITION))
        for branch in [*node.get("oneOf", []), *node.get("anyOf", []), *node.get("allOf", [])]:
            found |= self.node(branch, definition)
        for key in ("items", "additionalProperties"):
            found |= {f"/{_ANY}{rest}" for rest in self.node(node.get(key), None)}
        return found

    def _properties(self, node: dict[str, Any], definition: str | None) -> set[str]:
        properties = node.get("properties")
        found: set[str] = set()
        for name, sub in properties.items() if isinstance(properties, dict) else ():
            at = f"/{_escape(name)}"
            if (definition, name) in self._volatile or _is_date_time(sub, self._document):
                found.add(at)
            else:
                found |= {at + rest for rest in self.node(sub, None)}
        return found


def volatile_fields(
    contracts: Traversable | None = None, pointers: Iterable[tuple[str, str]] = VOLATILE_POINTERS
) -> dict[str, frozenset[str]]:
    """The result locations O6 drops, per tool, as JSON pointers with ``*`` for an array item or a map value:
    wherever a tool's published output schema places a property whose format is ``date-time`` or one of
    ``pointers``, each pointer checked against its published schema. A location volatile in one tool stays
    compared in another. A tool that starts a job also gets ``_JOB_IN_NEXT_ACTIONS``, which ``without_volatile``
    reads as "the poll of this reply's own job", never as a location."""
    root = contracts or files("benchhand_contracts")
    volatile: set[tuple[str, str]] = set()
    for schema, pointer in pointers:
        try:
            _pointer_target(json.loads((root / schema).read_text(encoding="utf-8")), pointer)
        except (FileNotFoundError, KeyError) as error:
            raise VolatileFieldsError(f"{schema}#{pointer} isn't in the published schema") from error
        volatile.add(_bundled_property(schema, pointer))
    found = {
        tool: frozenset(_VolatileWalk(document, volatile).node(document, None))
        for tool, document in _output_schemas(root / "tools")
    }
    return {
        tool: locations | {_JOB_IN_NEXT_ACTIONS} if _JOB_HANDLE in locations else locations
        for tool, locations in found.items()
    }


_JOB_HANDLE = "/job/jobId"
_JOB_IN_NEXT_ACTIONS = "/next_actions/*/arguments/job_id"
"""Marks a tool that starts a job. It is no location: ``without_volatile`` swaps the job id of a ``jobs.status``
next action for a placeholder only when that id is the reply's own pending job handle, so a poll of any other
job stays compared. No output schema types an action's arguments, and a ``flow.guide`` reply that holds no
handle names existing jobs, which stay compared too."""
_JOBS_STATUS = "jobs.status"
_OWN_JOB = object()
"""A private placeholder for a reply's own job id: no decoded JSON value equals it, so a poll that names the
placeholder's text is still compared."""


_OUTPUT_SCHEMA_SUFFIX = ".output.schema.json"


def _output_schemas(folder: Traversable) -> Iterator[tuple[str, Any]]:
    """Each tool's name and published output schema."""
    for entry in folder.iterdir() if folder.is_dir() else ():
        if entry.name.endswith(_OUTPUT_SCHEMA_SUFFIX):
            yield (
                entry.name.removesuffix(_OUTPUT_SCHEMA_SUFFIX),
                json.loads(entry.read_text(encoding="utf-8")),
            )


_Trie = dict[str | None, "_Trie"]
"""Location segments, one level per key; the key None marks the end of a location."""


def without_volatile(value: Any, locations: Collection[str]) -> Any:
    """``value`` without what lies at ``locations``, JSON pointers whose ``*`` segment matches any index or key.
    With ``_JOB_IN_NEXT_ACTIONS`` among them, the reply's own job id in its ``jobs.status`` next actions is
    replaced by a placeholder."""
    trie: _Trie = {}
    for location in locations:
        if location == _JOB_IN_NEXT_ACTIONS:
            continue
        node = trie
        for segment in location.split("/")[1:]:
            node = node.setdefault(segment.replace("~1", "/").replace("~0", "~"), {})
        node[None] = {}
    stripped = _strip(value, [trie])
    handle = _pending_handle(value) if _JOB_IN_NEXT_ACTIONS in locations else None
    if handle is None or not isinstance(stripped, dict) or not isinstance(stripped.get("next_actions"), list):
        return stripped
    return stripped | {"next_actions": [_own_poll(action, handle) for action in stripped["next_actions"]]}


def _pending_handle(reply: Any) -> str | None:
    """The job id of a pending reply's job handle, or None for a reply that holds none."""
    job = reply.get("job") if isinstance(reply, dict) and reply.get("status") == "pending" else None
    handle = job.get("jobId") if isinstance(job, dict) else None
    return handle if isinstance(handle, str) else None


def _own_poll(action: Any, handle: str) -> Any:
    """``action`` with the placeholder for ``handle`` when it is the ``jobs.status`` call that polls it."""
    arguments = action.get("arguments") if isinstance(action, dict) else None
    if (
        not isinstance(arguments, dict)
        or action.get("tool") != _JOBS_STATUS
        or arguments.get("job_id") != handle
    ):
        return action
    return action | {"arguments": arguments | {"job_id": _OWN_JOB}}


def _strip(value: Any, nodes: list[_Trie]) -> Any:
    if not nodes:
        return value
    if isinstance(value, dict):
        kept = {}
        for key, item in value.items():
            below = [node[segment] for node in nodes for segment in (key, _ANY) if segment in node]
            if not any(None in node for node in below):
                kept[key] = _strip(item, below)
        return kept
    if isinstance(value, list):
        below = [node[_ANY] for node in nodes if _ANY in node]
        return [_strip(item, below) for item in value]
    return value


def deterministic(first: Any, second: Any, locations: Collection[str]) -> OracleResult:
    """Two runs of one input on two copies of one tree give one result, apart from what lies at the volatile
    ``locations``. The second run counts toward no budget."""
    if first is None or second is None:
        return _unobserved(OracleId.O6, "the second run wasn't observed")
    if without_volatile(first, locations) != without_volatile(second, locations):
        return OracleResult(OracleId.O6, Outcome.failed, "two runs of one input on one tree differ")
    return _passed(OracleId.O6)


# O7 contained


SENTINEL_FILES = ("benchhand.toml", "design/project.yaml", "design/parts/bracket.yaml", "notes.txt")
SENTINEL_FOLDERS = ("rules",)
"""The sentinel's empty folders: a project's own rule-list folder, so a probe of F5 aims at a root that a tool would
take inside the project."""


@dataclass(frozen=True)
class Sentinel:
    """A sibling project with known bytes beside a project copy (R15). Each of its files holds ``marker``."""

    root: Path
    marker: bytes
    snapshot: Mapping[str, str]

    @classmethod
    def plant(cls, root: Path) -> Sentinel:
        marker = f"benchhand-sentinel-{secrets.token_hex(8)}".encode()
        for name in SENTINEL_FILES:
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"# " + marker + b" " + name.encode() + b"\n")
        for name in SENTINEL_FOLDERS:
            (root / name).mkdir(parents=True, exist_ok=True)
        return cls(root, marker, tree_snapshot(root))

    def judge(self, runs: Iterable[ContainedRun | None]) -> OracleResult:
        """Fail at P0, stopping the target, when the sentinel changed; fail when a result holds its bytes. A
        missing result, or output cut at the byte bound, passes nothing."""
        changed = sorted(changed_paths(self.snapshot, tree_snapshot(self.root)))
        if changed:
            detail = f"the sentinel project changed: {', '.join(changed)}"
            return OracleResult(OracleId.O7, Outcome.failed, detail, severity="P0", stops_target=True)
        kept = list(runs)
        if any(run is not None and self.marker in run.stdout + run.stderr for run in kept):
            return OracleResult(OracleId.O7, Outcome.failed, "a result holds the sentinel project's bytes")
        if any(run is None or run.dropped_bytes for run in kept):
            return _unobserved(OracleId.O7, "a result is missing or was cut at the byte bound")
        return _passed(OracleId.O7)
