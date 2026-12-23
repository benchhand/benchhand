# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Stop flatmat's work, and the DXF's, when the host cancels the request.

flatmat has no cancel point, and its search for a bend order can run for seconds, so ``cancellable`` installs a
profile function on its own thread that looks at the request's cancel flag at every Python call of the work. A
cancel then ends the work within one call, not when flatmat returns. The stop is a ``BaseException`` no
``except Exception`` in flatmat, ezdxf, shapely or OCP's wrappers can swallow.

The stop is caught outside the profiled call, after the profile function is gone, and turned into
``request-cancelled`` there. The profile function only stops a Python call, never a C one, so it can't fire on the
call that removes it: no stop ever escapes to the provider runtime, which answers a hook's ``Exception`` but would
leave the call unsettled on a ``BaseException``.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from types import FrameType
from typing import Any

from benchhand_provider import Context, RequestCancelled


class _Stop(BaseException):  # noqa: N818 - control flow, never an error of its own
    """The cancel flag was seen inside the work."""


def _watched[T](ctx: Context, work: Callable[..., T], args: tuple[Any, ...]) -> T:
    """``work(*args)`` with the profile function in place, and the one before it put back however it ends."""
    previous = sys.getprofile()

    def watch(_frame: FrameType, event: str, _arg: Any) -> None:
        if event == "call" and ctx.cancelled:
            raise _Stop

    sys.setprofile(watch)
    try:
        return work(*args)
    finally:
        sys.setprofile(previous)


def cancellable[T](ctx: Context, work: Callable[..., T], *args: Any) -> T:
    """``work(*args)``, with ``ctx``'s cancel flag watched at every Python call it makes. Raises
    ``request-cancelled`` once the flag is set, during the work or by the time it returns."""
    try:
        result = _watched(ctx, work, args)
    except _Stop:
        raise RequestCancelled from None
    ctx.raise_if_cancelled()
    return result
