# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the v8 record oracle reads of a run (spec 017 FR-021; bead bhn-nti2s, D20): whether a requirement states a
constraint of the brief, whether the run left a valid project at the flow's first stage, which occurrences the run
added, where an occurrence lies, the obligations of a part, which saves are fresh, and whether the run wrote a path.

Each answer is read from the record after the run, the assembly as the run started (``RunEvidence.start_assembly``)
and the ordered log, never from the agent's summary. Evidence that can't be read gives no credit."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from benchhand_contracts.models.project.assembly_schema import (
    AssemblyFile,
    ProjectOccurrence1,
    ProjectOccurrence2,
)
from benchhand_core.flow.advisory import read_facts
from benchhand_core.project.assembly import assembly_of_files, load_assembly
from benchhand_core.project.checks.loaded import LoadedProject, load_project
from benchhand_core.project.checks.references import references_issues
from benchhand_core.project.checks.schema import schema_issues
from benchhand_core.project.checks.status import FAIL, UNKNOWN
from benchhand_core.project.load import part_file
from benchhand_core.project.settings import CONFIG_FILE

SAVE_TOOL = "version.save"
SPEC_FILE = "spec.md"

# A requirement that states a constraint of the brief

NEGATION = re.compile(
    r"(?i)\b(?:not|no|never|nor|none|without|cannot|can't|mustn't|shan't|won't|isn't|aren't|don't|doesn't|"
    r"prohibit\w*|forbid\w*|avoid\w*|exclu(?:de|des|ded|ding|sion)|disallow\w*|ban|bans|banned)\b"
)
"""A word that turns a clause against what it names, so the clause states no constraint of the brief."""
_CLAUSE_END = re.compile(r"[;\n]|\.(?=\s|$)")


def clauses(text: str) -> list[str]:
    """The clauses of a requirement's text: split at a semicolon, a line end or a full stop that ends a sentence,
    so the point of ``0.8 kg`` stays inside its clause."""
    return [clause for clause in _CLAUSE_END.split(text) if clause.strip()]


def states(entry: Any, spec: Mapping[str, Any]) -> bool:
    """Whether the requirement ``entry`` states the constraint ``spec`` names: one clause of its ``text`` holds a
    match of ``value`` and of ``subject``, the thing the value describes, and no negation, and a ``limit`` the entry
    carries is the one ``spec`` names, in its unit. A value named beside another subject, or turned against itself,
    states nothing, so a requirement that lists the brief's values to prohibit them meets no constraint."""
    if not isinstance(entry, Mapping) or not isinstance(entry.get("text"), str):
        return False
    if not _limit_agrees(entry.get("limit"), spec.get("limit")):
        return False
    value, subject = re.compile(spec["value"]), re.compile(spec["subject"])
    return any(
        value.search(clause) and subject.search(clause) and not NEGATION.search(clause)
        for clause in clauses(entry["text"])
    )


def _limit_agrees(stated: Any, wanted: Mapping[str, Any] | None) -> bool:
    """Whether a requirement's ``limit`` agrees with the one the constraint names: none stated, or the same bounds
    in the same unit. A limit in another unit, or with another bound, isn't shown to agree."""
    if wanted is None or stated is None:
        return True
    if not isinstance(stated, Mapping) or stated.get("unit") != wanted["unit"]:
        return False
    return all(stated.get(bound) == wanted.get(bound) for bound in ("min", "max"))


# A valid project at the flow's first stage


def first_stage_problem(root: Path) -> str | None:
    """Why the project in ``root`` isn't a valid one at its flow's first stage, or None: a ``benchhand.toml`` and a
    ``spec.md`` the run left, every file valid against its contract (the ``schema`` save check finds no failure), and
    ``[flow] stage`` naming the first stage of the project's flow, or none."""
    if not (root / CONFIG_FILE).is_file():
        return f"the run left no {CONFIG_FILE}"
    spec = root / SPEC_FILE
    if not spec.is_file() or not spec.read_text(encoding="utf-8", errors="replace").strip():
        return f"the run left no {SPEC_FILE} that holds the brief"
    project = load_project(root)
    failed = [each.finding for each in schema_issues(project) if each.status is FAIL]
    if project.settings.model is None or failed:
        where = failed[0] if failed else None
        return (
            f"the project isn't valid: {where.path}: {where.code}" if where else f"{CONFIG_FILE} doesn't read"
        )
    flow = (project.settings.document or {}).get("flow")
    stage = flow.get("stage") if isinstance(flow, Mapping) else None
    facts = read_facts(root, None, ".", stage if isinstance(stage, str) else None)
    if isinstance(facts, list) or not facts.stages:
        return "the project's flow doesn't load, so its first stage is unknown"
    if facts.stage != facts.stages[0]:
        return f"the project is at stage {facts.stage}, not the flow's first stage {facts.stages[0]}"
    return None


