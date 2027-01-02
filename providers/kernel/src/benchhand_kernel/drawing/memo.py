# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a sheet asks of one part again and again, kept by the shape's identity (bead bhn-dqwa3).

``_auto`` lays a sheet out at each scale in turn until one fits, and each layout draws every view and probes the
part again: a view's hidden-line removal depends on the view's direction and not on its scale, and a ray toward the
viewer on the part alone. ``ShapeMemo`` keeps each answer for the shape it was asked of, the very object, and hands
it back when the same question is asked of it again. It holds the shape, so its identity is never reused while an
answer for it is kept, and at most ``limit`` shapes, the last asked of, and ``MAX_ANSWERS`` answers for each. A
question whose answer raised is asked again. It is safe across threads: two that ask at once may both compute, and
the first answer kept stands."""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Callable, Hashable
from typing import Any, Final

MAX_ANSWERS: Final = 1 << 16
"""The most answers kept for one shape; past it a question is answered and not kept."""


class ShapeMemo:
    """Answers of a pure function of a shape and of plain values ``key``, for the last ``limit`` shapes asked of."""

    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._shapes: OrderedDict[int, tuple[Any, dict[Hashable, Any]]] = OrderedDict()
        self._lock = threading.Lock()

    def get[T](self, shape: Any, key: Hashable, make: Callable[[], T]) -> T:
        """The answer kept for ``shape`` and ``key``, or ``make()``, kept."""
        with self._lock:
            held = self._held(shape)
            if key in held:
                return held[key]
        value = make()
        with self._lock:
            held = self._held(shape)
            if len(held) < MAX_ANSWERS:
                value = held.setdefault(key, value)
        return value

    def _held(self, shape: Any) -> dict[Hashable, Any]:
        """The answers kept for ``shape``, made the last shape asked of; a shape past the limit is dropped."""
        entry = self._shapes.get(id(shape))
        if entry is None or entry[0] is not shape:
            entry = (shape, {})
            self._shapes[id(shape)] = entry
        self._shapes.move_to_end(id(shape))
        while len(self._shapes) > self._limit:
            self._shapes.popitem(last=False)
        return entry[1]
