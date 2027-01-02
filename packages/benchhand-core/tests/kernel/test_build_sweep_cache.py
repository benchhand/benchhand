# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build reuses each joint sweep side from the result cache while its key and its near set hold, and sweeps the
rest (result cache design §4, §5 and §8, slice 6; bead bhn-tzdnd).

A saved ``lamp-fdm`` with a second moving joint, ``j-arm`` (base to upper link, below which ``j-003`` turns the
head), and a static ``shelf``, a contact's end, and ``post`` is built by the real ``build_version`` through its job directory, with the real part
and result caches in the repository's common dir. The kernel is ``test_build_reuse``'s stand-in, whose STEP is a
digest of what the part's build reads, and whose ``joint_sweep`` is :class:`Sweeper`: a geometric stand-in that gives
each side an envelope round its joint's world origin, engages each static occurrence whose placed record box meets
it, collides with the shelf or the post when its box meets it, and leaves out each fit whose stated regions all
hold its joint's world origin, as the kernel's ``_qualified`` does. It refuses a request the kernel's admission rule refuses, honours the request's ``sweep`` and records each
request, so a test reads which sides a build swept."""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from benchhand_contracts import sweep_admission, violations
from benchhand_contracts.models.provider.protocol_schema import KernelJointSweepInput
from benchhand_core.kernel.assemble_stage import HostKernel
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.result_cache import RESULT_CACHE_DIR
from benchhand_core.kernel.sweep_stage import KernelSweep, sweep_of
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.store import find_store, project_store_dir
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers.calls import HookOutcome
from project.save_support import World, saved, world

from kernel.test_build_reuse import Accessor, Kernel

RECEIPT = "https://benchhand.dev/contracts/store/receipt.schema.json"
LAUNCH = "d" * 64
ARM = """
[joint.j-arm]
type = "revolute"
parent = "base"
child = "upper-link"
axis = [0, 0, 1]
origin = [0, 0, 40]
nominal = 0
range = [-90, 90]

[occurrence.shelf]
pn = "LMP-0008"
parent = "base_sub"
at = [1000, 0, 0]

[occurrence.post]
pn = "LMP-0008"
parent = "base_sub"
at = [2000, 0, 0]
"""
CONTACT = """
[IF-009]
kind = "contact"
a = { occ = "head", feature = "seat" }
b = { occ = "shelf", feature = "knurl", region = { min = [-650, -10, 30], max = [-630, 10, 50] } }
"""
"""A contact of the head with the shelf whose region, in the shelf's frame, holds j-003's world origin where the shelf
stands, so j-003's sweep leaves it out."""
HEAD = ["head", "head-bushing", "head-insert"]
MOVING = {"j-arm": ["upper-link", *HEAD], "j-003": HEAD}
"""What moves with each joint, as the kernel's rule gives it: the core computes it on its own."""
BOUNDS = {"min": [0.0, 0.0, 0.0], "max": [10.0, 10.0, 10.0]}
"""Every part's build-record bounds: a 10 mm cube at its origin."""
OBSTACLES = ("shelf", "post")
"""The static occurrences the stand-in collides with once they meet an envelope."""
SIDES = ["j-arm/low", "j-arm/high", "j-003/low", "j-003/high"]


@dataclass
class Accessing(Accessor):
    """:class:`Accessor` that gives each provider's launch digest too, which a sweep side's key names."""

    def launch_digests(self) -> Mapping[str, str]:
        return dict.fromkeys(self.keys, LAUNCH)


