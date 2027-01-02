# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``diff`` operation of ``kernel/inspect`` (spec 016, FR-039 to FR-041, FR-067; research R13; SC-008; bead
bhn-8llvk). Each case drives the real provider over the protocol with the real kernel (``task kernel-test
cadquery|build123d``), on STEP files this suite writes with the provider's own writer, and sends the pairs the host's
fast path would leave to it.

The prototype's ``test_diff_reports_the_arm_extension``, ``test_diff_splits_identical_parts_into_shared_only``,
``test_diff_splits_overlapping_and_nested_parts`` and ``test_diff_reports_any_failure_as_an_error_row_and_keeps_going``
are ported by name. The prototype reported an unchanged part's shared volume; a ``DiffRow`` of state ``unchanged``
holds no volume, so the ported cases check the state and method. The prototype's error cases raised from a stubbed
Boolean; over the protocol the failures are input files the provider can't use. Every result is wrapped as the host
wraps it and validated against ``VersionDiffResult``, and no part the budget didn't reach reads unchanged."""

from __future__ import annotations

import hashlib
import math
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from _builds import SUITE
from benchhand_contracts.models.provider.protocol_schema import KernelDiffInput
from benchhand_contracts.validation import validate
from benchhand_kernel import pool, step
from benchhand_kernel.diff import serve_diff
from benchhand_kernel.pool import DEFAULT_WORKERS, usable_cpus
from benchhand_kernel.provider import installed_kernel
from benchhand_provider import Context, HookParamsBase
from benchhand_provider.context import Request
from held_deadline_support import Watch, gone, run_to_deadline
from OCP.BRep import BRep_Builder
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.TopoDS import TopoDS_Compound
from provider_driver import Result, provider

WORK_FOLDER = Path(__file__).resolve().parent
DIFF_RESULT = "https://benchhand.dev/contracts/model/diff.schema.json"
DIFF_ROW = f"{DIFF_RESULT}#/$defs/DiffRow"
BOSS_V = math.pi * 16 * 5
ARM_V1 = 70 * 20 * 5 + BOSS_V - math.pi * 9 * 5
BASE, ARM = "TST-0001", "TST-0002"
SLOW_HOLES = 30
"""The slow part: a plate with 30 by 30 bores, whose common with itself shifted takes OCCT tens of seconds."""
DEADLINE_BUDGET_S = 60.0
"""The budget of the slow cases. It is only a number the test's held clock passes: the clock stands still until the
workers the case needs are where it wants them, then moves past it, so no real time decides what the deadline reaches."""
READY_WITHIN_S = 180.0
"""How long the workers get to start, load the kernel and reach their parts: a hang guard, never a measure of speed."""


def box(low: tuple[float, float, float], high: tuple[float, float, float]) -> Any:
    return BRepPrimAPI_MakeBox(gp_Pnt(*low), gp_Pnt(*high)).Shape()


def cylinder(centre: tuple[float, float, float], radius: float, height: float) -> Any:
    return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(*centre), gp_Dir(0, 0, 1)), radius, height).Shape()


def swing_arm(length: float) -> Any:
    """The prototype's arm fixture: a (length + 10) by 20 by 5 plate at z 20, a boss of radius 4 on its end and a
    bore of diameter 6 at the pivot."""
    plate = box((-10, -10, 20), (length, 10, 25))
    body = BRepAlgoAPI_Fuse(plate, cylinder((length - 10, 0, 25), 4.0, 5.0)).Shape()
    return BRepAlgoAPI_Cut(body, cylinder((0, 0, 20), 3.0, 5.0)).Shape()


def base_block() -> Any:
    return BRepAlgoAPI_Cut(box((-20, -20, 0), (20, 20, 20)), cylinder((0, 0, -1), 3.0, 22.0)).Shape()


def bored_plate(shift: float) -> Any:
    """A plate of ``SLOW_HOLES`` by ``SLOW_HOLES`` bores, ``shift`` mm along x: about 900 faces."""
    size = 2.0 * SLOW_HOLES
    bores, builder = TopoDS_Compound(), BRep_Builder()
    builder.MakeCompound(bores)
    for i in range(SLOW_HOLES):
        for j in range(SLOW_HOLES):
            builder.Add(bores, cylinder((shift + 1 + 2 * i, 1 + 2 * j, -1), 0.6, 4.0))
    return BRepAlgoAPI_Cut(box((shift, 0, 0), (shift + size, size, 2)), bores).Shape()


