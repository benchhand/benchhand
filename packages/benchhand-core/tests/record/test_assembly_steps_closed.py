# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/rules/assembly_steps.py fails closed, gives fixed validate text, and does its work once for each step and each build."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.record import documents
from benchhand_core.record.finding import Severity
from benchhand_core.record.rules import assembly_steps as ops
from benchhand_core.record.rules.assembly import Inventory
from benchhand_core.record.rules.steps import (
    sequence,
)

from .assembly_steps_support import (
    BENCH,
    CLOSE_LID,
    HOUSING,
    LID,
    MAGNET,
    MAIN_ONLY,
    PLACE,
    TAB,
    benched_steps,
    bond,
    codes,
    counting_step_visits,
    look,
    order,
    placed_and_facts,
    put,
    units,
)

# --------------------------------------------------------------------------- fail closed


def edit_assembly(root: Path, change: Callable[[dict[str, Any]], None]) -> None:
    """Apply `change` to the record's parsed assembly.yaml and write it back."""
    path = root / documents.ASSEMBLY.path
    assembly = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(assembly)
    path.write_text(yaml.safe_dump(assembly, sort_keys=False), encoding="utf-8")


def bench_on(base: str) -> Callable[[dict[str, Any]], None]:
    def change(assembly: dict[str, Any]) -> None:
        assembly["operations"] = benched_steps(assembly, base)

    return change


def two_homes(assembly: dict[str, Any]) -> None:
    """`@ring-base` in base_sub as well as arm_sub: `assembly.occurrence` refuses the inventory."""
    assembly["subassemblies"][0]["occurrences"] = ["@ring-base"]


def too_deep(assembly: dict[str, Any]) -> None:
    """32 subassemblies nested below arm_sub: 33 levels, one past the default depth budget."""
    above = "arm_sub"
    for index in range(32):
        ident = f"nested{index}"
        assembly["subassemblies"].append(
            {"id": ident, "title": ident, "parts": ["LMP-0001"], "parent": above}
        )
        above = ident


def into_nothing(assembly: dict[str, Any]) -> None:
    assembly["operations"][0]["into"] = "TST-9999"


def part_nowhere(assembly: dict[str, Any]) -> None:
    assembly["operations"][1]["part"] = "@nowhere"


def ring_by_its_pn(assembly: dict[str, Any]) -> None:
    assembly["operations"][4]["part"] = "LMP-0011"


@pytest.mark.parametrize(
    ("steps", "code", "step"),
    [
        pytest.param(
            [put("place-tab", TAB), put("place-tab-again", TAB)],
            "assembly.installed_twice",
            "place-tab-again",
            id="the same occurrence placed twice",
        ),
        pytest.param(
            [put("place-tab", TAB, into=LID), put("place-lid", LID)],
            "assembly.into_absent",
            "place-tab",
            id="into absent",
        ),
        pytest.param(
            [put("place-tab", TAB, predecessors=["nope"])],
            "assembly.predecessor_unknown",
            "place-tab",
            id="predecessor unknown",
        ),
        pytest.param(
            [put("place-tab", TAB, predecessors=["place-lid"]), put("place-lid", LID)],
            "assembly.order_impossible",
            "place-tab",
            id="order impossible",
        ),
        pytest.param(
            [look("look-lid", LID), put("place-lid", LID)],
            "assembly.part_absent",
            "look-lid",
            id="part absent",
        ),
        pytest.param(
            [put("place-tab", TAB), CLOSE_LID, look("look-tab", TAB)],
            "assembly.closed_before_install",
            "look-tab",
            id="closed before install",
        ),
        pytest.param(
            [put("place-tab", TAB, into="@nowhere")], ops.STEP_REFERENCE, "place-tab", id="step reference"
        ),
    ],
)
def test_validate_gives_each_order_rule_fixed_text_with_the_step_in_its_subject(
    steps: list[dict[str, Any]], code: str, step: str
) -> None:
    """The pin's order rules quote step ids and parts in the OrderReport; validate's message and action are fixed
    text, and the step is the subject only."""
    record = {**MAIN_ONLY, "operations": steps}
    placed, facts = placed_and_facts(record)
    [found] = [item for item in ops.validator_findings(record, placed, facts) if item.code == code]
    assert (found.severity, found.subject) == (Severity.error, step)
    assert (found.message, found.action) == ops.VALIDATE_TEXT[code]
    for value in (*(item["id"] for item in steps), HOUSING, TAB, LID, "nope", "@nowhere"):
        assert value not in found.message
        assert value not in (found.action or "")


