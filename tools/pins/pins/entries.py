# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Find the pinned downloads in the repo's TOML files: a table holding a ``url`` and a ``sha256``.

Four files hold them: a provider's ``benchhand-provider.toml`` (each ``[[environment.files]]`` entry, spec 010 FR-071),
``freecad-versions.toml`` (each platform's archive, spec 015 FR-001), ``solver-pins.toml`` (each host's gmsh and
CalculiX archive, design-v8.7 §6 Install) and ``tools/ci/verapdf-pins.toml`` (veraPDF's installer and its Java
runtime, for the release gate's run). The scan is by line, so a rewrite keeps the
file's comments and layout. ``tomllib`` reads the same file as a cross-check: a pin the scan can't place (an inline
table, an upper-case digest) fails the run, because a hash nobody checks is a wrong pass.
"""

from __future__ import annotations

import re
import tomllib
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PIN_FILE_NAMES = ("benchhand-provider.toml", "freecad-versions.toml", "solver-pins.toml", "verapdf-pins.toml")
# What renovate.json's ignorePaths and the other tools skip: dependencies, the frozen prototype, research output.
SKIPPED_DIRS = frozenset({".git", ".venv", "node_modules", "reference", "research", ".specify", "build"})
SKIPPED_PREFIX = "tests/fixtures/"

_HEADER = re.compile(r"^\s*\[")
_HEADER_TEXT = re.compile(r"\s+|\s*#.*$")
_URL = re.compile(r'^\s*url\s*=\s*"([^"\n]*)"\s*(#.*)?$')
_SHA256 = re.compile(r'^\s*sha256\s*=\s*"([0-9a-f]{64})"\s*(#.*)?$')


class PinsError(Exception):
    """A pin that can't be read, downloaded or rewritten. The message names the file or URL."""


@dataclass(frozen=True)
class Pin:
    path: Path
    line: int  # 0-based index of the sha256 line
    url: str
    sha256: str
    table: str = ""  # the table's identity in its file: its header, and which of the same-named headers it is

    @property
    def where(self) -> str:
        return f"{self.path}:{self.line + 1}"


def find_pin_files(root: Path) -> list[Path]:
    found: list[Path] = []
    for path in sorted(root.rglob("*.toml")):
        relative = path.relative_to(root)
        if path.name not in PIN_FILE_NAMES or SKIPPED_DIRS & set(relative.parts):
            continue
        if relative.as_posix().startswith(SKIPPED_PREFIX):
            continue
        found.append(path)
    return found


def _scan(path: Path, lines: list[str]) -> list[Pin]:
    pins: list[Pin] = []
    url: str | None = None
    sha_line: int | None = None
    sha: str | None = None
    table = ""
    seen: Counter[str] = Counter()

    def close() -> None:
        if url is not None and sha_line is not None and sha is not None:
            pins.append(Pin(path, sha_line, url, sha, table))

    for index, line in enumerate(lines):
        if _HEADER.match(line):
            close()
            url = sha_line = sha = None
            header = _HEADER_TEXT.sub("", line)
            table = f"{header}#{seen[header]}"
            seen[header] += 1
        elif match := _URL.match(line):
            url = match.group(1)
        elif match := _SHA256.match(line):
            sha_line, sha = index, match.group(1)
    close()
    return pins


def _walk(node: Any) -> list[tuple[str, str]]:
    if isinstance(node, list):
        return [pair for item in node for pair in _walk(item)]
    if not isinstance(node, dict):
        return []
    pairs = (
        [(node["url"], node["sha256"])]
        if isinstance(node.get("url"), str) and isinstance(node.get("sha256"), str)
        else []
    )
    return pairs + [pair for value in node.values() for pair in _walk(value)]


def read_pins(path: Path, text: str) -> list[Pin]:
    """The pins in ``text``, each with the line of its sha256. Raises ``PinsError`` for a pin the scan can't place."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise PinsError(f"{path}: not valid TOML: {exc}") from exc
    pins = _scan(path, text.splitlines())
    if Counter(_walk(data)) != Counter((pin.url, pin.sha256) for pin in pins):
        raise PinsError(
            f"{path}: a pinned download has a layout this tool can't rewrite. Write each one as its own table, "
            'with `url = "https://..."` and a lower-case 64-digit `sha256 = "..."` on separate lines.'
        )
    return pins


def rewrite(text: str, replacements: dict[int, tuple[str, str]]) -> str:
    """``text`` with the sha256 on each line (0-based index) changed from the old digest to the new one."""
    lines = text.splitlines(keepends=True)
    for index, (old, new) in replacements.items():
        if lines[index].count(old) != 1:
            raise PinsError(f"line {index + 1} no longer holds the digest {old}")
        lines[index] = lines[index].replace(old, new)
    return "".join(lines)