A, B = (0.0, 0.0, 0.0), (10.0, 10.0, 10.0)


class Snapshot:
    """The STEP files of two versions, as the host's snapshot holds them, and the provider that diffs them."""

    def __init__(self, base: Path) -> None:
        self.base = base
        self.folder = base / "snapshot"
        for folder in (self.folder, base / "project", base / "tmp"):
            folder.mkdir(exist_ok=True)
        self.runs = 0

    def geometry(self, pn: str, shape: Any, side: str) -> dict[str, Any]:
        path = self.folder / f"{pn}-{side}.step"
        step.write_step(shape, f"{pn} part", path)
        return self.entry(pn, path)

    def entry(self, pn: str, path: Path) -> dict[str, Any]:
        glb = self.folder / f"{pn}.glb"
        glb.write_bytes(b"glTF")
        return {
            "pn": pn,
            "step": {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()},
            "glb": {"path": str(glb), "sha256": hashlib.sha256(b"glTF").hexdigest()},
            "source": "built",
        }

    def pair(self, pn: str, a: Any, b: Any) -> dict[str, Any]:
        return {"pn": pn, "a": self.geometry(pn, a, "a"), "b": self.geometry(pn, b, "b")}

    def diff(self, pairs: list[dict[str, Any]], budget_s: float = 60.0) -> list[dict[str, Any]]:
        """The rows of one diff request, checked as the host's ``VersionDiffResult``."""
        self.runs += 1
        with provider(self.base, self.base / "tmp") as host:
            result = host.inspect(
                self.base / f"out-{self.runs}", {"operation": "diff", "budget_s": budget_s, "pairs": pairs}
            )
        return self._checked(_output(result)["rows"], pairs, budget_s)

    def diff_at_deadline(
        self, pairs: list[dict[str, Any]], running: list[str], monkeypatch: pytest.MonkeyPatch
    ) -> list[dict[str, Any]]:
        """The rows of one diff request that runs in this process on a held clock, with the real comparison behind
        ``real_diff_work`` marks. The clock stays at the request's start until each part of ``running`` has its mark
        (``<pn>.done`` of a part that finishes, ``<pn>.pid`` of one that never does) and a worker is on as many slow
        parts as the pool has workers, or the slow parts there are when fewer. It then moves past the budget, and
        every worker still on a part must be gone."""
        self.runs += 1
        out = self.base / f"out-{self.runs}"
        out.mkdir()
        request = KernelDiffInput.model_validate(
            {"operation": "diff", "budget_s": DEADLINE_BUDGET_S, "pairs": pairs}
        )
        params = HookParamsBase.model_validate(
            {"projectRoot": str(self.base), "outDir": str(out), "input": {}}
        )
        ctx = Context(Request(1, out, frozenset(), threading.Event()), lambda *_: None)
        kernel = installed_kernel()
        slow = [pn for pn in running if pn.startswith("SLW")]
        held = min(len(slow), DEFAULT_WORKERS, usable_cpus())
        result, killed_at_deadline = run_to_deadline(
            lambda started: serve_diff(
                request,
                params,
                ctx,
                kernel,
                started,
                work="real_diff_work:compare",
                sys_path=[str(WORK_FOLDER)],
            ),
            DEADLINE_BUDGET_S,
            Watch(
                running=lambda: (
                    all(self._done(pn) for pn in running if pn not in slow) and len(self._started()) >= held
                ),
                killed=lambda: all(gone(pid, 0.0) for pid in self._started().values()),
            ),
            lambda clock: monkeypatch.setattr(pool, "time", SimpleNamespace(monotonic=clock.monotonic)),
            READY_WITHIN_S,
        )
        assert killed_at_deadline, (
            "a worker still on a part outlived the deadline, or the parts never all started"
        )
        assert result.output is not None
        assert (kernel.name.value, result.output["operation"]) == (SUITE, "diff")
        return self._checked(result.output["rows"], pairs, DEADLINE_BUDGET_S)

    def _done(self, pn: str) -> bool:
        return (self.folder / f"{pn}.done").exists()

    def _started(self) -> dict[str, int]:
        """The worker pid of each slow part that has written its mark whole."""
        found: dict[str, int] = {}
        for mark in self.folder.glob("*.pid"):
            fields = mark.read_text().split()
            if len(fields) == 2:  # noqa: PLR2004 - a pid and a process group: anything less is half written
                found[mark.stem] = int(fields[0])
        return found

    def _checked(
        self, rows: list[dict[str, Any]], pairs: list[dict[str, Any]], budget_s: float
    ) -> list[dict[str, Any]]:
        assert [row["pn"] for row in rows] == sorted(pair["pn"] for pair in pairs)
        complete = all(
            row["state"] not in ("unknown", "error") and row.get("method") != "approximate" for row in rows
        )
        validate(
            DIFF_RESULT, {"a": "v1", "b": "v2", "parts": rows, "budget_s": budget_s, "complete": complete}
        )
        return rows