@dataclass
class Sweeper:
    """The geometric ``joint_sweep`` stand-in. ``moving`` overrides what a joint reports it moved, ``engaged`` adds an
    occurrence a joint reports engaged, ``coverage`` is the reply's coverage, and ``tamper`` rewrites its subjects."""

    moving: dict[str, list[str]] = field(default_factory=dict)
    engaged: dict[str, list[str]] = field(default_factory=dict)
    coverage: str = "pass"
    tamper: Callable[[list[dict[str, Any]]], list[dict[str, Any]]] | None = None
    requests: list[KernelJointSweepInput] = field(default_factory=list)

    def __call__(self, request: KernelJointSweepInput) -> KernelSweep:
        self.requests.append(request)
        refused = sweep_admission.why_refused(request)
        if refused is not None:  # as the kernel's ``refused``: the whole request, with nothing swept
            return sweep_of("kernel-build123d", _refusal(refused))
        placed = {each.occurrence: each.placement for each in request.occurrences}
        named = request.sweep or [each.joint for each in request.joints]
        subjects: list[dict[str, Any]] = []
        for joint in request.joints:
            if joint.joint not in named:
                continue
            if joint.type.value == "fixed":
                subjects.append({"joint": joint.joint, "status": "not_applicable", "reason": "fixed_joint"})
                continue
            centre = _placed_point(placed[joint.parent], joint.origin)
            fits = [
                each
                for each in request.fits or ()
                if each.a in MOVING[joint.joint] or each.b in MOVING[joint.joint]
            ]
            for side, end in (("low", joint.range[0]), ("high", joint.range[1])):
                subjects.append(
                    self._side(joint.joint, side, abs(end - joint.nominal), centre, (placed, fits))
                )
        if self.tamper is not None:
            subjects = self.tamper(subjects)
        output = {
            "operation": "joint_sweep",
            "kernel": {"name": "build123d", "version": "0.13.0"},
            "values": {"subjects": subjects},
        }
        reason = None if self.coverage == "pass" else "kernel.timeout: the sweep ran out"
        return sweep_of("kernel-build123d", HookOutcome(self.coverage, reason, {"output": output}))

    def _side(
        self,
        joint: str,
        side: str,
        travel: float,
        centre: list[float],
        scene: tuple[dict[str, Any], list[Any]],
    ) -> dict[str, Any]:
        placed, fits = scene
        y = (centre[1], centre[1] + 50) if side == "low" else (centre[1] - 50, centre[1])
        low, high = [centre[0] - 50, y[0], centre[2] - 50], [centre[0] + 50, y[1], centre[2] + 50]
        static = [path for path in placed if path not in MOVING[joint]]
        met = [path for path in static if _meets(_box(placed[path]), (low, high))]
        left_out = [
            each.model_dump(mode="json", by_alias=True, exclude_none=True)
            for each in fits
            if _qualified(each, placed, centre)
        ]
        subject: dict[str, Any] = {
            "joint": joint,
            "side": side,
            "unit": "deg",
            "deflection_mm": 0.05,
            "samples": math.floor(travel) + 1,
            "left_out": left_out,
            "status": "pass",
            "measured": travel,
            "moving": self.moving.get(joint, MOVING[joint]),
            "engaged": [*met, *self.engaged.get(joint, [])],
            "envelope": [{"min": low, "max": high}],
        }
        obstacle = next((path for path in met if path in OBSTACLES), None)
        if obstacle is not None:
            collision = {"pose": 10.0, "a": MOVING[joint][0], "b": obstacle, "overlap_mm3": 1.0}
            return {
                **subject,
                "status": "fail",
                "reason": "sweep.collision",
                "measured": 9.0,
                "collision": collision,
            }
        return subject


def _qualified(fit: Any, placed: Mapping[str, list[float]], centre: list[float]) -> bool:
    """Whether ``fit``'s stated regions, each in its end's frame, all hold ``centre``: a fit with none explains
    nothing."""
    regions = [
        (end, region) for end, region in ((fit.a, fit.a_region), (fit.b, fit.b_region)) if region is not None
    ]
    return bool(regions) and all(
        all(
            low <= value <= high
            for value, low, high in zip(_local(placed[end], centre), region.min, region.max, strict=True)
        )
        for end, region in regions
    )


