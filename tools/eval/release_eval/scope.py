# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The release scope and the round's prerequisite check (spec 017, Release scope; FR-003, research R11).

The frozen scope is the backticked capability ids under ``## Scope`` of ``docs/phases/rcN-eval-fuzz.md`` (the
T013 ruling). The check judges each scope capability on the installed candidate and the catalogue of the tag's tree:

- every tool the catalogue names for it, except a dropped one, is in the candidate's tool registry;
- every evidence file the catalogue names for it exists: a file of a workspace package in the candidate's
  ``site-packages``, any other file in the tag's tree;
- a tool that carries a flag needs that flag defined and enabled in the candidate's ``flags.yaml``. A flag that is
  off by default is no failure: it is planned, for the round to turn on (R11), and the report counts it as on only
  once a target observed it on. A flag the file lacks or disables can't be turned on, so the capability ships
  disabled.

A capability that the catalogue names no tool and no evidence for can't be observed on the candidate, so it fails
the check as missing: the round never reads a capability as present that it didn't see (fail closed)."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from release_eval.install import Command, CommandFailedError

_BACKTICKED = re.compile(r"`([a-z][a-z0-9-]*)`")
_WORKSPACE_SOURCE = re.compile(r"^packages/[^/]+/src/(?P<module>.+)$")
PROBE = """
import importlib.resources as resources, json, sys, yaml
tools = json.loads(resources.files("benchhand_contracts").joinpath("tools/registry.json").read_text("utf-8"))
flags = yaml.safe_load(resources.files("benchhand").joinpath("flags.yaml").read_text("utf-8"))
print(json.dumps({
    "tools": {entry["descriptor"]["name"]: entry["descriptor"].get("flag") for entry in tools["tools"]},
    "flags": {key: {"state": value.get("state"), "on": value.get("defaultVariant") == "on"}
              for key, value in flags.get("flags", {}).items()},
    "site": str(resources.files("benchhand_contracts").parent),
}))
"""
"""Run by the candidate's interpreter: its tools with their flags, its flags with their state, and its
``site-packages``."""


class ScopeError(ValueError):
    """The round document has no usable ``## Scope`` section."""


class ProbeError(RuntimeError):
    """The candidate's interpreter couldn't say what it registers, so the check can't run (fail closed)."""


class CapabilityState(StrEnum):
    ok = "ok"
    missing = "missing"
    disabled = "disabled"


@dataclass(frozen=True)
class CapabilityFacts:
    """What the catalogue of the tag's tree says a capability is made of."""

    tools: tuple[str, ...] = ()
    evidence: tuple[str, ...] = ()


@dataclass(frozen=True)
class FlagFact:
    enabled: bool
    """The candidate's ``flags.yaml`` defines the flag and doesn't disable it, so the round can turn it on."""
    on: bool
    """The flag is on as shipped."""


@dataclass(frozen=True)
class Installed:
    """The candidate as the round found it."""

    tools: Mapping[str, str | None]
    """Each registered tool with the flag its descriptor carries."""
    flags: Mapping[str, FlagFact]
    has_file: Callable[[str], bool]
    """Whether an evidence path, as the catalogue writes it, exists on the candidate or in the tag's tree."""


@dataclass
class Prerequisites:
    """The check's answer: each scope capability's state and why, and each flag the round plans to turn on."""

    capabilities: dict[str, dict[str, str]] = field(default_factory=dict)
    flags_planned: list[str] = field(default_factory=list)

    def document(self, scope: Sequence[str], digest: str) -> dict[str, Any]:
        """``prerequisites.json``: the frozen scope, a row per capability, the planned flags and the manifest's
        digest, which the report checks."""
        return {
            "scope": list(scope),
            "capabilities": self.capabilities,
            "flags_planned": sorted(self.flags_planned),
            "manifest": digest,
        }


def release_scope(document: Path) -> tuple[str, ...]:
    """The capability ids under ``## Scope`` of the round document, in order, each once. A missing section or one
    without an id raises, so a round never runs on an empty scope."""
    return scope_of(document.read_text(encoding="utf-8"), str(document))


def scope_of(text: str, name: str) -> tuple[str, ...]:
    """``release_scope`` of the round document ``text``, which ``name`` names in an error."""
    document = name
    lines = text.splitlines()
    try:
        start = lines.index("## Scope") + 1
    except ValueError:
        raise ScopeError(f"{document} has no `## Scope` section") from None
    end = next((index for index in range(start, len(lines)) if lines[index].startswith("## ")), len(lines))
    ids = tuple(dict.fromkeys(_BACKTICKED.findall("\n".join(lines[start:end]))))
    if not ids:
        raise ScopeError(f"the `## Scope` section of {document} names no capability")
    return ids