def _output(result: Result) -> dict[str, Any]:
    output = result.result["output"]
    assert (output["operation"], output["kernel"]["name"]) == ("diff", SUITE)
    assert "verdict" not in output and "verdict" not in result.result
    return output


@pytest.fixture
def snapshot(tmp_path: Path) -> Snapshot:
    return Snapshot(tmp_path)


@pytest.fixture(scope="module")
def slow_pair() -> tuple[Any, Any]:
    return bored_plate(0.0), bored_plate(0.5)


def _volumes(row: dict[str, Any]) -> list[float]:
    return [round(row[key], 6) for key in ("shared_mm3", "a_only_mm3", "b_only_mm3")]


def _budget(pn: str) -> dict[str, Any]:
    return {"pn": pn, "state": "unknown", "method": "unknown", "reason": "budget"}


def test_diff_reports_the_arm_extension(snapshot: Snapshot) -> None:
    rows = snapshot.diff(
        [
            snapshot.pair(BASE, base_block(), base_block()),
            snapshot.pair(ARM, swing_arm(60.0), swing_arm(80.0)),
        ]
    )
    base, arm = rows
    assert base == {"pn": BASE, "state": "unchanged", "method": "exact"}
    assert (arm["pn"], arm["state"], arm["method"]) == (ARM, "changed", "exact")
    assert arm["a_only_mm3"] == pytest.approx(BOSS_V, abs=1e-3)  # the boss moves 20 mm with the arm end
    assert arm["b_only_mm3"] == pytest.approx(2000 + BOSS_V, abs=1e-3)
    assert arm["shared_mm3"] == pytest.approx(ARM_V1 - BOSS_V, abs=1e-3)


def test_diff_splits_identical_parts_into_shared_only(snapshot: Snapshot) -> None:
    same = snapshot.geometry("IDN-0001", box(A, B), "a")
    rows = snapshot.diff(
        [{"pn": "IDN-0001", "a": same, "b": same}, snapshot.pair("IDN-0002", box(A, B), box(A, B))]
    )
    assert rows == [
        {"pn": "IDN-0001", "state": "unchanged", "method": "exact"},
        {"pn": "IDN-0002", "state": "unchanged", "method": "exact"},
    ]


def test_diff_splits_overlapping_and_nested_parts(snapshot: Snapshot) -> None:
    whole, moved, small = box(A, B), box((5, 0, 0), (15, 10, 10)), box((4, 4, 4), (6, 6, 6))
    rows = snapshot.diff(
        [
            snapshot.pair("OVL-0001", whole, moved),
            snapshot.pair("OVL-0002", whole, small),
            snapshot.pair("OVL-0003", small, whole),
        ]
    )
    assert [(row["state"], row["method"], _volumes(row)) for row in rows] == [
        ("changed", "exact", [500.0, 500.0, 500.0]),
        ("changed", "exact", [8.0, 992.0, 0.0]),
        ("changed", "exact", [8.0, 0.0, 992.0]),
    ]