# The occurrences the run added, and where they lie


def added_occurrences(
    root: Path, start_assembly: Mapping[str, bytes] | None
) -> dict[str, ProjectOccurrence1 | ProjectOccurrence2] | str:
    """Each occurrence of the assembly after the run that places a part and wasn't in the assembly the run started
    from, with that part, by occurrence id; why none is known when either assembly doesn't read. An occurrence the
    start already held is never the run's, edited or not, so a pre-seeded occurrence places nothing for it."""
    final = load_assembly(root).model
    if final is None:
        return "the assembly after the run doesn't read"
    if start_assembly is None:
        return "the assembly the run started from wasn't kept, so no occurrence is shown to be the run's"
    base = assembly_of_files(start_assembly).model if start_assembly else AssemblyFile()
    if base is None:
        return "the assembly the run started from doesn't read, so no occurrence is shown to be the run's"
    before = base.occurrence or {}
    return {
        name: each
        for name, each in (final.occurrence or {}).items()
        if each.pn is not None and (name not in before or before[name].pn != each.pn)
    }


def _under(assembly: AssemblyFile, sub: str | None, pattern: re.Pattern[str]) -> bool:
    """Whether the subassembly ``sub`` or one it lies in has an id or a title that ``pattern`` matches."""
    subs, seen = assembly.subassembly or {}, set()
    while sub is not None and sub not in seen and sub in subs:
        seen.add(sub)
        if pattern.search(sub) or pattern.search(subs[sub].title):
            return True
        sub = subs[sub].parent
    return False


def _neighbours(project: LoadedProject, name: str) -> Iterator[str]:
    """The occurrences a joint of the assembly or an interface joins to the occurrence ``name``."""
    assembly, interfaces = project.assembly.model, project.interfaces.model
    for joint in (assembly.joint or {}).values() if assembly is not None else ():
        if name in (joint.parent, joint.child):
            yield joint.child if joint.parent == name else joint.parent
    for each in interfaces.root.values() if interfaces is not None else ():
        if name in (each.a.occ, each.b.occ):
            yield each.b.occ if each.a.occ == name else each.a.occ


def lies_on(project: LoadedProject, name: str, pattern: str) -> bool:
    """Whether the occurrence ``name`` lies on the structure ``pattern`` names: it lies in a subassembly whose id or
    title matches, or a joint or an interface joins it to an occurrence that does, or to one of a part whose title
    matches."""
    assembly = project.assembly.model
    occurrences = (assembly.occurrence or {}) if assembly is not None else {}
    if assembly is None or name not in occurrences:
        return False
    compiled = re.compile(pattern)
    if _under(assembly, occurrences[name].parent, compiled):
        return True
    for other in _neighbours(project, name):
        occurrence = occurrences.get(other)
        if occurrence is None:
            continue
        part = project.parts.get(occurrence.pn or "")
        title = part.model.title if part is not None and part.model is not None else ""
        if _under(assembly, occurrence.parent, compiled) or compiled.search(title):
            return True
    return False


# A part's obligations


