# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The advisory flow engine (design-v8.7 §5 Flow graph; O3; M3.8; bead bhn-ni4ib.38): the activation over v8's
facts and the evaluation of the transitions out of the current stage.

:func:`read_facts` loads the project's flow, ``flow.toml`` with the shipped stages when it has no ``[[stages]]``
(:func:`~benchhand_core.flow.loader.load_flow`), and builds one ``FlowConditionActivation`` from what the folder
and its store hold now, writing nothing:

- ``stage``: ``[flow] stage`` of ``benchhand.toml``, or the first stage when it names none;
- ``record``: the ids of ``requirements.toml`` and ``interfaces.toml`` and the part numbers of the folders under
  ``parts/`` whose ``part.toml`` loads;
- ``requirements``: each requirement with the outcome ``unknown``, since no build result measures one yet;
- ``decisions``: each decision with its status as read (§5 Decisions): an approval that is missing or stale reads
  as ``proposed``; a reviewer's verdict with its ``review``, the version it reviewed, that version's commit and its
  reviewer, which a condition compares with ``version.name`` and ``version.commit``, so a verdict on an older
  version, or on another commit saved under the newest version's name, reads as stale (bead bhn-khv8h);
- ``version``: the newest mainline version of the project, the commit its tag names, and the save checks of its
  ``checks.json``;
- ``build``: the checks of the newest version's most recent ``model.build`` attempt, as M3.7 wrote them: the
  ``checks.json`` of the attempt the job journal holds the newest committed row of, read only once that row says it
  succeeded and its job directory holds its receipt, its checks and its outputs
  (:mod:`benchhand_core.tools.build_facts`). The reader is the caller's (:data:`BuildChecks`), since only a tool body
  holds the job service: with none, before the newest version is known, with a project moved since that version was
  saved, or with an attempt that isn't credited, ``build`` is left out, so a condition that reads it is ``unknown``,
  with the reason, never met. An older attempt never stands in;
- ``rules.outputs.fidelity``: the shipped ``fidelity`` list's output at the stage; ``rules`` is unknown when it gives
  none, as for a flow with a stage of its own. A flow.toml that names rule
  lists of its own under ``[rules]`` makes ``rules`` unknown: those lists aren't read into ``rules.outputs`` yet,
  and the shipped output never stands in for the project's own ``fidelity``.

