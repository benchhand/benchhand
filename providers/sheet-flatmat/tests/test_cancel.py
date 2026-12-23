# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A cancel stops flatmat's work inside a call, not when flatmat returns.

The kit's cancel case shows the provider answers a cancel within the grace. These tests show why: ``cancellable``
looks at the request's cancel flag at every Python call, so work that flatmat would take seconds over ends at once.
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path
from typing import Any

import flatmat
import flatmat.dfm
import pytest
from benchhand_provider import Context, RequestCancelled
from benchhand_provider.context import Request
from benchhand_sheet_flatmat.cancel import cancellable
from benchhand_sheet_flatmat.check import run_check
from parts import SLOW_SEARCH, folded, write_step

STEEL = {
    "name": "steel",
    "rmMpa": 400.0,
    "airRadiusPct": 0.16,
    "minROverT": 0.5,
    "minROverTAlongGrain": 1.0,
    "hemAllowed": True,
}


def context(tmp_path: Path) -> tuple[Context, threading.Event]:
    flag = threading.Event()
    return Context(Request(1, tmp_path, frozenset(), flag), lambda method, params: None), flag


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

    with pytest.raises(RequestCancelled), cancellable(ctx):
        for index in range(1000):
            careful_step(index)
    assert done == [0, 1, 2]  # the call that would record index 3 never ran


def test_the_profile_function_before_the_call_is_back_after_it(tmp_path: Path) -> None:
    ctx, flag = context(tmp_path)
    before = sys.getprofile()
    with cancellable(ctx):
        pass
    flag.set()
    with pytest.raises(RequestCancelled), cancellable(ctx):
        pass
    assert sys.getprofile() is before


def test_a_cancel_during_the_bend_order_search_ends_flatmats_search_before_it_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The search of this part runs about 15 s. The cancel comes 0.5 s in; the search must end by the cancel, which
    shows as the spy seeing an exception leave ``plan_bends`` and no plan come back."""
    step = write_step(folded(SLOW_SEARCH), tmp_path / "zigzag.step")
    pattern = flatmat.unfold_step(str(step), k=0.44)
    ctx, flag = context(tmp_path)
    outcomes: list[str] = []
    real = flatmat.dfm.plan_bends

    def spy(*args: Any, **kwargs: Any) -> Any:
        try:
            plan = real(*args, **kwargs)
        except BaseException as stopped:
            outcomes.append(type(stopped).__name__)
            raise
        outcomes.append("plan")
        return plan

    monkeypatch.setattr(flatmat.dfm, "plan_bends", spy)
    timer = threading.Timer(0.5, flag.set)
    timer.start()
    try:
        with pytest.raises(RequestCancelled), cancellable(ctx):
            run_check(pattern, {"material": STEEL, "sequence": True})
    finally:
        timer.cancel()
    assert outcomes == ["_Stop"]