def _local(matrix: list[float], point: list[float]) -> list[float]:
    """``point`` in the frame ``matrix``, a rigid 4x4 row-major placement, places."""
    moved = [point[row] - matrix[4 * row + 3] for row in range(3)]
    return [sum(matrix[4 * row + column] * moved[row] for row in range(3)) for column in range(3)]


def _refusal(why: str) -> HookOutcome:
    output = {
        "operation": "joint_sweep",
        "kernel": {"name": "build123d", "version": "0.13.0"},
        "invalid": {"code": "kernel.query_invalid", "message": why},
    }
    return HookOutcome("fail", f"kernel.query_invalid: {why}", {"output": output})


def _placed_point(matrix: list[float], point: list[float]) -> list[float]:
    return [
        sum(matrix[4 * row + column] * point[column] for column in range(3)) + matrix[4 * row + 3]
        for row in range(3)
    ]


def _box(matrix: list[float]) -> tuple[list[float], list[float]]:
    corners = [_placed_point(matrix, [x, y, z]) for x in (0, 10) for y in (0, 10) for z in (0, 10)]
    return [min(each[axis] for each in corners) for axis in range(3)], [
        max(each[axis] for each in corners) for axis in range(3)
    ]


def _meets(one: tuple[list[float], list[float]], other: tuple[list[float], list[float]]) -> bool:
    return all(one[0][axis] <= other[1][axis] and one[1][axis] >= other[0][axis] for axis in range(3))


def _bounded(pn: str, record: dict[str, Any]) -> None:
    record["metrics"]["bounds_mm"] = BOUNDS


@pytest.fixture
def lamp(tmp_path: Path) -> World:
    project = world(tmp_path, lamp=True)
    with (project.folder / "assembly.toml").open("a") as assembly:
        assembly.write(ARM)
    with (project.folder / "interfaces.toml").open("a") as interfaces:
        interfaces.write(CONTACT)
    return project


def _save(project: World, version: str) -> str:
    return saved(project.save(f"version {version}", version=version)).version


def _build(
    project: World,
    version: str,
    sweeper: Sweeper,
    *,
    fresh: bool = False,
    tamper: Callable[[str, dict[str, Any]], None] = _bounded,
) -> BuildDone:
    kernel = Kernel(tamper=tamper, swept=sweeper)
    done = build_version(project.open(), kernel, BuildCall(version, new_ulid(), fresh=fresh), Accessing())
    assert isinstance(done, BuildDone), done
    assert not done.failed, done.errors
    return done


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new, 1))


def _swept(done: BuildDone) -> dict[str, dict[str, Any]]:
    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    return {each["subject"]: each for each in checks if each["check"] == "joint_sweep"}


def _reused(done: BuildDone) -> list[str]:
    return sorted(subject for subject, each in _swept(done).items() if each.get("source") == "reused")


def _asked(sweeper: Sweeper) -> list[str] | None:
    """The moving joints the last request named, or None when it named none, so the kernel swept every joint."""
    last = sweeper.requests[-1].sweep
    return None if last is None else [each for each in last if each in MOVING]


def _reasons(done: BuildDone) -> dict[str, str | None]:
    """Each moving joint side's result reason."""
    return {subject: each.get("reason") for subject, each in _swept(done).items() if subject in SIDES}


def _receipt(done: BuildDone) -> dict[str, Any]:
    return json.loads((done.job.folder / "receipt.json").read_bytes())


def _verdicts(done: BuildDone) -> dict[str, tuple[Any, ...]]:
    """Each side's result with its reuse marks left out: what a fresh run must equal."""
    return {
        subject: (each["status"], each.get("reason"), each.get("measured"), each.get("report"))
        for subject, each in _swept(done).items()
    }


def _sweep_entries(project: World) -> list[Path]:
    store = find_store(project.folder)
    folder = project_store_dir(store, project.open().project_id) / RESULT_CACHE_DIR / "sweep"  # type: ignore[arg-type]
    return sorted(folder.glob("*/entry.json")) if folder.is_dir() else []


