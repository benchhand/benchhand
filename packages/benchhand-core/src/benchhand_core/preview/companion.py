# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The companion page, the front page of ``benchhand serve`` (design-v8.8-m6 §M6.2; bead bhn-bn3w.9.5).

``ui/companion`` builds the page into this package's ``companion/`` folder (``task companion``): ``index.html``, the
one script ``app.js``, the style sheets, the fonts and the icons. The folder is package data, so a wheel carries it and
needs no Node. :func:`page` answers a request path with one file of it, or with nothing.

What is served is exactly the regular files the folder holds, listed again for each request, so a page built while
``serve`` runs is the page served (a link, a hidden name or a folder that is not a folder is left out). A request path is matched against that list as a whole, so
``..``, an absolute path, a backslash, a hidden name or a link names nothing, and no path is joined to the folder
before it is checked. Each file is read within :data:`MOST_BYTES`.

Every answer carries :data:`POLICY`: the page and everything it loads come from its own origin. The record bodies, the
model and the files are the host's own ``/api/`` routes, so the page needs no other site."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final

__all__ = ["BUILDS_PATH", "INDEX_PATHS", "MOST_BYTES", "POLICY", "ROOT", "Asset", "page"]

ROOT: Final = Path(__file__).resolve().parents[1] / "companion"
"""The folder ``task companion`` builds the page into."""
INDEX_PATHS: Final = frozenset({"/", "/index.html"})
"""The paths of the page itself."""
BUILDS_PATH: Final = "/builds"
"""Where the index of the kept builds moved to when the page took ``/``."""
MOST_BYTES: Final = 16 * 1024 * 1024
"""The most bytes of one file the host reads: the script is under a megabyte, so a file past this is not the page's."""
POLICY: Final = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob: data:; font-src 'self'; "
    "connect-src 'self' blob: data:; base-uri 'none'; form-action 'none'; object-src 'none'; frame-ancestors 'none'"
)
"""The content security policy of every answer. It allows the page's own origin only, and ``blob:`` and ``data:`` for
what the page makes from bytes it already holds (a model's embedded images, the zip of Download all). The page's
``index.html`` holds the same line in a ``meta`` element, so a copy served some other way keeps it."""
_TYPES: Final = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
    ".json": "application/json",
    ".txt": "text/plain; charset=utf-8",
}
"""The types of what ``task companion`` writes; any other suffix is served as bytes."""
_OCTETS: Final = "application/octet-stream"


@dataclass(frozen=True)
class Asset:
    """One file of the page: its bytes and its type."""

    body: bytes
    kind: str


def page(path: str, root: Path | None = None) -> Asset | None:
    """The file of the page at the URL path ``path`` (already percent-decoded), or None when the page holds none, or
    holds one that can't be read whole within :data:`MOST_BYTES`. ``/`` is ``index.html``."""
    folder = ROOT if root is None else root
    name = "index.html" if path in INDEX_PATHS else path.removeprefix("/")
    listed = _files(folder)
    found = listed.get(name)
    if found is None:
        return None
    try:
        with found.open("rb") as handle:
            body = handle.read(MOST_BYTES + 1)
    except OSError:
        return None
    if len(body) > MOST_BYTES:
        return None
    return Asset(body, _TYPES.get(PurePosixPath(name).suffix.lower(), _OCTETS))


def _files(folder: Path) -> dict[str, Path]:
    """The regular files under ``folder``, by their path from it with ``/``, links, hidden names and any file under a
    link left out. Empty when the folder isn't there."""
    found: dict[str, Path] = {}
    try:
        for current, folders, names in os.walk(folder, followlinks=False):
            here = Path(current)
            folders[:] = [
                each for each in folders if not each.startswith(".") and not (here / each).is_symlink()
            ]
            for each in names:
                file = here / each
                if not each.startswith(".") and not file.is_symlink() and file.is_file():
                    found[file.relative_to(folder).as_posix()] = file
    except OSError:
        return {}
    return found
