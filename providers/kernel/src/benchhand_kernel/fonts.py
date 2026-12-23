# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The pinned font of a build (spec 016, FR-027, FR-070; security review S5 and S6; prototype ``cadmodel.fonts``).

A model that draws text must name its font file: no system font is ever used, because the same model would then
build another shape on another machine. The build passes the record's pinned font to the model's ``build`` and to
a manufacturing state's ``build_manufacture`` alike, as ``params["font_path"]``, so a hook that draws text has the
font the first one had.

- ``stage`` runs in the provider, once for a request: it refuses a pin that doesn't resolve beneath the project
  root with ``kernel.font_outside_project``, reads the font once, as a bounded copy, checks its sha256 and writes
  that copy into the request's own scratch folder (``benchhand_kernel.pool.request_scratch``). The kernel gets the
  copy, never the path the request names, so a font that is saved again mid-build changes nothing. A font that is
  missing, unreadable or differs from its hash is ``kernel.font_unusable``.
- ``refuse_without_font_path`` reads a model's source and refuses a ``text`` call that passes no font file path,
  ``fontPath=`` in CadQuery's ``Workplane.text`` and ``font_path=`` in build123d's ``Text``, with ``kernel.font_refused``
  and the line. A model with text and a request with no pinned font is refused the same way.
- ``refuse_unbound_parameter`` refuses a ``font_path`` among a part's parameters when the part binds no font in
  ``[inputs]``, with ``kernel.font_refused``: a ``[parameters]`` value is never a font the build verified.
- ``prepare`` runs in the worker, for each part: it checks the request's copy against its sha256 again, loads it in
  OCCT, and gives the path a model gets, relative to the part's scratch folder, so a record that reports it holds
  the same text whatever the output root or the worker count. It copies nothing. A copy that is gone, differs or
  doesn't load is ``kernel.font_unusable``.
- ``bound`` binds the kernel's text calls to the copy ``prepare`` gave, never to a value of ``params``, while a
  model's code runs (each adapter's ``bind_font``): a CadQuery ``Compound.makeText`` (``Workplane.text`` calls it)
  whose ``fontPath`` isn't the copy, and a build123d font that resolves to another file than the copy (``Text`` and
  ``Compound.make_text`` resolve it), fail the part with ``kernel.font_unusable``, and any text call of a request
  with no pinned font with ``kernel.font_refused``.
  The copy is resolved to an absolute path before the model's code runs, so a hook that changes directory can't
  pass the check with a relative path that now names another file. The first refusal is kept, and fails the part
  when the hooks return even if a hook caught it.
  The build fails closed rather than draw with a font that wasn't verified. CadQuery's free ``text`` function
  takes no ``fontPath`` keyword, so ``refuse_without_font_path`` refuses every call of it before the model runs."""

from __future__ import annotations

import ast
import contextlib
import os
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

from benchhand_kernel.inputs import InputError, materialize, read_verified

CODE_UNUSABLE = "kernel.font_unusable"
CODE_REFUSED = "kernel.font_refused"
CODE_OUTSIDE = "kernel.font_outside_project"
FONT_PARAM = "font_path"
"""The key a model reads its font file from in ``params``."""
PATH_KEYWORDS = ("fontPath", "font_path")
FACE_SIZE_MM = 10.0
COPY_NAME = "font.ttf"
"""The name of the request's verified copy in its scratch folder."""

Check = Callable[[Any, str], None]
"""What an adapter's ``bind_font`` calls for each text call: the font file the call uses, and the call's name."""


class FontError(Exception):
    """A font the build refuses. ``code`` is ``kernel.font_refused``, ``kernel.font_unusable`` or
    ``kernel.font_outside_project``."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _is_text_call(call: ast.Call) -> bool:
    function = call.func
    name = function.attr if isinstance(function, ast.Attribute) else getattr(function, "id", "")
    return name in ("text", "Text")


def text_calls(model: Path) -> list[ast.Call]:
    """The calls of ``model`` that draw text: a ``.text(...)`` of CadQuery and a ``Text(...)`` of build123d. A model
    that doesn't parse has none here: running it reports its syntax error with its own line."""
    try:
        tree = ast.parse(model.read_bytes(), filename=str(model))
    except (SyntaxError, ValueError, OSError):
        return []
    return [node for node in ast.walk(tree) if isinstance(node, ast.Call) and _is_text_call(node)]


def refuse_without_font_path(model: Path, pinned: bool) -> None:
    """``FontError`` (``kernel.font_refused``) for a text call with no font file path, and for a model with text when
    the request pins no font (``pinned`` is false)."""
    calls = text_calls(model)
    for call in calls:
        if not any(keyword.arg in PATH_KEYWORDS for keyword in call.keywords):
            raise FontError(
                CODE_REFUSED, f"{model.name}:{call.lineno}: text() must pass an explicit font file path"
            )
    if calls and not pinned:
        raise FontError(
            CODE_REFUSED, f"{model.name} draws text and the request pins no font: no system font is used"
        )