def test_a_rebuild_reuses_every_side_sends_no_sweep_and_judges_each_as_a_fresh_run(lamp: World) -> None:
    version = _save(lamp, "0.1.0")
    first, again = Sweeper(), Sweeper()
    built = _build(lamp, version, first)
    reused = _build(lamp, version, again)

    assert len(_sweep_entries(lamp)) == 4
    assert first.requests[0].sweep is None and again.requests == []
    assert _verdicts(reused) == _verdicts(built)
    assert _reused(reused) == sorted(SIDES) and _reused(built) == []
    marks = {each["reused_from"]["job"] for each in _swept(reused).values() if "reused_from" in each}
    assert marks == {built.job_id}
    receipt = _receipt(reused)
    assert violations(RECEIPT, receipt) == []
    rows = receipt["reused_results"]
    assert sorted(
        f"{row['key_document']['joint']['joint']}/{row['key_document']['side']}" for row in rows
    ) == sorted(SIDES)
    assert all(row["entry"] == f"result-cache/sweep/{row['key']}" for row in rows)
    assert "reused_results" not in _receipt(built)


def test_a_fresh_build_reuses_nothing_and_stores_what_the_next_build_reuses(lamp: World) -> None:
    version = _save(lamp, "0.1.0")
    fresh = Sweeper()
    done = _build(lamp, version, fresh, fresh=True)
    assert fresh.requests[0].sweep is None
    assert _reused(done) == [] and "reused_results" not in _receipt(done)

    sweeper = Sweeper()
    again = _build(lamp, version, sweeper, fresh=False)
    assert sweeper.requests == [] and _reused(again) == sorted(SIDES)

    warm = Sweeper()
    assert _reused(_build(lamp, version, warm, fresh=True)) == [] and warm.requests[0].sweep is None


def test_a_new_head_reruns_both_joints_it_rides_on(lamp: World) -> None:
    _build(lamp, _save(lamp, "0.1.0"), Sweeper())
    with (lamp.folder / "parts/LMP-0004/model.py").open("a") as model:
        model.write("# a new head\n")
    sweeper = Sweeper()
    done = _build(lamp, _save(lamp, "0.2.0"), sweeper)

    assert _asked(sweeper) is None  # j-arm too: the head rides on j-003, which is below it
    assert _reused(done) == []


def test_a_static_part_near_one_envelope_reruns_that_joint_alone(lamp: World) -> None:
    _build(lamp, _save(lamp, "0.1.0"), Sweeper())
    with (lamp.folder / "parts/LMP-0001/model.py").open("a") as model:
        model.write("# a new base\n")
    sweeper = Sweeper()
    done = _build(lamp, _save(lamp, "0.2.0"), sweeper)

    assert _asked(sweeper) == ["j-arm"]  # the base is near j-arm's envelope, and far from j-003's
    assert _reused(done) == ["j-003/high", "j-003/low"]


def test_a_post_moved_into_the_path_reruns_that_side_and_fails(lamp: World) -> None:
    _build(lamp, _save(lamp, "0.1.0"), Sweeper())
    _edit(lamp.folder / "assembly.toml", "at = [2000, 0, 0]", "at = [20, 20, 20]")
    sweeper = Sweeper()
    done = _build(lamp, _save(lamp, "0.2.0"), sweeper)

    assert _asked(sweeper) == ["j-arm"]
    swept = _swept(done)
    assert (swept["j-arm/low"]["status"], swept["j-arm/low"]["reason"]) == ("fail", "sweep.collision")
    assert "post" in swept["j-arm/low"]["message"]
    assert swept["j-arm/high"]["status"] == "pass" and "source" not in swept["j-arm/high"]
    assert _reused(done) == ["j-003/high", "j-003/low"]


