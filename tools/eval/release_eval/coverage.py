# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Which F6, F7 and F8 cells reach a kept tool, and which are retired, not covered (spec 017 FR-028, FR-029,
FR-032, FR-034; review of #1558).

A cell earns budget only when its examples reach the path it names: the damage, the git state or the competing save
must reach a kept v8 tool on a seed in the state the tool needs, and change what it answers. The recheck tools and
the prototype's layout went (design-v8.7 §14, M5.7b and M5.7c), and with them every tool that read the old seed's
damage, git or writes. The cells that a kept tool reaches again run on a v8 seed (``REACHING``); every other cell of
each target's matrix is retired here with why, and is never run, never spends budget
(``budget.BudgetCounter.cell`` refuses it) and is named not covered in the round's report (``report.py``), never a
pass.

The matrices are the spec's: F6 crosses every damage kind with every tool family of the registry, F7 every git state
with the families that read or write git, and F8 every write tool with its interleaving and two-session cells."""

from __future__ import annotations

import json
from collections.abc import Mapping
from functools import cache
from importlib.resources import files

DAMAGE_KINDS = ("truncate", "unreadable", "empty", "directory", "stale_lock", "half_written_temporary")
"""F6's damage kinds, as ``tree_states.DamageKind`` names them."""
GIT_STATES = (
    "mid_merge",
    "mid_rebase",
    "detached_head",
    "stale_index_lock",
    "shallow_clone",
    "untracked_design",
    "no_repository",
)
"""F7's git states, as ``tree_states.GitState`` names them."""
GIT_FAMILIES = ("env", "flow", "project", "serve", "version")
"""The families whose tools read or write git, by their specs."""
F8_KINDS = ("interleaving", "two_session")

F6_REACHING: Mapping[str, tuple[str, ...]] = {
    "F6/truncate/record": ("record.edit",),
    "F6/truncate/version": ("version.save",),
    "F6/unreadable/record": ("record.edit", "record.read"),
    "F6/unreadable/version": ("version.save",),
    "F6/empty/record": ("record.edit",),
    "F6/empty/version": ("version.save",),
    "F6/directory/record": ("record.edit", "record.read"),
    "F6/directory/version": ("version.save",),
    "F6/stale_lock/record": ("record.edit",),
    "F6/stale_lock/version": ("version.save",),
}
"""The F6 matrix cells a kept tool reaches on the v8 seed, each with the tools it runs: the content damages go to a
part file, which ``record.edit`` and ``record.read`` take by path and ``version.save`` reads with the whole project,
and the stale lock to the store lock, which both writes take. ``record.read`` is left out of a damage it reads back
byte for byte (truncate, empty): it returns the file, checks nothing, and so has no non-pass to give."""
F6_RANDOM = "F6/random"
F6_RANDOM_TOOLS = ("version.save",)
"""The random combinations run ``version.save``, the one kept tool that reads every part file at once."""
F7_REACHING: Mapping[str, tuple[str, ...]] = {"version": ("version.list", "version.save", "version.verify")}
"""The F7 families a kept tool of reaches on the v8 seed, with those tools: each gives a result of its own in the
states whose repository it can't use (``project.not_opened``, ``save.git_busy``, ``verify.no_project``)."""
F8_REACHING: Mapping[str, tuple[str, ...]] = {
    "interleaving": ("record.edit",),
    "two_session": ("project.open",),
}
"""The F8 cells whose write a competing save or session reaches: ``record.edit``'s one-path write on the v8 seed,
which re-checks the file it read at its write boundary, and two sessions initialising the v8 project at once."""

_F6_FAMILY_REASON = (
    "no kept tool of the {family} family is run here on a damaged part file or store lock of the v8 seed, and the "
    "prototype's seed it ran on reaches none, so the cell is retired until a tool of the family is ported to it"
)
_F6_KIND_REASON = {
    "half_written_temporary": (
        "no kept v8 tool is known to read a stray temporary file beside a part file, and the one-path write stages its "
        "goal in its own plan folder (project/onepath.py), so no result shows the damage reached a tool"
    ),
}
_F7_REASON = {
    "env": "env.doctor reads no git, so no git state reaches it",
    "flow": "flow.guide gives the same ok on the v8 seed in every git state, so no state is observed through it",
    "project": (
        "project.open without init gives the same ok on the v8 seed in every git state, a valid repository's result, "
        "so no state is observed through it"
    ),
    "serve": (
        "serve.start starts a serve inside the debug worker that outlives the call, so a cell's next fresh copy would "
        "be judged against the earlier serve; it isn't run until the cell can stop it"
    ),
}
_F8_REASON = {
    ("project.open", "interleaving"): (
        "the debug entry refuses the prototype's layout before any write, and on the v8 seed the init writes "
        "benchhand.toml, which no editor save competes with; its race is the two-session cell"
    ),
    ("release.approve", "interleaving"): (
        "the v8 seed holds no saved version, so it refuses with release.version_unknown before any write"
    ),
    ("release.compose", "interleaving"): (
        "the v8 seed holds no saved version, so it refuses with release.version_unknown before any write"
    ),
    ("release.approve", "two_session"): (
        "the v8 seed holds no saved version, so both sessions refuse before any write and the cell observes none"
    ),
    ("release.compose", "two_session"): (
        "the v8 seed holds no saved version, so both sessions refuse before any write and the cell observes none"
    ),
    ("record.edit", "two_session"): "two sessions racing one edit aren't ported to a seed of their own yet",
}
_F8_UNSEEDED = (
    "no F8 seed reaches its write yet: tests/fuzz/test_f08_concurrent_edits.py UNSEEDED says why, or it is a stub "
    "or behind a release flag off by default"
)


@cache
def _registry() -> dict[str, dict]:
    path = files("benchhand_contracts") / "tools" / "registry.json"
    entries = json.loads(path.read_text(encoding="utf-8"))["tools"]
    return {entry["descriptor"]["name"]: entry["descriptor"] for entry in entries}


def tool_families() -> list[str]:
    """Every tool family of the registry, a family being the part of a tool's name before its first dot."""
    return sorted({name.split(".")[0] for name in _registry()})


def write_tools() -> list[str]:
    """The tools the registry gives ``write`` access."""
    return sorted(name for name, descriptor in _registry().items() if descriptor["access"] == "write")


def _f6() -> dict[str, str]:
    retired = {}
    for kind in DAMAGE_KINDS:
        for family in tool_families():
            cell = f"F6/{kind}/{family}"
            if cell not in F6_REACHING:
                retired[cell] = _F6_KIND_REASON.get(kind) or _F6_FAMILY_REASON.format(family=family)
    return retired


def _f7() -> dict[str, str]:
    return {
        f"F7/{state}/{family}": _F7_REASON[family]
        for state in GIT_STATES
        for family in GIT_FAMILIES
        if family not in F7_REACHING
    }


def _f8() -> dict[str, str]:
    return {
        f"F8/{tool}/{kind}": _F8_REASON.get((tool, kind), _F8_UNSEEDED)
        for tool in write_tools()
        for kind in F8_KINDS
        if tool not in F8_REACHING[kind]
    }


@cache
def uncovered() -> Mapping[str, str]:
    """Every retired F6, F7 and F8 cell, with why no kept tool is reached through it."""
    return {**_f6(), **_f7(), **_f8()}