A fact that can't be read is left unknown, never guessed, and never read as empty: a ``requirements.toml`` that
doesn't load, an emptied one included, makes every condition that reads ``record`` or ``requirements`` unknown,
with the file's finding as the reason, as does a folder under ``parts/`` whose ``part.toml`` doesn't load for
``record``; a ``parts/`` or ``decisions/`` folder that exists and can't be listed makes ``record`` or ``decisions``
unknown; a version whose checks can't be read, or a newer tag of the project whose version holds no manifest
benchhand reads, leaves ``version`` out; and a flow.toml that exists and can't be read is the loader's finding, never
the shipped flow. :func:`conditions` evaluates each condition of each transition out of
the stage on that activation. Every condition only warns: a ``fail`` or ``unknown`` one
gives a ``flow.condition_unmet`` warning with the condition's own message and next action, and nothing here
refuses anything."""

from __future__ import annotations

import functools
import json
import os
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.cel.bundle_schema import RuleListKind
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.flow.activation_schema import (
    FlowBuildFacts,
    FlowConditionActivation,
    FlowDecisions,
    FlowRecordFacts,
    FlowRequirementResults,
    FlowVersionFacts,
)
from benchhand_contracts.models.flow.guide_schema import GuideCondition, Result
from benchhand_contracts.models.project.flow_schema import FlowFile, FlowStagePhase
from benchhand_contracts.models.record.common_schema import Stage
from pydantic import BaseModel, ValidationError

from benchhand_core.cel.activation import EvalRefused
from benchhand_core.cel.bundle import LoadedBundle, Origin, RuleListSource
from benchhand_core.cel.host import CelHost
from benchhand_core.cel.rule_lists import evaluate_rule_list, load_rule_lists
from benchhand_core.checks.fea import regional_findings
from benchhand_core.flow.cel import HostFlowCel
from benchhand_core.flow.definition import LoadedFlow
from benchhand_core.flow.findings import CONDITION_UNMET
from benchhand_core.flow.loader import load_flow, shipped_folder
from benchhand_core.project.checks.loaded import PARTS_DIR, RECORD_MISSING, LoadedProject, load_project
from benchhand_core.project.decisions import read_status
from benchhand_core.project.load import DECISIONS_DIR, FLOW_FILE
from benchhand_core.project.manifest import VERSION_DIR
from benchhand_core.project.read import read_bytes
from benchhand_core.project.store import Store, find_store
from benchhand_core.project.suggest import semver_core
from benchhand_core.project.versions import SavedVersions, VersionTag, saved_versions, tree_prefix

__all__ = [
    "BUILD_UNKNOWN",
    "BuildChecks",
    "Condition",
    "FlowFacts",
    "conditions",
    "current_stage",
    "project_flow",
    "read_facts",
    "stage_ids",
    "transition_to",
]

BUILD_UNKNOWN = "it reads build, and no job journal is open here to credit a build of the newest version from"
"""Why a condition that reads ``build`` is unknown when the caller gives no reader of the builds, as a call with no
job service does."""
_BUILD_NO_VERSION = "it reads build, and the project's newest version isn't known, so neither is its build"
_BUILD_MOVED = (
    "it reads build, and the newest version {version} was saved with the project at {saved}, not at {now} where it "
    "is now, so no build of it is read here"
)
BuildChecks = Callable[[Path, str, str], list[dict[str, Any]] | str]
"""Reads the build facts of the project in a folder: given the folder, the newest version's name and its commit, the
checks of its most recent build attempt once credited, each ``{check, subject, status, reason, message}``, or why
there is none to read. A condition reads each without its ``message``."""
_FACT_FIELDS = ("check", "subject", "status", "reason")
_VERSION_UNKNOWN = "it reads version, and the project has no named version whose save checks can be read"
_VERSION_UNREAD = (
    "it reads version, and the project's tag {tag} holds no manifest benchhand reads, so its newest version "
    "isn't known"
)
_RULES_OWN = "it reads rules, and the project's own rule lists ({names}) aren't read into rules.outputs yet"
_RULES_UNKNOWN = "it reads rules, and the fidelity list gives the stage no output"
_UNLISTED = "{folder}/ can't be listed ({error}), so what it holds isn't known"
_NO_VALUE = "its evaluation gave no value"
_INVALID = "it reads {name}, and what the project's files give for it isn't what a condition reads"
_FIDELITY_LIST = "fidelity.cel.toml"
_CHECKS_FILE = f"{VERSION_DIR}/checks.json"
_CHECKS_CAP = 4 * 1024 * 1024
_RECORD_STAGES = frozenset(each.value for each in Stage)


@dataclass(frozen=True)
class Condition:
    """One condition of a transition out of the stage, as one call evaluated it."""

    source: str
    """The stage the transition leaves."""
    to: str
    pointer: str
    cel: str
    message: str
    next: str
    result: Result
    reason: str | None = None
    own: bool = False
    """Whether the condition is the project's own flow.toml's, not the shipped flow's."""

    def model(self) -> GuideCondition:
        """The condition as the contract's shape. A condition with no reason leaves ``reason`` unset: the contract's
        ``reason`` is a string that may be absent, never null, and every dump here drops what is unset."""
        shown = {} if self.reason is None else {"reason": self.reason}
        return GuideCondition(
            to=self.to,
            pointer=self.pointer,
            cel=self.cel,
            message=self.message,
            next=self.next,
            result=self.result,
            **shown,
        )

    def finding(self) -> Finding | None:
        """The ``flow.condition_unmet`` warning of a condition that fails or is unknown, else None. It carries the
        condition's own message, its next action and its place in the flow, and it never refuses anything."""
        if self.result is Result.pass_:
            return None
        unmet = Finding(
            code=CONDITION_UNMET,
            severity=Severity.warning,
            subject=self.to,
            message=f"{self.message}",
            action=self.next,
        )
        # A place in the shipped flow is no place in the project; the payload's pointer names it.
        if not self.own:
            return unmet
        return unmet.model_copy(update={"path": FLOW_FILE, "pointer": f"{self.pointer}/cel"})