def test_a_parent_frame_turned_under_a_fixed_child_misses(lamp: World) -> None:
    """#1863 review, as the #1917 review asked, with a turn the kernel poses: the upper link, j-003's parent, turns a
    quarter about z while the head, j-003's child, keeps its nominal placement. j-003's origin, in the upper link's
    frame, turns into the post's way, far from every envelope the first build stored, so only the keyed parent frame
    tells. The upper link's fit with the head is made a fastened one, so no fit end is what tells."""
    _edit(lamp.folder / "interfaces.toml", '[IF-006]\nkind = "fit"', '[IF-006]\nkind = "fastened"')
    _edit(lamp.folder / "assembly.toml", "at = [2000, 0, 0]", "at = [0, 380, 40]")
    first = _build(lamp, _save(lamp, "0.1.0"), Sweeper())
    assert _swept(first)["j-003/low"]["status"] == "pass"
    turned = 'pn = "LMP-0003"\nrot = { axis = [0, 0, 1], deg = 90 }\n'
    _edit(lamp.folder / "assembly.toml", 'pn = "LMP-0003"\n', turned)
    sweeper = Sweeper()
    done = _build(lamp, _save(lamp, "0.2.0"), sweeper)

    assert _asked(sweeper) is None  # j-arm too: the upper link moves with it
    assert _swept(done)["j-003/low"]["status"] == "fail"
    assert "post" in _swept(done)["j-003/low"]["message"]
    assert "j-003/low" not in _reused(done)


def test_a_far_fit_end_moved_misses_as_its_fresh_sweep_leaves_the_fit_out(lamp: World) -> None:
    """#1863 review, with the region the #1917 review asked for: the shelf, the static end of a contact with the
    head, moves from one far place to another. No envelope meets it, but its region then no longer holds j-003's
    origin, so the kernel no longer leaves the contact out: the fit end is keyed and j-003 is swept again."""
    first = _build(lamp, _save(lamp, "0.1.0"), Sweeper())
    assert _swept(first)["j-003/low"]["report"]["left_out"] == ["IF-009"]
    _edit(lamp.folder / "assembly.toml", "at = [1000, 0, 0]", "at = [0, 200, 0]")
    sweeper = Sweeper()
    done = _build(lamp, _save(lamp, "0.2.0"), sweeper)

    assert _asked(sweeper) is None  # a fit end of j-arm too, through the head
    assert _swept(done)["j-003/low"]["report"].get("left_out", []) == []
    assert _reused(done) == []


def test_a_far_post_the_kernel_refuses_reuses_no_side_as_a_fresh_build(lamp: World) -> None:
    """#1917 review: the post, far from every envelope and in no key, moves past the kernel's admission rule, which
    refuses the whole request. A rebuild asks the kernel as a fresh build does, and reads the same refusal."""
    _build(lamp, _save(lamp, "0.1.0"), Sweeper())
    _edit(lamp.folder / "assembly.toml", "at = [2000, 0, 0]", "at = [1_000_001, 0, 0]")
    version = _save(lamp, "0.2.0")
    normal, fresh = Sweeper(), Sweeper()
    built = _build(lamp, version, normal)
    rebuilt = _build(lamp, version, fresh, fresh=True)

    assert len(normal.requests) == 1 and len(fresh.requests) == 1
    for done in (built, rebuilt):
        assert _reasons(done) == dict.fromkeys(SIDES, "sweep.not_run")
        assert _reused(done) == [] and "reused_results" not in _receipt(done)
    assert _verdicts(built) == _verdicts(rebuilt)


def test_a_reply_that_isnt_a_pass_stores_nothing(lamp: World) -> None:
    version = _save(lamp, "0.1.0")
    _build(lamp, version, Sweeper(coverage="unknown"))
    assert _sweep_entries(lamp) == []
    sweeper = Sweeper()
    _build(lamp, version, sweeper)
    assert sweeper.requests[0].sweep is None


