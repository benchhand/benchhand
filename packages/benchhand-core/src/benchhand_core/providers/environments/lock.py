# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The resolved set from a lock, and the lock rule for built-in providers (spec 010, FR-030, FR-034).

A lock is the output of `uv pip compile --generate-hashes`: one exact pin per distribution, each with the sha256 of
its wheels, with an optional index header. A line the key can't cover is refused, so that no input to the install
goes unkeyed. Whether the bytes match the manifest's `lock.sha256` is the builder policy's check (FR-076).
"""

from __future__ import annotations

import re

from benchhand_contracts import ProviderManifest

from benchhand_core.providers.environments.key import (
    DirectSource,
    IndexSource,
    ResolvedDistribution,
    Source,
)
from benchhand_core.providers.environments.pep508 import MarkerError, check_marker

_NAME = r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"
_EXTRAS = r"(?:\s*\[[^\]]*\])?"
_VERSION = (
    r"(?:[0-9]+!)?[0-9]+(?:\.[0-9]+)*(?:(?:a|b|rc)[0-9]+)?(?:\.post[0-9]+)?(?:\.dev[0-9]+)?"
    r"(?:\+[a-z0-9]+(?:\.[a-z0-9]+)*)?"
)
"""A normalised PEP 440 version, as uv writes one: no wildcard, no range."""
_PIN = re.compile(rf"^(?P<name>{_NAME}){_EXTRAS}\s*==\s*(?P<version>{_VERSION})$")
_DIRECT = re.compile(rf"^(?P<name>{_NAME}){_EXTRAS}\s*@\s*(?P<url>\S+)$")
_HASH = re.compile(r"^--hash=sha256:([0-9a-f]{64})$")
_OPTIONS = re.compile(r"\s--")
"""Where a requirement's options start: ``--`` after whitespace, the token boundary uv writes."""
_INDEX_OPTIONS = {
    "--index-url": "index",
    "-i": "index",
    "--extra-index-url": "extra",
    "--find-links": "links",
    "-f": "links",
}


class ResolvedSetError(ValueError):
    """A lock that can't be turned into a resolved set. The message names the problem, never the file's content."""


def _normalise(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _logical_lines(text: str) -> list[str]:
    """The lock's lines with comments gone and each continued line joined. A continuation must go on to a line
    that holds more: one that ends the lock or meets a blank or comment-only line is refused, not cut short."""
    lines: list[str] = []
    pending: str | None = None
    for physical in text.splitlines():
        stripped = re.sub(r"(^|\s)#.*$", "", physical).strip()
        if pending is not None and not stripped:
            raise ResolvedSetError("a lock line continues into a blank or comment-only line")
        if stripped.endswith("\\"):
            pending = (pending or "") + stripped[:-1] + " "
            continue
        joined = ((pending or "") + stripped).strip()
        pending = None
        if joined:
            lines.append(joined)
    if pending is not None:
        raise ResolvedSetError("the lock ends inside a continued line")
    return lines


def _split_option(line: str) -> tuple[str, str]:
    first = line.split()[0]
    if "=" in first:
        option, _, value = line.partition("=")
    else:
        option, _, value = line.partition(" ")
    value = value.strip()
    if option not in _INDEX_OPTIONS or not value or len(value.split()) != 1:
        raise ResolvedSetError(f"a lock line has an option the key can't cover: {option[:40]}")
    return option, value


def _hashes(options: str) -> list[str]:
    hashes: list[str] = []
    for token in options.split():
        found = _HASH.match(token)
        if not found:
            raise ResolvedSetError(f"a lock line has an option that isn't a sha256 hash: {token[:40]}")
        hashes.append(found.group(1))
    return hashes


def _marker(requirement: str) -> tuple[str, str]:
    """The requirement before its ``;`` and the marker after it, checked; '' when there is no ``;``."""
    head, semicolon, marker = requirement.partition(";")
    if not semicolon:
        return head.strip(), ""
    marker = marker.strip()
    try:
        check_marker(marker)
    except MarkerError as error:
        raise ResolvedSetError(f"a lock line has a marker the key can't cover: {error}") from None
    return head.strip(), marker


_Entry = tuple[str, str, str, str, list[str]]


def _requirement(line: str) -> _Entry:
    boundary = _OPTIONS.search(line)
    head = line[: boundary.start()] if boundary else line
    if "--hash" in head:
        raise ResolvedSetError("a lock line has --hash with no space before it")
    hashes = _hashes(line[boundary.start() :] if boundary else "")
    head, marker = _marker(head)
    pin, direct = _PIN.match(head), _DIRECT.match(head)
    if pin:
        return _normalise(pin["name"]), pin["version"], "", marker, hashes
    if direct:
        return _normalise(direct["name"]), "", direct["url"], marker, hashes
    raise ResolvedSetError(f"a lock line isn't an exact pin or a direct URL: {head[:60]}")


def _index_source(options: dict[str, list[str]], default_index: str) -> IndexSource:
    """The source of every pinned distribution: the lock's one ``--index-url``, else ``default_index``, with the
    extra indexes and find-links in the lock's order."""
    if len(options["index"]) > 1:
        raise ResolvedSetError("the lock names --index-url more than once")
    effective = options["index"][0] if options["index"] else default_index
    if not effective:
        raise ResolvedSetError("the lock names no index and no configured default index was given")
    return IndexSource(effective, tuple(options["extra"]), tuple(options["links"]))


def parse_resolved_set(text: str, *, default_index: str) -> tuple[ResolvedDistribution, ...]:
    """The resolved set a lock holds, sorted by name. ``default_index`` is the index uv is configured with, the
    effective default for a lock without ``--index-url``. Refuses a distribution without a sha256, a pin that isn't
    an exact ``==`` version, a malformed marker, an include, an unfinished line and a repeated distribution."""
    options: dict[str, list[str]] = {"index": [], "extra": [], "links": []}
    entries: list[_Entry] = []
    for line in _logical_lines(text):
        if line.startswith("-"):
            option, value = _split_option(line)
            options[_INDEX_OPTIONS[option]].append(value)
            continue
        entries.append(_requirement(line))
    source = _index_source(options, default_index)
    resolved: dict[tuple[str, str], ResolvedDistribution] = {}
    for name, version, url, marker, hashes in entries:
        if not hashes:
            raise ResolvedSetError(f"the lock pins {name} without a sha256 hash")
        if (name, marker) in resolved:
            raise ResolvedSetError(f"the lock names {name} twice")
        origin: Source = DirectSource(url) if url else source
        resolved[(name, marker)] = ResolvedDistribution(
            name, version, tuple(sorted(set(hashes))), origin, marker
        )
    return tuple(resolved[key] for key in sorted(resolved))


def lock_missing_for_builtin(manifest: ProviderManifest) -> bool:
    """True for a `uv` manifest without a lock. Every built-in `uv` provider must ship one (FR-034); a third-party
    provider may go without, so this is the CI check over the built-in manifests only."""
    environment = manifest.environment
    return environment.kind == "uv" and environment.lock is None
