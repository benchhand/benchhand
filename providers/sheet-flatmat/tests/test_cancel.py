# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A cancel stops flatmat's work and the DXF's inside a call, not when they return, and a cancelled call publishes
nothing.

The kit's cancel case shows the provider answers a cancel within the grace. These tests show why: ``cancellable``
looks at the request's cancel flag at every Python call, so work that flatmat would take seconds over ends at once,
and the hook looks again after each phase and before it publishes the DXF.
"""

from __future__ import annotations

import functools
import sys
import threading
from pathlib import Path
from typing import Any

import flatmat
import flatmat.dfm
import pytest
from benchhand_provider import Context, HookParamsBase, RequestCancelled
from benchhand_provider.context import Request
from benchhand_sheet_flatmat import provider as sheet
from benchhand_sheet_flatmat import readback
from benchhand_sheet_flatmat.cancel import cancellable
from benchhand_sheet_flatmat.check import run_check
from parts import SLOW_SEARCH, Part, folded, write_step

STEEL = {
    "name": "steel",
    "rmMpa": 400.0,
    "airRadiusPct": 0.16,
    "minROverT": 0.5,
    "minROverTAlongGrain": 1.0,
    "hemAllowed": True,
}
TOOLING = {"punch": "straight_88", "die": "V12"}
L_PART = Part(t=2.0, width=20.0, flats=(31.0, 31.0), bends=((90.0, 2.0),))


def context(out_dir: Path) -> tuple[Context, threading.Event]:
    flag = threading.Event()
    return Context(Request(1, out_dir, frozenset({"artifacts"}), flag), lambda method, params: None), flag


def test_a_cancel_set_in_the_middle_of_a_loop_stops_it_even_where_the_loop_swallows_exceptions(
    tmp_path: Path,
) -> None:
    ctx, flag = context(tmp_path)
    done = []

    def careful_step(index: int) -> None:
        try:
            if index == 3:
                flag.set()
            done.append(index)
        except Exception:  # a library that catches everything must not hide the cancel  # noqa: S110
            pass

    def loop() -> None:
        for index in range(1000):
            careful_step(index)

    with pytest.raises(RequestCancelled):
        cancellable(ctx, loop)
    assert done == [0, 1, 2]  # the call that would record index 3 never ran


def test_the_profile_function_before_the_call_is_back_after_it(tmp_path: Path) -> None:
    ctx, flag = context(tmp_path)
    before = sys.getprofile()
    assert cancellable(ctx, lambda: 7) == 7
    flag.set()
    with pytest.raises(RequestCancelled):
        cancellable(ctx, lambda: 7)
    assert sys.getprofile() is before


def test_a_cancel_just_as_the_work_returns_is_request_cancelled_never_the_stop(tmp_path: Path) -> None:
    """The work's last step sets the flag, in C, with no Python call after it: the next call is the profile
    function's teardown. A stop raised there would escape the hook as a ``BaseException``, which the provider
    runtime doesn't answer, and leave the call and a shutdown waiting on it unsettled."""
    ctx, flag = context(tmp_path)
    before = sys.getprofile()
    with pytest.raises(RequestCancelled):
        cancellable(ctx, functools.partial(setattr, flag, "_flag", True))
    assert sys.getprofile() is before