def test_diff_refuses_a_version_file_that_is_a_link_out_of_the_project_and_reads_the_rest(
    snapshot: Snapshot, tmp_path_factory: pytest.TempPathFactory
) -> None:
    good = snapshot.pair("LNK-0002", box(A, B), box((5, 0, 0), (15, 10, 10)))
    linked = snapshot.pair("LNK-0001", box(A, B), box(A, B))
    inside = Path(linked["b"]["step"]["path"])
    outside = tmp_path_factory.mktemp("outside") / inside.name
    outside.write_bytes(inside.read_bytes())
    inside.unlink()
    inside.symlink_to(outside)
    rows = snapshot.diff([linked, good])
    assert [(row["pn"], row["state"], row.get("message")) for row in rows] == [
        (
            "LNK-0001",
            "error",
            "kernel.input_unreadable: the STEP of LNK-0001 in version b (LNK-0001-b.step) is, or lies behind, "
            "a symbolic link, which isn't followed",
        ),
        ("LNK-0002", "changed", None),
    ]


def test_diff_refuses_a_scratch_link_and_leaves_the_folder_it_points_at_alone(snapshot: Snapshot) -> None:
    """``outDir/scratch`` links to a sibling folder that holds a folder named like a part, with a file in it: the pool
    would have reused that folder and removed it."""
    sibling = snapshot.base / "precious"
    sentinel = sibling / "LNK-0001" / "keep.txt"
    sentinel.parent.mkdir(parents=True)
    sentinel.write_text("mine", encoding="utf-8")
    out = snapshot.base / "out-link"
    out.mkdir()
    (out / "scratch").symlink_to(sibling, target_is_directory=True)
    pairs = [snapshot.pair("LNK-0001", box(A, B), box((5, 0, 0), (15, 10, 10)))]
    with provider(snapshot.base, snapshot.base / "tmp") as host:
        result = host.inspect(out, {"operation": "diff", "budget_s": 60.0, "pairs": pairs})
    assert result.result["output"]["invalid"] == {
        "code": "kernel.input_unreadable",
        "message": "outDir/scratch is a symbolic link, which isn't followed",
    }
    assert sentinel.read_text(encoding="utf-8") == "mine"
    assert sorted(path.name for path in sibling.iterdir()) == ["LNK-0001"]


def test_diff_reports_any_failure_as_an_error_row_and_keeps_going(snapshot: Snapshot) -> None:
    good = snapshot.pair("ERR-0002", box(A, B), box((5, 0, 0), (15, 10, 10)))
    missing = snapshot.pair("ERR-0001", box(A, B), box(A, B))
    Path(missing["b"]["step"]["path"]).unlink()
    changed = snapshot.pair("ERR-0003", box(A, B), box(A, B))
    Path(changed["a"]["step"]["path"]).write_bytes(b"not the file the host hashed")
    garbled = snapshot.pair("ERR-0004", box(A, B), box(A, B))
    noise = Path(garbled["b"]["step"]["path"])
    noise.write_bytes(b"this is no STEP file\n")
    garbled["b"]["step"]["sha256"] = hashlib.sha256(noise.read_bytes()).hexdigest()
    rows = snapshot.diff([missing, good, changed, garbled])
    errors = [
        (row["pn"], row["state"], row["method"], row.get("message"))
        for row in rows
        if row["state"] == "error"
    ]
    assert errors == [
        (
            "ERR-0001",
            "error",
            "exact",
            "kernel.input_missing: the STEP of ERR-0001 in version b (ERR-0001-b.step) doesn't exist",
        ),
        (
            "ERR-0003",
            "error",
            "exact",
            "kernel.geometry_mismatch: the STEP of ERR-0003 in version a (ERR-0003-a.step) differs from its sha256",
        ),
        (
            "ERR-0004",
            "error",
            "exact",
            "kernel.input_unreadable: the STEP of ERR-0004 in version b: "
            f"OCCT couldn't read {garbled['b']['step']['sha256']}.step back",
        ),
    ]
    assert (rows[1]["pn"], rows[1]["state"], _volumes(rows[1])) == (
        "ERR-0002",
        "changed",
        [500.0, 500.0, 500.0],
    )