def test_a_subset_reply_that_isnt_a_pass_credits_no_hit(lamp: World) -> None:
    """A warm cache, and a new base that sends j-arm alone: its reply times out, so every side is ``sweep.not_run``
    and no hit of j-003 is credited."""
    _build(lamp, _save(lamp, "0.1.0"), Sweeper())
    with (lamp.folder / "parts/LMP-0001/model.py").open("a") as model:
        model.write("# a new base\n")
    sweeper = Sweeper(coverage="unknown")
    done = _build(lamp, _save(lamp, "0.2.0"), sweeper)

    assert _asked(sweeper) == ["j-arm"]
    assert _reasons(done) == dict.fromkeys(SIDES, "sweep.not_run")
    assert _reused(done) == [] and "reused_results" not in _receipt(done)


@pytest.mark.parametrize(
    ("tamper", "why"),
    [
        (lambda subjects: [], "it gave no subject for"),
        (lambda subjects: [*subjects, subjects[0]], "twice"),
        (
            lambda subjects: [each for each in subjects if each.get("side") != "high"],
            "it gave no subject for j-arm/high",
        ),
    ],
    ids=["empty", "repeated", "a-side-missing"],
)
def test_a_pass_reply_that_doesnt_answer_the_request_credits_and_stores_nothing(
    lamp: World, tamper: Callable[[list[dict[str, Any]]], list[dict[str, Any]]], why: str
) -> None:
    """#1917 review: a warm cache, and a new base that sends j-arm alone, whose ``pass`` reply leaves a side out or
    gives one twice. Every side is ``sweep.not_run`` as for a reply with no usable output, no hit of j-003 is
    credited, and nothing is stored."""
    _build(lamp, _save(lamp, "0.1.0"), Sweeper())
    entries = {each: each.read_bytes() for each in _sweep_entries(lamp)}
    with (lamp.folder / "parts/LMP-0001/model.py").open("a") as model:
        model.write("# a new base\n")
    sweeper = Sweeper(tamper=tamper)
    done = _build(lamp, _save(lamp, "0.2.0"), sweeper)

    assert _asked(sweeper) == ["j-arm"]
    assert _reasons(done) == dict.fromkeys(SIDES, "sweep.not_run")
    assert all(why in each["message"] for subject, each in _swept(done).items() if subject in SIDES)
    assert _reused(done) == [] and "reused_results" not in _receipt(done)
    assert {each: each.read_bytes() for each in _sweep_entries(lamp)} == entries


STAND = """
[occurrence.stand]
pn = "LMP-0008"
parent = "base_sub"
at = [{x}, 0, 0]
"""


@pytest.mark.parametrize(
    ("x", "asked"), [(50.05, ["j-arm"]), (50.2, [])], ids=["within-the-margin", "past-the-margin"]
)
def test_a_new_static_part_at_the_envelope_boundary(lamp: World, x: float, asked: list[str]) -> None:
    """A new static part whose box starts just past j-arm's envelope, at x = 50: within :data:`MARGIN_MM` it is near,
    so j-arm is swept again though the stand-in engages nothing there; past it, every side is reused."""
    _build(lamp, _save(lamp, "0.1.0"), Sweeper())
    with (lamp.folder / "assembly.toml").open("a") as assembly:
        assembly.write(STAND.format(x=x))
    sweeper = Sweeper()
    done = _build(lamp, _save(lamp, "0.2.0"), sweeper)

    assert (_asked(sweeper) if sweeper.requests else []) == asked
    assert _reused(done) == sorted(
        set(SIDES) - {f"{joint}/{side}" for joint in asked for side in ("low", "high")}
    )