def _state(
    capability: str, facts: CapabilityFacts | None, installed: Installed
) -> tuple[CapabilityState, str, list[str]]:
    if facts is None:
        return CapabilityState.missing, "the catalogue of the tag has no such capability", []
    if not facts.tools and not facts.evidence:
        return CapabilityState.missing, "the catalogue names no tool or evidence file that shows it", []
    absent = [tool for tool in facts.tools if tool not in installed.tools]
    if absent:
        return CapabilityState.missing, f"the candidate registers no tool {', '.join(absent)}", []
    gone = [path for path in facts.evidence if not installed.has_file(path)]
    if gone:
        return CapabilityState.missing, f"the candidate lacks {', '.join(gone)}", []
    flags = sorted({flag for tool in facts.tools if (flag := installed.tools[tool]) is not None})
    stuck = [flag for flag in flags if not (fact := installed.flags.get(flag)) or not fact.enabled]
    if stuck:
        return CapabilityState.disabled, f"the flag {', '.join(stuck)} is not defined or is disabled", []
    return CapabilityState.ok, "", [flag for flag in flags if not installed.flags[flag].on]


def check_prerequisites(
    scope: Sequence[str], catalogue: Mapping[str, CapabilityFacts], installed: Installed
) -> Prerequisites:
    """Judge each capability of ``scope`` (FR-003). A capability that is missing or ships disabled fails; a flag
    that is off as shipped but can be turned on is planned."""
    result = Prerequisites()
    for capability in scope:
        state, reason, flags = _state(capability, catalogue.get(capability), installed)
        result.capabilities[capability] = {"state": state.value, "reason": reason}
        result.flags_planned.extend(flag for flag in flags if flag not in result.flags_planned)
    return result


def catalogue_facts(folder: Path) -> dict[str, CapabilityFacts]:
    """Each capability of the catalogue at ``folder`` with its tools (a dropped one left out) and evidence."""
    from capability_catalogue.catalogue import load_catalogue

    catalogue = load_catalogue(folder)
    return {
        item["id"]: CapabilityFacts(
            tuple(tool["name"] for tool in catalogue.tools_of(item["id"]) if tool["status"] != "dropped"),
            tuple(pointer.partition("#")[0] for pointer in item.get("evidence", [])),
        )
        for item in catalogue.capabilities
    }


def tree_files(commit: str, checkout: Path, command: Command) -> frozenset[str]:
    """Every file of the tree of ``commit``, read from git, never from a worktree a round may have pointed at a
    later revision."""
    listing = command(["git", "ls-tree", "-r", "-z", "--name-only", commit], checkout)
    return frozenset(path for path in listing.split("\0") if path)


def materialise_folder(commit: str, folder: str, into: Path, checkout: Path, command: Command) -> Path:
    """The files of ``folder`` as ``commit`` holds them, written under ``into``, which it gives. A folder the
    commit lacks stops the round (``CommandFailedError``) rather than leaving an empty catalogue."""
    listing = command(["git", "ls-tree", "-r", "-z", "--name-only", commit, "--", folder], checkout)
    names = [name for name in listing.split("\0") if name]
    if not names:
        raise CommandFailedError(f"{commit} holds no file under {folder}")
    for name in names:
        target = into / Path(name).relative_to(folder)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(command(["git", "show", f"{commit}:{name}"], checkout), encoding="utf-8")
    return into


def probe_installed(python: Path, cwd: Path, in_tree: Callable[[str], bool], command: Command) -> Installed:
    """Ask the candidate's interpreter, run in ``cwd``, for its tools, flags and ``site-packages``; evidence of a
    workspace package is looked up there and any other evidence with ``in_tree``, the tag's tree."""
    try:
        found = json.loads(command([python, "-c", PROBE], cwd))
        site = Path(found["site"])
        flags = {
            key: FlagFact(value["state"] == "ENABLED", bool(value["on"]))
            for key, value in found["flags"].items()
        }
        tools = dict(found["tools"])
    except (CommandFailedError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise ProbeError(f"the candidate's tools and flags can't be read: {error}") from error

    def has_file(path: str) -> bool:
        source = _WORKSPACE_SOURCE.match(path)
        return (site / source["module"]).is_file() if source else in_tree(path)

    return Installed(tools, flags, has_file)
