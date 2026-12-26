# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where a part's files may be written: below the request's ``outDir``, at a path that holds no file yet and that no
file the part reads shares (PR #1412 review r1, P0).

The host plans each output of a part below a fresh ``outDir``, but the protocol takes any absolute path, and the
writer of an output opens it for writing: an ``outputs.step`` set by mistake to the part's imported STEP file would
write over the vendor's file, and the cleanup of a failed part would remove it. So :func:`refusal` refuses a part
whose output resolves outside ``outDir``, is one of the files it reads (its model or STEP file, a bound input or a
source file), is another of its outputs, or already holds something, with ``kernel.destination_refused``. The
provider asks it of each part before it dispatches the part, and the worker again before it reads or writes a byte,
so a failed part removes only the files its own writers made (:class:`Made`). A guard against an honest mistake or an ordinary concurrent
edit (ADR-0026)."""

from __future__ import annotations

import os
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

from benchhand_kernel import inputs

DESTINATION_REFUSED = "kernel.destination_refused"
OUTPUTS = ("step", "glb", "record", "manufacture_step", "features")
"""The keys of a worker request that name an output file."""


def outputs(request: Mapping[str, Any]) -> list[str]:
    """Each output file the worker ``request`` names, in a fixed order."""
    return [str(request[key]) for key in OUTPUTS if request.get(key)]


def _read(request: Mapping[str, Any]) -> Iterator[str]:
    """Each file the worker ``request`` reads: its model or STEP file, each bound input and each source file."""
    yield str(request["model"])
    for ref in (request.get("inputs") or {}).values():
        yield str(ref["path"])
    sources = request.get("sources") or {}
    root = sources.get("root")
    if root:
        for relative in sources.get("files") or {}:
            yield os.path.join(str(root), relative)


def refusal(request: Mapping[str, Any]) -> str | None:
    """Why the worker ``request``'s outputs may not be written, or None: an output outside its ``out_dir``, one that
    is a file the part reads or another of its outputs, or one that already holds a file."""
    pn = request["pn"]
    if not request.get("out_dir"):
        return f"{pn}'s request names no output folder to keep its files below"
    root = os.path.realpath(request["out_dir"])
    read = {os.path.realpath(each) for each in _read(request)}
    seen: set[str] = set()
    for path in outputs(request):
        real = os.path.realpath(path)
        if not real.startswith(root + os.sep):
            return f"{pn}'s output {path} isn't below the request's output folder {request['out_dir']}"
        if real in read:
            return f"{pn}'s output {path} is a file the part reads, which is never written over"
        if real in seen:
            return f"{pn}'s output {path} is also another of its outputs"
        if os.path.lexists(path):
            return f"{pn}'s output {path} already holds a file, which is never written over"
        seen.add(real)
    return None


def refuse(request: Mapping[str, Any]) -> None:
    """``InputError`` with ``kernel.destination_refused`` when :func:`refusal` refuses ``request``'s outputs."""
    why = refusal(request)
    if why is not None:
        raise inputs.InputError(DESTINATION_REFUSED, why)


class Made:
    """The output files a part's own writers made. A writer :meth:`claim`s its path just before it writes it, which
    refuses a path that holds something by then, so a failed part's :meth:`remove` unlinks only files it created and
    never a requested destination it didn't write, such as a file saved there since :func:`refuse` looked (PR #1412
    review r2, P0)."""

    def __init__(self) -> None:
        self._paths: list[Path] = []

    def claim(self, path: str | Path) -> Path:
        """``path`` to write, recorded as made. ``InputError`` with ``kernel.destination_refused`` when it already
        holds a file."""
        if os.path.lexists(path):
            raise inputs.InputError(
                DESTINATION_REFUSED, f"the output {path} already holds a file, which is never written over"
            )
        self._paths.append(Path(path))
        return Path(path)

    def remove(self) -> None:
        """Unlink each claimed file the part's writers left."""
        for path in self._paths:
            path.unlink(missing_ok=True)