def test_a_cancel_during_the_bend_order_search_ends_flatmats_search_before_it_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The search of this part runs about 15 s. The cancel comes once the search has started, which the spy signals
    with an event, not a timer; the search must end by the cancel, which shows as the spy seeing an exception leave
    ``plan_bends`` and no plan come back."""
    step = write_step(folded(SLOW_SEARCH), tmp_path / "zigzag.step")
    pattern = flatmat.unfold_step(str(step), k=0.44)
    ctx, flag = context(tmp_path)
    outcomes: list[str] = []
    searching = threading.Event()
    real = flatmat.dfm.plan_bends

    def spy(*args: Any, **kwargs: Any) -> Any:
        searching.set()
        try:
            plan = real(*args, **kwargs)
        except BaseException as stopped:
            outcomes.append(type(stopped).__name__)
            raise
        outcomes.append("plan")
        return plan

    monkeypatch.setattr(flatmat.dfm, "plan_bends", spy)
    canceller = threading.Thread(target=lambda: searching.wait(60) and flag.set(), daemon=True)
    canceller.start()
    try:
        with pytest.raises(RequestCancelled):
            cancellable(ctx, run_check, pattern, {"material": STEEL, "tooling": TOOLING, "sequence": True})
    finally:
        searching.set()  # frees the canceller if the search never started
        canceller.join()
    assert outcomes == ["_Stop"]


@pytest.fixture(scope="module")
def l_step(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write_step(folded(L_PART), tmp_path_factory.mktemp("l") / "l.step")


def _params(out_dir: Path, step: Path) -> HookParamsBase:
    return HookParamsBase.model_validate(
        {
            "projectRoot": str(out_dir.parent),
            "outDir": str(out_dir),
            "input": {"step": str(step), "kFactor": 0.44, "dxf": f"{out_dir}/flat/part.dxf"},
        }
    )


def _cancelled_by(monkeypatch: pytest.MonkeyPatch, module: Any, name: str, flag: threading.Event) -> None:
    """Make ``module.name`` set ``flag`` once it has done its work, with no Python call after it: the next call
    the hook makes is the first to see the cancel."""
    real = getattr(module, name)

    def then_cancel(*args: Any, **kwargs: Any) -> Any:
        value = real(*args, **kwargs)
        flag._flag = True  # noqa: SLF001 - Event.set() is itself a Python call, which would be stopped
        return value

    monkeypatch.setattr(module, name, then_cancel)


@pytest.mark.parametrize(
    ("module", "name"),
    [(flatmat, "unfold_step"), (flatmat, "write_dxf"), (sheet, "read_back")],
    ids=["unfold-then-cancel", "dxf-written-then-cancel", "read-back-then-cancel"],
)
def test_a_cancel_at_the_end_of_any_phase_ends_the_call_as_cancelled_and_publishes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, l_step: Path, module: Any, name: str
) -> None:
    """A cancel just as flatmat's unfold returns comes back as ``request-cancelled``, not as the profile function's
    stop, which the provider runtime wouldn't answer; one after the DXF is written or read back is seen before the
    DXF is published."""
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    ctx, flag = context(out_dir)
    _cancelled_by(monkeypatch, module, name, flag)
    with pytest.raises(RequestCancelled):
        sheet.unfold(_params(out_dir, l_step), ctx)
    assert list(out_dir.rglob("*")) == []


def test_a_dxf_over_the_read_cap_is_neither_read_back_nor_published_and_fails_the_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, l_step: Path
) -> None:
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    ctx, _ = context(out_dir)
    monkeypatch.setattr(sheet, "MAX_DXF_BYTES", 1000)
    monkeypatch.setattr(readback, "read", None)  # the readback must not parse it
    result = sheet.unfold(_params(out_dir, l_step), ctx)
    assert result.output is not None
    problem = {"code": "too-large", "message": "the DXF is over 1000 bytes, so it isn't read back"}
    assert result.output["readback"] == {"agrees": False, "problems": [problem]}
    assert result.model_dump(mode="json", exclude_none=True)["coverage"] == {
        "status": "fail",
        "reason": "the DXF's readback disagrees with the flat pattern: the DXF is over 1000 bytes, so it isn't "
        "read back",
    }
    assert (result.artifacts, list(out_dir.rglob("*"))) == ([], [])


@pytest.mark.parametrize(
    ("bound", "what"),
    [
        (("MAX_ENTITIES", 3), "the DXF holds more than 3 entities"),
        (("MAX_POINTS", 4), "the DXF's curves need more than 4 points to compare"),
        (("MAX_PAIRS", 0), "the DXF's curves need more than 0 pairs to compare"),
    ],
    ids=["entities", "points", "pairs"],
)
def test_a_dxf_over_the_readbacks_budget_is_not_published_and_fails_the_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, l_step: Path, bound: tuple[str, int], what: str
) -> None:
    """The contract's rule for a DXF the readback couldn't compare: one problem, and no artifact."""
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    ctx, _ = context(out_dir)
    monkeypatch.setattr(readback, *bound)
    result = sheet.unfold(_params(out_dir, l_step), ctx)
    assert result.output is not None
    assert result.output["readback"] == {
        "agrees": False,
        "problems": [{"code": "too-complex", "message": what}],
    }
    assert result.model_dump(mode="json", exclude_none=True)["coverage"]["status"] == "fail"
    assert (result.artifacts, list(out_dir.rglob("*"))) == ([], [])
