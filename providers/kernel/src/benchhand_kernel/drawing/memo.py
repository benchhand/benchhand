# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What one sheet request asks of one part again and again, kept by the shape's identity (bead bhn-dqwa3).

``_auto`` lays a sheet out at each scale in turn until one fits, and each layout draws every view and probes the
part again: a view's hidden-line removal depends on the view's direction and not on its scale, and a ray toward the
viewer on the part alone. Inside ``sheet_request`` each ``ShapeMemo`` keeps each answer for the shape it was asked
of, the very object, and hands it back when the same question is asked of it again, so the layouts at other scales
share it. It holds the shape, so its identity is never reused while an answer for it is kept, and at most ``limit``
shapes, the last asked of, and ``MAX_ANSWERS`` answers for each. Everything kept goes when the request ends, refused
or not, so no native geometry outlives the request that made it. Outside a request nothing is kept. A question
whose answer raised is asked again. The answers live in a context variable, so each thread's request has its own."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Hashable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Final

MAX_ANSWERS: Final = 1 << 16
"""The most answers kept for one shape; past it a question is answered and not kept."""

_Held = OrderedDict[int, tuple[Any, dict[Hashable, Any]]]
_REQUEST: ContextVar[dict[str, _Held] | None] = ContextVar("benchhand_drawing_memo", default=None)
"""The answers of the sheet request being drawn, by memo name; None outside one."""


@contextmanager
def sheet_request() -> Iterator[None]:
    """Keep answers for the one sheet request drawn inside, and drop them all when it ends."""
    token = _REQUEST.set({})
    try:
        yield
    finally:
        _REQUEST.reset(token)


class ShapeMemo:
    """Answers of a pure function of a shape and of plain values ``key``, for the last ``limit`` shapes asked of in
    the current sheet request."""

    def __init__(self, name: str, limit: int) -> None:
        self._name = name
        self._limit = limit

    def get[T](self, shape: Any, key: Hashable, make: Callable[[], T]) -> T:
        """The answer kept for ``shape`` and ``key``, or ``make()``, kept while a sheet request is drawn."""
        request = _REQUEST.get()
        if request is None:
            return make()
        held = self._held(request.setdefault(self._name, OrderedDict()), shape)
        if key in held:
            return held[key]
        value = make()
        if len(held) < MAX_ANSWERS:
            held[key] = value
        return value

    def _held(self, shapes: _Held, shape: Any) -> dict[Hashable, Any]:
        """The answers kept for ``shape``, made the last shape asked of; a shape past the limit is dropped."""
        entry = shapes.get(id(shape))
        if entry is None or entry[0] is not shape:
            entry = (shape, {})
            shapes[id(shape)] = entry
        shapes.move_to_end(id(shape))
        while len(shapes) > self._limit:
            shapes.popitem(last=False)
        return entry[1]
