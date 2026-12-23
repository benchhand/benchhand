# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Stop flatmat's work when the host cancels the request.

flatmat has no cancel point, and its search for a bend order can run for seconds, so the hook installs a profile
function on its own thread that looks at the request's cancel flag at every Python call. A cancel then ends the work
within one call, not when flatmat returns. The stop is a ``BaseException`` no ``except Exception`` in flatmat, shapely
or OCP's wrappers can swallow, and it is turned into ``request-cancelled`` here.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from types import FrameType
from typing import Any

from benchhand_provider import Context, RequestCancelled


class _Stop(BaseException):  # noqa: N818 - control flow, never an error of its own
    """The cancel flag was seen inside flatmat."""


@contextmanager
def cancellable(ctx: Context) -> Iterator[None]:
    """Run the body with ``ctx``'s cancel flag watched at every call. Raises ``request-cancelled`` once the flag is
    set, in the body or just after it."""
    previous = sys.getprofile()

    def watch(frame: FrameType, event: str, arg: Any) -> None:
        if ctx.cancelled:
            raise _Stop

    sys.setprofile(watch)
    try:
        yield
    except _Stop:
        raise RequestCancelled from None
    finally:
        sys.setprofile(previous)
    ctx.raise_if_cancelled()