@pytest.mark.parametrize(
    ("reported", "why"),
    [
        ({"moving": {"j-003": HEAD[:2]}}, "the kernel moved"),
        ({"engaged": {"j-003": ["shelf"]}}, "which the core reads as clear"),
    ],
    ids=["moving", "engaged"],
)
def test_the_store_time_guard_refuses_a_side_the_kernel_reads_otherwise(
    lamp: World, caplog: pytest.LogCaptureFixture, reported: dict[str, Any], why: str
) -> None:
    version = _save(lamp, "0.1.0")
    with caplog.at_level(logging.INFO, logger="benchhand_core.kernel.sweep_cache"):
        _build(lamp, version, Sweeper(**reported))
    assert len(_sweep_entries(lamp)) == 2
    assert any(why in each.getMessage() and "j-003/" in each.getMessage() for each in caplog.records)
    sweeper = Sweeper()
    done = _build(lamp, version, sweeper)
    assert _asked(sweeper) == ["j-003"]
    assert _reused(done) == ["j-arm/high", "j-arm/low"]


def test_a_static_occurrence_with_no_bounds_stores_no_side(lamp: World) -> None:
    def unbounded(pn: str, record: dict[str, Any]) -> None:
        if pn != "LMP-0001":
            _bounded(pn, record)
        else:
            del record["metrics"]["bounds_mm"]

    version = _save(lamp, "0.1.0")
    _build(lamp, version, Sweeper(), tamper=unbounded)
    assert _sweep_entries(lamp) == []


def test_a_damaged_entry_is_a_miss_swept_again(lamp: World) -> None:
    version = _save(lamp, "0.1.0")
    _build(lamp, version, Sweeper())
    for entry in _sweep_entries(lamp):
        entry.write_bytes(entry.read_bytes().replace(b'"measured":', b'"measured": ', 1)[:-2])
    sweeper = Sweeper()
    done = _build(lamp, version, sweeper)

    assert sweeper.requests[0].sweep is None and _reused(done) == []
    assert any(each.code == "cache.entry_damaged" for each in done.findings)


def test_a_store_that_fails_warns_and_the_next_build_sweeps_again(lamp: World) -> None:
    def failing(point: str) -> None:
        if point.startswith("result-cache.entry_written("):
            raise OSError(28, "No space left on device")

    version = _save(lamp, "0.1.0")
    with fault_hook(failing):
        done = _build(lamp, version, Sweeper())
    assert _sweep_entries(lamp) == []
    assert any(each.code == "cache.store_failed" for each in done.findings)
    sweeper = Sweeper()
    _build(lamp, version, sweeper)
    assert sweeper.requests[0].sweep is None


class _Lease:
    """A leased provider that negotiated ``features``, keeping the input of each call it is sent."""

    failure = None

    def __init__(self, features: frozenset[str]) -> None:
        self.features = features
        self.sent: list[dict[str, Any]] = []

    def __enter__(self) -> _Lease:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        return None

    def call(self, _hook: str, params: dict[str, Any]) -> SimpleNamespace:
        self.sent.append(params["input"])
        outcome = HookOutcome("unknown", "not answered here")
        return SimpleNamespace(result=lambda _timeout: outcome, uses=(), dispatched=True, cancel=lambda: None)


@pytest.mark.parametrize("negotiated", [True, False], ids=["sweep-reuse", "older-provider"])
def test_the_host_kernel_sends_the_subset_only_to_a_provider_that_negotiated_sweep_reuse(
    negotiated: bool,
) -> None:
    lease = _Lease(frozenset({"sweep-reuse"} if negotiated else set()))
    host = SimpleNamespace(
        project_root=Path("/project"),
        open_inputs=lambda _report, _names: (),
        lease=lambda *_, **__: lease,
        record_uses=lambda *_: None,
    )
    report = SimpleNamespace(context=SimpleNamespace(call_id="call"), provider=lambda _name: None)
    kernel = HostKernel(host, report, lambda: False)  # type: ignore[arg-type]  # only what sweep reaches
    request = SimpleNamespace(model_dump=lambda **_: {"operation": "joint_sweep", "sweep": ["j-arm"]})

    kernel.sweep(Path("/out"), request)  # type: ignore[arg-type]

    assert lease.sent == [{"operation": "joint_sweep", **({"sweep": ["j-arm"]} if negotiated else {})}]