@dataclass(frozen=True)
class FlowFacts:
    """The project's flow, its current stage, and the activation of its conditions. ``unknown`` names each scope
    variable that can't be read now, with why: a condition that reads one is unknown."""

    flow: LoadedFlow
    stage: str
    activation: dict[str, Any]
    unknown: Mapping[str, str] = field(default_factory=dict)
    fidelity: str | None = None
    limitations: tuple[Finding, ...] = ()
    """An ``info`` finding for each ``fea.strength`` of the build that is ``unknown`` with ``fea.strength_regional``:
    the region's figures and its zones, as the check's message gives them, and no action."""

    @property
    def stages(self) -> list[str]:
        return stage_ids(self.flow.flow)

    @property
    def targets(self) -> list[str]:
        """The stages ``flow.advance`` may move to from the current stage, in flow order, each once."""
        found = [edge.to for edge in self.flow.flow.transitions or () if edge.from_ == self.stage]
        return list(dict.fromkeys(found))

    @property
    def phase(self) -> FlowStagePhase | None:
        """The phase of the current stage, as the flow in force gives it; None when the flow holds no such stage."""
        return next((each.phase for each in self.flow.flow.stages or () if each.id == self.stage), None)


@functools.cache
def _cel() -> HostFlowCel:
    return HostFlowCel()


def stage_ids(flow: FlowFile) -> list[str]:
    """The flow's stage ids, in flow order."""
    return [stage.id for stage in flow.stages or ()]


def current_stage(folder: Path, stage: str | None) -> str | None:
    """The stage of the project in ``folder`` whose ``[flow] stage`` is ``stage``: that one, or when it holds none
    the first stage of its flow; None when neither is there, as for a flow.toml that doesn't load."""
    if stage is not None:
        return stage
    loaded = _flow(folder)
    stages = stage_ids(loaded.flow) if isinstance(loaded, LoadedFlow) else []
    return stages[0] if stages else None


def transition_to(flow: FlowFile, source: str, to: str) -> int | None:
    """The index of the first transition from ``source`` to ``to``, or None when the flow has none."""
    return next(
        (
            index
            for index, edge in enumerate(flow.transitions or ())
            if edge.from_ == source and edge.to == to
        ),
        None,
    )


# --- reading the facts ------------------------------------------------------------------------------------------


def read_facts(
    folder: Path,
    project_id: str | None,
    project_path: str,
    stage: str | None,
    builds: BuildChecks | None = None,
) -> FlowFacts | list[Finding]:
    """The flow and the activation of the project in ``folder`` at ``stage``, ``[flow] stage`` as read, None for
    the first stage; the loader's findings of a flow.toml that doesn't load. ``project_id`` and ``project_path``
    find its versions in the store; a project no open has recorded has none. ``builds`` reads the newest version's
    build; None leaves ``build`` unknown."""
    loaded = _flow(folder)
    if not isinstance(loaded, LoadedFlow):
        return loaded
    stages = stage_ids(loaded.flow)
    current = stage if stage is not None else stages[0]
    project = load_project(folder)
    unknown = _unreadable(project)
    own_lists = sorted(loaded.flow.rules or ())
    # The shipped fidelity list never stands in for a list the project names: its output is read nowhere yet.
    fidelity = None if own_lists else _fidelity(current, stages)
    if fidelity is None:
        unknown["rules"] = _RULES_OWN.format(names=", ".join(own_lists)) if own_lists else _RULES_UNKNOWN
    activation: dict[str, Any] = {
        "stage": {"id": current, "index": stages.index(current) if current in stages else 0},
        "record": _record(project),
        "requirements": {"items": _requirements(project)},
        "decisions": {"items": _decisions(project)},
        "rules": {"outputs": {} if fidelity is None else {RuleListKind.fidelity.value: fidelity}},
    }
    version = _version(folder, project_id, project_path)
    read: list[dict[str, Any]] = []
    if isinstance(version, str):
        unknown.setdefault("version", version)
        unknown["build"] = _BUILD_NO_VERSION
    else:
        activation["version"], newest = version
        read = _build(activation, unknown, builds, (folder, project_path, newest))
    _drop_invalid(activation, unknown)
    typed = FlowConditionActivation.model_validate(activation).model_dump(mode="json", exclude_none=True)
    # A build that breaks its model is unknown, and so is every limitation read from it.
    limits = tuple(regional_findings(read)) if "build" in typed else ()
    return FlowFacts(loaded, current, typed, unknown, fidelity, limits)


