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
}
"""The F6 matrix cells a kept tool reaches on the v8 seed, each with the tools it runs: the content damages go to a
part file, which ``record.edit`` and ``record.read`` take by path and ``version.save`` reads with the whole project.
``record.read`` is left out of a damage it reads back byte for byte (truncate, empty): it returns the file, checks
nothing, and so has no non-pass to give. Each cell's result differs from the one its tools give on an undamaged copy
(``tests/fuzz/test_coverage_guard.py``)."""
F6_RANDOM = "F6/random"
F6_RANDOM_TOOLS = ("version.save",)
"""The random combinations run ``version.save``, the one kept tool that reads every part file at once. Each draws
one damage that leaves a part file with nothing whole to read, so the save must name a damaged file
(``tree_states.NamedNonPass``)."""
F7_REACHING: Mapping[str, tuple[str, ...]] = {
    "F7/stale_index_lock/version": ("version.save",),
    "F7/no_repository/version": ("version.list", "version.save", "version.verify"),
}
"""The F7 cells whose git state a kept tool's result names, with those tools: ``version.save`` stops at the stale
index lock (``save.git_busy``), and with no repository each says the project isn't opened there
(``project.not_opened``, ``verify.no_project``). The readers give their clean result over an index lock, so that cell
runs the save alone."""
F8_REACHING: Mapping[str, tuple[str, ...]] = {
    "interleaving": ("record.edit",),
    "two_session": (),
}
"""The F8 cells whose write a competing save reaches: ``record.edit``'s one-path write on the v8 seed, which re-checks
the file it read at its write boundary. No two-session cell is credited (``_F8_REASON``)."""

_F6_FAMILY_REASON = (
    "no kept tool of the {family} family is run here on a damaged part file or store lock of the v8 seed, and the "
    "prototype's seed it ran on reaches none, so the cell is retired until a tool of the family is ported to it"
)
_F6_KIND_REASON = {
    "half_written_temporary": (
        "no kept v8 tool is known to read a stray temporary file beside a part file, and the one-path write stages its "
        "goal in its own plan folder (project/onepath.py), so no result shows the damage reached a tool"
    ),
    "stale_lock": (
        "a store lock whose holder was killed is free to take, so each write takes it and gives the pass it gives on "
        "an undamaged copy: no result shows the tool took the planted lock"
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
_F7_VERSION_REASON = {
    "mid_merge": (
        "version.save stops at the conflict markers in the part file (save.invalid) before it reads the merge, so the "
        "same bytes with no merge in progress give the same result, and the readers give their clean one"
    ),
    "mid_rebase": (
        "version.save stops at the conflict markers in the part file (save.invalid) before it reads the rebase, so "
        "the same bytes with no rebase in progress give the same result, and the readers give their clean one"
    ),
    "detached_head": (
        "version.save gives the tag-only save of an attached head, the same status and findings, and the readers "
        "their clean result, so no result names the detached head"
    ),
    "shallow_clone": (
        "the depth-1 clone leaves the project's refs behind, so each tool says the project isn't opened, as it would "
        "in any clone without them, shallow or not"
    ),
    "untracked_design": (
        "the new repository holds none of the project's refs, so each tool says the project isn't opened, as it would "
        "with the parts tracked"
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
    ("project.open", "two_session"): (
        "two inits that run one after the other give the same results, one id in benchhand.toml and the editor's "
        "save kept, as two that overlap, so no example shows the sessions raced; the overlapping init is tested "
        "in packages/benchhand-core/tests/project/test_open.py"
    ),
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
    retired = {}
    for state in GIT_STATES:
        for family in GIT_FAMILIES:
            cell = f"F7/{state}/{family}"
            if cell not in F7_REACHING:
                retired[cell] = _F7_VERSION_REASON[state] if family == "version" else _F7_REASON[family]
    return retired


def _f8() -> dict[str, str]:
    return {
        f"F8/{tool}/{kind}": _F8_REASON.get((tool, kind), _F8_UNSEEDED)
        for tool in write_tools()
        for kind in F8_KINDS
        if tool not in F8_REACHING[kind]
    }


RETIRED_TARGETS: Mapping[str, str] = {
    "F2": (
        "the old layout's record file kinds went with record.validate in M5.7 slice (f2) (design-v8.7 §1, D15); "
        "tests/fuzz/test_f02_project_files.py fuzzes the v8 project file kinds, with no round budget yet"
    ),
    "F3": (
        "the old layout's decision records and design/policy.yaml went with record.validate in M5.7 slice (f2) "
        "(design-v8.7 §1, D15); tests/fuzz/test_f02_project_files.py fuzzes the v8 decision front matter and "
        "flow.toml, with no round budget yet"
    ),
}
"""The targets retired whole, with why: every cell of theirs is named not covered, never run and never credited
(``not_covered``), and the round's report lists them as retired (``report.py``)."""


def not_covered(name: str) -> str | None:
    """Why the cell ``name`` is never run or credited: a cell ``uncovered`` retires, or any cell of a target
    ``RETIRED_TARGETS`` retires; None for a cell that may run."""
    target = name.split("/", 1)[0]
    if target in RETIRED_TARGETS:
        return f"the target {target} is retired: {RETIRED_TARGETS[target]}"
    return uncovered().get(name)


@cache
def uncovered() -> Mapping[str, str]:
    """Every retired F6, F7 and F8 cell, with why no kept tool is reached through it."""
    return {**_f6(), **_f7(), **_f8()}


F8_CASES = {
    "test_f08_interleaving_cell": "interleaving",
    "test_f08_two_sessions_on_one_project": "two_session",
}
"""The F8 suite's tests that stand for one cell of a write tool, each with the cell's kind; the test's parameter
names the tool."""
F8_FILE = "test_f08_concurrent_edits.py"


def retired_cell(suite: object, case: object) -> str | None:
    """The retired cell the pytest case ``case`` of ``suite`` stands for, or None. Only an F8 case of the fuzz suite
    stands for a cell, ``F8/<tool>/<kind>`` from its test and parameter, and only when ``uncovered`` retires that
    cell: a skip of any other case is never a retired one, whatever its reason says."""
    if suite != "fuzz" or not isinstance(case, str) or not case.endswith("]"):
        return None
    path, _, rest = case.partition("::")
    name, _, parameter = rest[:-1].partition("[")
    kind = F8_CASES.get(name)
    if kind is None or path.rsplit("/", 1)[-1] != F8_FILE or not parameter:
        return None
    cell = f"F8/{parameter}/{kind}"
    return cell if cell in uncovered() else None