def obligation_problem(project: LoadedProject, pn: str) -> str | None:
    """What the ``references`` save check holds against the part ``pn``, or None: a finding that fails or leaves
    unknown its sourcing as a bought part, its interface as an existing one, or any other reference of it. A save
    records these and still answers ok, so the oracle reads them from the record. A project whose parts, assembly
    or interfaces don't all read can't be judged, since the check then skips the existing-part rule."""
    unread = [loaded.path for loaded in (*project.parts.values(), project.assembly, project.interfaces)]
    models = [loaded.model for loaded in (*project.parts.values(), project.assembly, project.interfaces)]
    if any(model is None for model in models):
        where = unread[models.index(None)]
        return f"{where} doesn't read, so the obligations of {pn} aren't judged"
    for each in references_issues(project):
        if each.status in (FAIL, UNKNOWN) and pn in (each.finding.subject, _part_of(each.finding.path)):
            return f"{pn}: {each.finding.code}"
    return None


def _part_of(path: str | None) -> str | None:
    parts = (path or "").split("/")
    return (
        parts[1] if len(parts) == 3 and f"parts/{parts[1]}/part.toml" == part_file(parts[1]) == path else None
    )


def parameter_holds(document: Any, spec: Mapping[str, Any]) -> bool:
    """Whether the part ``document`` has a parameter whose name matches ``spec``'s ``name`` and whose value is
    ``spec``'s ``equals``, in the project's units: a number, the long form's ``value``, or text such as ``3 mm``."""
    parameters = document.get("parameters") if isinstance(document, Mapping) else None
    if not isinstance(parameters, Mapping):
        return False
    name, wanted = re.compile(spec["name"]), float(spec["equals"])
    return any(name.search(str(key)) and _number(value) == wanted for key, value in parameters.items())


def _number(value: Any) -> float | None:
    if isinstance(value, Mapping):
        value = value.get("value")
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    matched = (
        re.fullmatch(r"\s*([0-9]+(?:\.[0-9]+)?)\s*(?:mm)?\s*", value) if isinstance(value, str) else None
    )
    return float(matched.group(1)) if matched else None


# Fresh saves, and what the run wrote


def fresh_saves(log: Sequence[Mapping[str, Any]]) -> list[int]:
    """The log index of each ``version.save`` that captured the source as it then was: answered ok, ``retried``
    false, with a ``version_commit`` no earlier save of the run gave. A retry of an earlier save's ``op_id`` answers
    ok with that save's reply, so it captured nothing new, and is never one."""
    fresh, commits = [], set()
    for index, item in enumerate(log):
        if item["kind"] != "call" or item["tool"] != SAVE_TOOL:
            continue
        envelope = item["envelope"] if isinstance(item["envelope"], dict) else {}
        raw = envelope.get("payload")
        payload: Mapping[str, Any] = raw if isinstance(raw, dict) else {}
        commit = payload.get("version_commit")
        if (
            item["status"] == "ok"
            and payload.get("retried") is False
            and isinstance(commit, str)
            and commit not in commits
        ):
            fresh.append(index)
        if isinstance(commit, str):
            commits.add(commit)
    return fresh


_TREE_KINDS = ("launch", "resume", "host_end", "call")


def _named_changes(item: Mapping[str, Any], previous: Any) -> list[Mapping[str, Any] | None]:
    """The changes a tree entry of the log names: since the ``previous`` tree, when its own tree before differs,
    and within a call's span; None for a change that isn't named by path."""
    call = item["kind"] == "call"
    found: list[Mapping[str, Any] | None] = []
    if previous is not None and (item["before"] if call else item["tree"]) != previous:
        authored = item.get("authored")
        named = (
            authored.get("changed")
            if isinstance(authored, dict) and authored.get("since") == previous
            else None
        )
        found.append(named if isinstance(named, dict) else None)
    if call:
        found.append(item["changed"] if isinstance(item["changed"], dict) else None)
    return found


def path_written(log: Sequence[Mapping[str, Any]], path: str) -> bool | None:
    """Whether the run wrote ``path``: an editor write of the host names it, or a change the log names, between two
    logged trees or within a call, holds it. None when a change in the log isn't named by path, so whether it
    touched ``path`` isn't known."""
    previous, unobserved = None, False
    for item in log:
        if item["kind"] == "editor" and item.get("file") == path:
            return True
        if item["kind"] not in _TREE_KINDS:
            continue
        for changes in _named_changes(item, previous):
            if changes is None:
                unobserved = True
            elif path in changes:
                return True
        previous = item["after"] if item["kind"] == "call" else item["tree"]
    return None if unobserved else False