_FACTS: Mapping[str, tuple[type[BaseModel], dict[str, Any] | None]] = {
    "record": (FlowRecordFacts, {"requirements": [], "interfaces": [], "parts": []}),
    "requirements": (FlowRequirementResults, {"items": []}),
    "decisions": (FlowDecisions, {"items": []}),
    "version": (FlowVersionFacts, None),
    "build": (FlowBuildFacts, None),
}
"""Each fact read from the project's files, its model, and what stands in for it when it breaks that model: a
condition that reads it is unknown, so the stand-in is never read for a result; None leaves the fact out."""


def _drop_invalid(activation: dict[str, Any], unknown: dict[str, str]) -> None:
    """Each fact of ``activation`` that breaks its model, such as a decision id or a save check's row a hand edit
    made, made unknown with why, in place: only the conditions that read it are unknown, and nothing else stops."""
    for name, (model, stand_in) in _FACTS.items():
        if name not in activation:
            continue
        try:
            model.model_validate(activation[name])
        except ValidationError:
            unknown.setdefault(name, _INVALID.format(name=name))
            if stand_in is None:
                del activation[name]
            else:
                activation[name] = stand_in


def project_flow(folder: Path) -> LoadedFlow | list[Finding]:
    """The flow of the project in ``folder``, as :func:`read_facts` loads it, or the loader's findings."""
    return _flow(folder)


def _flow(folder: Path) -> LoadedFlow | list[Finding]:
    """The project's flow, loaded: flow.toml, or the shipped flow when the project has none. The check lists are
    judged against the registry when a save runs (C-01), so here each entry the file names counts as known."""
    read = read_bytes(folder, FLOW_FILE)
    source = read if isinstance(read, bytes) else b""
    # Only a flow.toml that isn't there takes the shipped flow; one that is there and can't be read, a link to
    # nowhere included, is its finding.
    if not isinstance(read, bytes) and (
        read.finding.code != RECORD_MISSING or os.path.lexists(folder / FLOW_FILE)
    ):
        return [read.finding]
    load = load_flow(
        source,
        cel=_cel(),
        checks=_listed_checks(source),
        rule_exists=lambda path: (folder / path).is_file(),
    )
    return load.flow if load.flow is not None else load.findings()