def refuse_unbound_parameter(parameters: Mapping[str, Any], font: str | None) -> None:
    """``FontError`` (``kernel.font_refused``) when ``parameters`` holds ``font_path`` and the part binds no font
    (``font``, the copy ``prepare`` gave, is None): a path from ``[parameters]`` was never read or hashed, so a text
    call bound to it would draw with bytes the recipe doesn't pin."""
    if font is None and FONT_PARAM in parameters:
        raise FontError(
            CODE_REFUSED,
            f"params[{FONT_PARAM!r}] comes from [parameters], and the part binds no font in [inputs]: the request "
            "pins no font, so no unverified font is used",
        )


def _beneath(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except (ValueError, OSError, RuntimeError):
        return False
    return True


def stage(font: Mapping[str, Any] | None, project_root: str, folder: Path) -> dict[str, str] | None:
    """The verified copy of the pinned ``font`` in the request's scratch ``folder``, as a file reference with the
    pin's sha256, or None when the request pins none. ``FontError``: ``kernel.font_outside_project`` when the pin
    doesn't resolve beneath ``project_root``, and ``kernel.font_unusable`` when it is missing, unreadable, too
    large or differs from its sha256."""
    if font is None:
        return None
    if not _beneath(Path(font["path"]), Path(project_root)):
        raise FontError(CODE_OUTSIDE, "the pinned font isn't beneath the project root")
    try:
        data = read_verified(font["path"], font["sha256"], "the pinned font")
    except InputError as error:
        raise FontError(CODE_UNUSABLE, f"{error} ({error.code})") from None
    return {"path": str(materialize(data, folder, COPY_NAME)), "sha256": font["sha256"].lower()}


def _loads(path: Path) -> bool:
    """Whether OCCT's font manager takes the font at ``path``, as both kernels ask it to before they draw (each draws
    with a system font when it doesn't), and its outlines load."""
    from OCP import NCollection  # noqa: PLC0415
    from OCP.Font import Font_FontMgr  # noqa: PLC0415
    from OCP.StdPrs import StdPrs_BRepFont  # noqa: PLC0415

    text = (
        getattr(NCollection, "NCollection_Utf8String", None) or NCollection.NCollection_String
    )  # OCP 7.9 or 8
    if Font_FontMgr.GetInstance_s().CheckFont(str(path)) is None:
        return False
    return bool(StdPrs_BRepFont().Init(text(str(path)), FACE_SIZE_MM, 0))


def prepare(copy: Mapping[str, Any] | None, refused: Mapping[str, str] | None, scratch: Path) -> str | None:
    """The path of the request's verified ``copy`` relative to the part's ``scratch`` folder, for ``params``, or None
    when the request pins no font. ``refused`` is the ``FontError`` that ``stage`` raised for the request, raised
    again here, so it fails each part as before. ``FontError`` (``kernel.font_unusable``) when the copy is gone,
    differs from its sha256 or doesn't load in OCCT."""
    if refused is not None:
        raise FontError(refused["code"], refused["message"])
    if copy is None:
        return None
    try:
        read_verified(copy["path"], copy["sha256"], "the copy of the pinned font")
    except InputError as error:
        raise FontError(CODE_UNUSABLE, f"{error} ({error.code})") from None
    if not _loads(Path(copy["path"])):
        raise FontError(CODE_UNUSABLE, "the pinned font doesn't load in the kernel")
    return os.path.relpath(copy["path"], scratch)


def _resolved(used: Any) -> str | None:
    """``used`` resolved strictly, or ``None`` when it can't be: a spelling like ``../missing/../font.ttf`` collapses
    to the copy in a non-strict ``realpath`` but isn't a path CadQuery can open, so it would draw with a system font."""
    try:
        return os.path.realpath(os.fspath(used), strict=True)
    except (OSError, ValueError):
        return None


def _checker(copy: str | None, latch: list[FontError]) -> Check:
    """The check of one text call against the request's ``copy``, an absolute path resolved before any model code
    ran, so a hook that changes directory can't make a relative path that names another file compare equal. Each
    refusal is kept in ``latch`` as well as raised, so a hook that catches it still fails."""

    def check(used: Any, call: str) -> None:
        if copy is None:
            refusal = FontError(
                CODE_REFUSED, f"{call} draws text and the request pins no font: no system font is used"
            )
        elif not used or _resolved(used) != copy:
            refusal = FontError(
                CODE_UNUSABLE,
                f"{call} uses the font file {str(used)[:200]!r}, not params[{FONT_PARAM!r}], the verified copy of "
                "the pinned font",
            )
        else:
            return
        latch.append(refusal)
        raise refusal

    return check


@contextlib.contextmanager
def bound(adapter: Any, copy: str | None) -> Iterator[None]:
    """Bind ``adapter``'s kernel text calls to the request's ``copy`` while the block runs, and unbind them after.
    ``copy`` is relative to the working directory on entry, before any model code runs. The block's first font
    refusal fails it on exit, even when the model caught it."""
    latch: list[FontError] = []
    undo = adapter.bind_font(_checker(None if copy is None else os.path.realpath(copy), latch))
    try:
        yield
    finally:
        undo()
        if latch:
            raise latch[0]