def test_one_slow_part_is_unknown_and_the_others_are_exact(
    snapshot: Snapshot, slow_pair: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The fast parts come first in the request, so a single worker runs them before the slow part: the case holds
    on one CPU as on many. The deadline passes once both fast parts are done and the slow one has begun."""
    rows = snapshot.diff_at_deadline(
        [
            snapshot.pair("FST-0002", box(A, B), box((5, 0, 0), (15, 10, 10))),
            snapshot.pair("FST-0003", box(A, B), box(A, B)),
            snapshot.pair("SLW-0001", *slow_pair),
        ],
        ["FST-0002", "FST-0003", "SLW-0001"],
        monkeypatch,
    )
    assert [(row["pn"], row["state"], row["method"]) for row in rows] == [
        ("FST-0002", "changed", "exact"),
        ("FST-0003", "unchanged", "exact"),
        ("SLW-0001", "unknown", "unknown"),
    ]
    assert rows[2] == _budget("SLW-0001")


def test_parts_queued_behind_slow_parts_are_unknown_and_never_unchanged(
    snapshot: Snapshot, slow_pair: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Four slow parts take every worker the provider has, one on one CPU, so the identical parts queued behind them
    are never reached: each is unknown with the reason budget, never unchanged, and none of them starts (SC-008)."""
    slow = [snapshot.pair(f"SLW-000{number}", *slow_pair) for number in range(1, 5)]
    queued = [snapshot.pair(f"QUE-000{number}", box(A, B), box(A, B)) for number in range(1, 3)]
    rows = snapshot.diff_at_deadline([*slow, *queued], [pair["pn"] for pair in slow], monkeypatch)
    assert rows == [
        _budget(pn) for pn in ("QUE-0001", "QUE-0002", "SLW-0001", "SLW-0002", "SLW-0003", "SLW-0004")
    ]
    assert list(snapshot.folder.glob("QUE-*.done")) == []


def test_an_oversized_fallback_is_unknown_with_reason_budget(
    snapshot: Snapshot, slow_pair: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A 10 m part needs far more than 2^24 voxels at any pitch that would resolve the 10 mm change. This provider
    runs no voxel fallback, so that part, unreached behind the slow parts, is unknown with the reason budget and
    never approximate (FR-040, FR-067)."""
    slow = [snapshot.pair(f"SLW-000{number}", *slow_pair) for number in range(1, 5)]
    huge = snapshot.pair("BIG-0001", box(A, (10_000, 10_000, 10_000)), box(A, (10_000, 10_000, 10_010)))
    rows = snapshot.diff_at_deadline([*slow, huge], [pair["pn"] for pair in slow], monkeypatch)
    assert rows[0] == _budget("BIG-0001")
    assert all(row.get("method") != "approximate" for row in rows)
    assert list(snapshot.folder.glob("BIG-*.done")) == []


def test_every_row_is_a_legal_state_method_combination(
    snapshot: Snapshot, slow_pair: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = snapshot.pair("ERR-0005", box(A, B), box(A, B))
    Path(missing["a"]["step"]["path"]).unlink()
    rows = snapshot.diff_at_deadline(
        [
            snapshot.pair("UNC-0001", box(A, B), box(A, B)),
            snapshot.pair("CHG-0002", box(A, B), box((5, 0, 0), (15, 10, 10))),
            {"pn": "ADD-0003", "b": snapshot.geometry("ADD-0003", box(A, B), "b")},
            {"pn": "REM-0004", "a": snapshot.geometry("REM-0004", box(A, B), "a")},
            missing,
            snapshot.pair("SLW-0006", *slow_pair),
        ],
        ["UNC-0001", "CHG-0002", "ERR-0005", "SLW-0006"],
        monkeypatch,
    )
    for row in rows:
        validate(DIFF_ROW, row)
    assert {row["pn"]: (row["state"], row.get("method"), sorted(row)) for row in rows} == {
        "ADD-0003": ("added", None, ["pn", "state"]),
        "CHG-0002": (
            "changed",
            "exact",
            ["a_only_mm3", "b_only_mm3", "method", "pn", "shared_mm3", "state"],
        ),
        "ERR-0005": ("error", "exact", ["message", "method", "pn", "state"]),
        "REM-0004": ("removed", None, ["pn", "state"]),
        "SLW-0006": ("unknown", "unknown", ["method", "pn", "reason", "state"]),
        "UNC-0001": ("unchanged", "exact", ["method", "pn", "state"]),
    }