def _listed_checks(source: bytes) -> set[str]:
    """Every check-list entry flow.toml names, or none when it doesn't parse (the loader reports that)."""
    try:
        data = tomllib.loads(source.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        return set()
    lists = (data.get(milestone) for milestone in ("save", "build", "release"))
    return {
        entry
        for each in lists
        if isinstance(each, dict) and isinstance(each.get("checks"), list)
        for entry in each["checks"]
        if isinstance(entry, str)
    }


def _unreadable(project: LoadedProject) -> dict[str, str]:
    """Each scope variable whose folder can't be listed, or whose file doesn't load, with the first such reason: a
    fact read from it would be a guess."""
    unknown: dict[str, str] = {}
    folders = {PARTS_DIR: "record", DECISIONS_DIR: "decisions"}
    for folder, error in project.unlisted.items():
        if folder in folders:
            unknown.setdefault(folders[folder], _UNLISTED.format(folder=folder, error=error))
    files = {
        "record": [project.requirements, project.interfaces, *project.parts.values()],
        "requirements": [project.requirements],
        "decisions": list(project.decisions),
    }
    for variable, loaded in files.items():
        broken = next((each for each in loaded if each.model is None or each.document is None), None)
        if broken is not None:
            unknown.setdefault(variable, _because(broken.path, broken.findings))
    return unknown


def _because(path: str, findings: Sequence[Finding]) -> str:
    code = findings[0].code if findings else "record.invalid"
    return f"{path} doesn't load ({code}), so what it holds isn't known"


def _record(project: LoadedProject) -> dict[str, list[str]]:
    requirements = project.requirements.model
    interfaces = project.interfaces.model
    return {
        "requirements": sorted(requirements.root) if requirements is not None else [],
        "interfaces": sorted(interfaces.root) if interfaces is not None else [],
        # A folder under parts/ is a part only with a part.toml that loads; one that doesn't makes record unknown.
        "parts": sorted(number for number, part in project.parts.items() if part.model is not None),
    }


def _requirements(project: LoadedProject) -> list[dict[str, str]]:
    """Each requirement with the outcome ``unknown``: no build result measures one yet (requirements_met)."""
    model = project.requirements.model
    if model is None:
        return []
    return [
        {"id": name, "priority": requirement.priority.value, "outcome": "unknown"}
        for name, requirement in sorted(model.root.items())
    ]


def _decisions(project: LoadedProject) -> list[dict[str, Any]]:
    """Each decision that loads, with the status it reads as (§5 Decisions) and its ``review`` when it is a
    reviewer's verdict; one that doesn't makes ``decisions`` unknown (:func:`_unreadable`)."""
    found = []
    for loaded in project.decisions:
        document = loaded.document
        if loaded.model is None or document is None or not isinstance(document.get("id"), str):
            continue
        status, _why = read_status(document, loaded.body or "")
        review = document.get("review")
        found.append(
            {"id": document["id"], "status": status} | ({} if review is None else {"review": review})
        )
    return found


def _version(
    folder: Path, project_id: str | None, project_path: str
) -> tuple[dict[str, Any], VersionTag] | str:
    """The newest mainline version and its save checks, with its tag; else why ``version`` is unknown: before the
    first one, when its checks can't be read, or when a newer tag of the project's holds no manifest benchhand reads,
    so the newest version isn't known and an older one's checks never stand in for it."""
    if project_id is None:
        return _VERSION_UNKNOWN
    store = find_store(folder)
    if not isinstance(store, Store):
        return _VERSION_UNKNOWN
    saved = saved_versions(store.repo, project_id, project_path)
    tags = [tag for tag in saved.tags if "-" not in tag.version]
    newest = max(tags, key=lambda tag: semver_core(tag.version) or (-1, -1, -1), default=None)
    if newest is None:
        return _VERSION_UNKNOWN
    unread = _newer_unread(saved, semver_core(newest.version) or (-1, -1, -1))
    if unread is not None:
        return _VERSION_UNREAD.format(tag=unread)
    checks = _save_checks(store.repo, newest)
    if checks is None:
        return _VERSION_UNKNOWN
    commit = {} if newest.commit is None else {"commit": str(newest.commit)}
    return {"name": newest.version, "save_checks": checks} | commit, newest


def _build(
    activation: dict[str, Any],
    unknown: dict[str, str],
    builds: BuildChecks | None,
    newest: tuple[Path, str, VersionTag],
) -> list[dict[str, Any]]:
    """``build`` in ``activation``, the checks ``builds`` reads for the newest version ``newest`` of the project in
    its folder, at its path in the repository, each without its message; else why it is unknown, in place. Returns
    the rows as read, with their messages, or none. An older version's build never
    stands in for the newest's, and a version saved where the project no longer is has no build here: its job
    directories and journal were made at the other place, so whatever stands there now is no build of it."""
    folder, project_path, tag = newest
    if builds is None or tag.commit is None:
        unknown["build"] = BUILD_UNKNOWN if builds is None else _BUILD_NO_VERSION
        return []
    if tag.folder != project_path:
        unknown["build"] = _BUILD_MOVED.format(version=tag.version, saved=tag.folder, now=project_path)
        return []
    found = builds(folder, tag.version, str(tag.commit))
    if isinstance(found, str):
        unknown["build"] = found
        return []
    activation["build"] = {"checks": [{key: row.get(key) for key in _FACT_FIELDS} for row in found]}
    return found


def _newer_unread(saved: SavedVersions, newest: tuple[int, int, int]) -> str | None:
    """The first tag whose message names the project and whose version holds no manifest benchhand reads, of a
    mainline version newer than ``newest``, or whose name holds no version to compare: the newest version can't be
    known past it. None when there is none."""
    prefixes = sorted(saved.prefixes, key=len, reverse=True)
    for tag in saved.elsewhere:
        version = _tag_version(tag.name, prefixes)
        if version is not None and "-" in version:
            continue  # a pre-release is no mainline version
        core = None if version is None else semver_core(version)
        if core is None or core > newest:
            return tag.name
    return None


def _tag_version(name: str, prefixes: Sequence[str]) -> str | None:
    """The version a tag's name ends in: after one of the project's own prefixes, else the longest semver it ends
    in; None when it ends in none."""
    own = next((name[len(prefix) :] for prefix in prefixes if name.startswith(prefix)), None)
    if own is not None and semver_core(own) is not None:
        return own
    return next((name[cut:] for cut in range(len(name)) if semver_core(name[cut:]) is not None), None)


def _save_checks(repo: pygit2.Repository, tag: VersionTag) -> list[dict[str, str]] | None:
    """The save checks of the version ``tag``, read from the ``checks.json`` in the folder its tag records, where
    its manifest was found, never the project's path now: after a rename another project may have saved there;
    None when it can't be read."""
    if tag.commit is None:
        return None
    try:
        entry = repo[tag.commit].peel(pygit2.Commit).tree[tree_prefix(tag.folder) + _CHECKS_FILE]
        _kind, size = repo.odb.read_header(entry.id)
        if size > _CHECKS_CAP:
            return None
        listed = json.loads(repo[entry.id].peel(pygit2.Blob).data)
    except (KeyError, ValueError):
        return None
    if not isinstance(listed, list) or not all(isinstance(check, dict) for check in listed):
        return None
    return [{key: check.get(key) for key in ("check", "subject", "status")} for check in listed]


# --- fidelity ---------------------------------------------------------------------------------------------------


@functools.cache
def _fidelity_list() -> tuple[CelHost, LoadedBundle] | None:
    """The shipped fidelity list, judged by its bundle once; None when it doesn't load."""
    kind = RuleListKind.fidelity
    host = CelHost({ScopeSlot(kind.value): f"rule_list.{kind.value}"})
    report = load_rule_lists(host, [RuleListSource(Origin.benchhand, kind, _FIDELITY_LIST, shipped_folder())])
    return (host, report.lists[0]) if report.lists and not report.findings else None


def _fidelity(stage: str, stages: Sequence[str]) -> str | None:
    """The fidelity the shipped list gives ``stage`` in the flow's order, or None when it gives none. The list's
    scope types each stage as a record stage, so a flow with a stage of its own, which the list can't be asked
    about, gets none."""
    loaded = _fidelity_list()
    if loaded is None or stage not in stages or not _RECORD_STAGES.issuperset(stages):
        return None
    host, bundle = loaded
    order = {"entries": {name: index for index, name in enumerate(stages)}}
    try:
        result = evaluate_rule_list(host, bundle, {"stage": stage, "stage_order": order})
    except EvalRefused:
        return None
    return result.value if isinstance(result.value, str) else None


# --- the conditions ---------------------------------------------------------------------------------------------


def conditions(facts: FlowFacts, to: str | None = None) -> list[Condition]:
    """Each condition of each transition out of the current stage, or only of the one to ``to``, evaluated on
    the facts' activation, in flow order."""
    flow = facts.flow.flow
    found: list[Condition] = []
    for index, edge in enumerate(flow.transitions or ()):
        if edge.from_ != facts.stage or (to is not None and edge.to != to):
            continue
        for position, when in enumerate(edge.when or ()):
            pointer = f"/transitions/{index}/when/{position}"
            result, reason = _evaluate(facts, facts.flow.program(f"{pointer}/cel"))
            found.append(
                Condition(
                    edge.from_,
                    edge.to,
                    pointer,
                    when.cel,
                    when.message,
                    when.next,
                    result,
                    reason,
                    own=not facts.flow.shipped,
                )
            )
    return found


def _evaluate(facts: FlowFacts, program: object) -> tuple[Result, str | None]:
    """A condition's result: unknown when it reads a fact that can't be read now, or gives no boolean."""
    cel = _cel()
    unread = sorted(name for name in cel.reads(program) if name in facts.unknown)
    if unread:
        return Result.unknown, facts.unknown[unread[0]]
    value = cel.eval(program, facts.activation)
    if not isinstance(value, bool):
        return Result.unknown, _NO_VALUE
    return (Result.pass_ if value else Result.fail), None
