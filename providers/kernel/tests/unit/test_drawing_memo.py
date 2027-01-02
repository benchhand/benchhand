# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""How long ``drawing.memo`` keeps what a sheet request asked of a part (bead bhn-dqwa3): for that request alone,
kernel-free."""

from __future__ import annotations

import gc
import weakref

from benchhand_kernel.drawing.memo import ShapeMemo, sheet_request


class _Shape:
    """A stand-in for a native shape, which the memo keeps by identity."""


def test_a_sheet_request_keeps_each_answer_and_drops_the_shape_and_its_answers_when_it_ends() -> None:
    memo = ShapeMemo("test", limit=8)
    made: list[str] = []
    shape = _Shape()
    gone = weakref.ref(shape)

    def make() -> _Shape:
        made.append("answer")
        return _Shape()

    with sheet_request():
        answer = memo.get(shape, "key", make)
        assert memo.get(shape, "key", make) is answer
        kept = weakref.ref(answer)
    del shape, answer
    gc.collect()

    assert made == ["answer"]
    assert gone() is None and kept() is None


def test_outside_a_sheet_request_and_in_the_next_one_each_question_is_worked_out_again() -> None:
    memo = ShapeMemo("test", limit=8)
    made: list[int] = []
    shape = _Shape()

    def make() -> int:
        made.append(1)
        return len(made)

    assert memo.get(shape, "key", make) == 1
    assert memo.get(shape, "key", make) == 2
    with sheet_request():
        assert memo.get(shape, "key", make) == 3
    with sheet_request():
        assert memo.get(shape, "key", make) == 4