# --------------------------------------------------------------------------- work (item: one pass per index)


def counting_claim_visits(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Count each visit to an entry of the sequence's claims map."""
    visits = [0]
    real: Any = sequence._claims

    class Counted(Mapping[str, Any]):
        def __init__(self, data: Mapping[str, Any]) -> None:
            self.data = data

        def __getitem__(self, key: str) -> Any:
            return self.data[key]

        def __len__(self) -> int:
            return len(self.data)

        def __iter__(self) -> Iterator[str]:
            for key in self.data:
                visits[0] += 1
                yield key

    monkeypatch.setattr(sequence, "_claims", lambda *args: Counted(real(*args)))
    return visits


@pytest.mark.parametrize("benches", [2, 4, 8])
def test_membership_visits_each_claim_once_whatever_the_number_of_builds(
    monkeypatch: pytest.MonkeyPatch, benches: int
) -> None:
    """N bench units over M claims: the members index is one pass over the claims, so the visits grow as N + M,
    never N x M."""
    record, steps = units(benches)
    placed, facts = placed_and_facts(record)
    claims = len(ops.sequence(ops.normalize({"operations": steps}), placed).claims)
    assert claims == benches * 3
    visits = counting_claim_visits(monkeypatch)
    report = ops.check_order(ops.normalize({"operations": steps}), placed, facts)
    assert report.findings == ()
    assert visits[0] <= benches + claims


@pytest.mark.parametrize("benches", [2, 4, 8])
def test_repeated_benches_dont_rescan_their_build(monkeypatch: pytest.MonkeyPatch, benches: int) -> None:
    """N bench steps in one sub-build of S steps: the bench index is built with the build, so the bench rules
    visit the build's steps O(N + S) times, never N x S."""
    again = [{**BENCH, "id": f"bench-again-{number}"} for number in range(benches - 1)]
    steps = [dict(BENCH), *again, bond("mag-a"), bond("mag-b"), dict(PLACE)]
    size = len(steps) - 1  # the hanger's own steps
    visits = counting_step_visits(monkeypatch)
    report = order(steps)
    assert codes(report).count(ops.BENCH_MISPLACED) == 2 * (benches - 1)
    assert visits[0] <= benches + size


@pytest.mark.parametrize("magnets", [4, 32])
def test_repeated_installs_of_one_unit_dont_rescan_it(monkeypatch: pytest.MonkeyPatch, magnets: int) -> None:
    """One unit of a bench and M bonds installed M times, 2M + 1 steps: each install's count of the unit's
    pending steps comes from one ordered pass, so the rules visit the unit's steps O(steps) times, never M x M."""
    record, steps = units(1, magnets)
    steps += [{**steps[-1], "id": f"place-again-{number}"} for number in range(magnets - 1)]
    assert len(steps) == 2 * magnets + 1
    placed, facts = placed_and_facts(record)
    visits = counting_step_visits(monkeypatch)
    report = ops.check_order(ops.normalize({"operations": steps}), placed, facts)
    assert ops.SUB_BUILD_UNFINISHED not in codes(report)
    assert visits[0] <= len(steps)


def counting_owner_comparisons(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Count each comparison of two build keys while the claims map is made: the sub-build keys of the steps and
    the subassembly groups become keys that count their `==`."""
    comparisons, active = [0], [False]
    real: Any = sequence._claims

    class Key(str):
        __hash__ = str.__hash__

        def __eq__(self, other: object) -> bool:
            comparisons[0] += active[0]
            return str.__eq__(self, other)

    def counted(
        resolved: list[ops.Resolved], groups: Mapping[str, list[str]], placed: Inventory | None, *extra: Any
    ) -> Any:
        keyed = [
            (op if op.sub_build is None else replace(op, sub_build=Key(op.sub_build)), *rest)
            for op, *rest in resolved
        ]
        active[0] = True
        try:
            return real(keyed, {Key(key): members for key, members in groups.items()}, placed, *extra)
        finally:
            active[0] = False

    monkeypatch.setattr(sequence, "_claims", counted)
    return comparisons


@pytest.mark.parametrize("builds", [8, 64])
def test_many_builds_claiming_one_occurrence_dont_rescan_its_owners(
    monkeypatch: pytest.MonkeyPatch, builds: int
) -> None:
    """N sub-builds each bond one magnet: each claimant joins the magnet's owners in constant time, so the owner
    comparisons grow as N, never N x N, and the owners keep their claim order."""
    bases = [f"TST-3{number:03d}" for number in range(builds)]
    record = {
        "occurrences": [{"id": "shared", "PN": MAGNET}],
        "subassemblies": [
            {"id": "main", "title": "Main", "parts": [HOUSING, *bases], "occurrences": ["@shared"]}
        ],
        "joints": [],
    }
    steps = [
        {**bond("shared", f"b{number}"), "id": f"bond-b{number}", "into": base}
        for number, base in enumerate(bases)
    ]
    placed, facts = placed_and_facts(record)
    operations = ops.normalize({"operations": steps})
    assert ops.sequence(operations, placed).claims["shared"] == tuple(
        f"b{number}" for number in range(builds)
    )
    comparisons = counting_owner_comparisons(monkeypatch)
    report = ops.check_order(operations, placed, facts)
    assert codes(report).count(ops.SUB_BUILD_SHARED) == builds - 1
    assert ops.SUB_BUILD_SHARED not in codes(report, "bond-b0")
    assert comparisons[0] <= builds


# --------------------------------------------------------------------------- work (item: unit installs move once)


def counting_moves(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Count each member a unit install moves in the walk, and each visit to a Build's `moved` members after it."""
    visits = [0]

    class Moves(dict[str, frozenset[str]]):
        def __setitem__(self, key: str, value: frozenset[str]) -> None:
            visits[0] += len(value)
            super().__setitem__(key, value)

    class Run(ops._Run):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self.moved = Moves()

    class Moved(frozenset[str]):
        def __iter__(self) -> Iterator[str]:
            for item in super().__iter__():
                visits[0] += 1
                yield item

    class Counted(ops.Build):
        def __getattribute__(self, name: str) -> Any:
            value = super().__getattribute__(name)
            return Moved(value) if name == "moved" else value

    monkeypatch.setattr(sequence, "_Run", Run)
    monkeypatch.setattr(sequence, "Build", Counted)
    return visits


@pytest.mark.parametrize("magnets", [4, 32])
def test_repeated_installs_of_one_unit_move_its_members_once(
    monkeypatch: pytest.MonkeyPatch, magnets: int
) -> None:
    """One unit of a bench and M bonds installed M times: only its first install moves its M + 1 members, and the
    rules read them once for the receiving build's installers and once for its closures, so the work grows as M,
    never M x M. Each later install is `assembly.installed_twice`."""
    record, steps = units(1, magnets)
    steps += [{**steps[-1], "id": f"place-again-{number}"} for number in range(magnets - 1)]
    placed, facts = placed_and_facts(record)
    visits = counting_moves(monkeypatch)
    report = ops.check_order(ops.normalize({"operations": steps}), placed, facts)
    assert codes(report).count("assembly.installed_twice") == magnets - 1
    assert visits[0] <= 3 * (magnets + 1)


# --------------------------------------------------------------------------- work (item: one existing view)
