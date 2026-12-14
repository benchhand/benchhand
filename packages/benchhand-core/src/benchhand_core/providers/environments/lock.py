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

from benchhand_core.providers.environments.key import ResolvedDistribution

DEFAULT_SOURCE = "default-index"
"""The source of a distribution when the lock names no index: the index uv is configured with."""

_NAME = r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"
_PIN = re.compile(
    rf"^(?P<name>{_NAME})(?:\[[^\]]*\])?\s*==\s*(?P<version>[^\s;]+)\s*(?:;\s*(?P<marker>.*))?$"
)
_DIRECT = re.compile(rf"^(?P<name>{_NAME})(?:\[[^\]]*\])?\s*@\s*(?P<url>[^\s;]+)\s*(?:;\s*(?P<marker>.*))?$")
_HASH = re.compile(r"^--hash=sha256:([0-9a-f]{64})$")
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
    lines: list[str] = []
    pending = ""
    for physical in text.splitlines():
        stripped = re.sub(r"(^|\s)#.*$", "", physical).strip()
        if stripped.endswith("\\"):
            pending += stripped[:-1] + " "
            continue
        joined = (pending + stripped).strip()
        pending = ""
        if joined:
            lines.append(joined)
    if pending.strip():
        lines.append(pending.strip())
    return lines


def _split_option(line: str) -> tuple[str, str]:
    if "=" in line.split()[0]:
        option, _, value = line.partition("=")
        return option, value.strip()
    option, _, value = line.partition(" ")
    return option, value.strip()


def _source_of(options: dict[str, list[str]]) -> str:
    if not options["index"] and not options["extra"] and not options["links"]:
        return DEFAULT_SOURCE
    index = options["index"][-1] if options["index"] else DEFAULT_SOURCE
    return " ".join(
        [index, *sorted(options["extra"]), *sorted(f"find-links:{path}" for path in options["links"])]
    )


def _requirement(line: str) -> tuple[str, str, str, str, list[str]]:
    head, flag, tail = line.partition("--hash=")
    tokens = (flag + tail).split()
    hashes: list[str] = []
    for token in tokens:
        found = _HASH.match(token)
        if not found:
            raise ResolvedSetError(f"a lock line has an option that isn't a sha256 hash: {token[:40]}")
        hashes.append(found.group(1))
    head = head.strip()
    pin, direct = _PIN.match(head), _DIRECT.match(head)
    if pin:
        return _normalise(pin["name"]), pin["version"], "", (pin["marker"] or "").strip(), hashes
    if direct:
        return _normalise(direct["name"]), "", direct["url"], (direct["marker"] or "").strip(), hashes
    raise ResolvedSetError(f"a lock line isn't an exact pin or a direct URL: {head[:60]}")


def parse_resolved_set(text: str, default_source: str = DEFAULT_SOURCE) -> tuple[ResolvedDistribution, ...]:
    """The resolved set a lock holds, sorted by name. ``default_source`` names the index uv is configured with, for
    a lock that names none. Refuses a distribution without a sha256, a pin that isn't exact, an include, and a
    repeated distribution."""
    options: dict[str, list[str]] = {"index": [], "extra": [], "links": []}
    entries: list[tuple[str, str, str, str, list[str]]] = []
    for line in _logical_lines(text):
        if line.startswith("-"):
            option, value = _split_option(line)
            if option not in _INDEX_OPTIONS or not value:
                raise ResolvedSetError(f"a lock line has an option the key can't cover: {option[:40]}")
            options[_INDEX_OPTIONS[option]].append(value)
            continue
        entries.append(_requirement(line))
    source = _source_of(options)
    if source == DEFAULT_SOURCE:
        source = default_source
    resolved: dict[tuple[str, str], ResolvedDistribution] = {}
    for name, version, url, marker, hashes in entries:
        if not hashes:
            raise ResolvedSetError(f"the lock pins {name} without a sha256 hash")
        if (name, marker) in resolved:
            raise ResolvedSetError(f"the lock names {name} twice")
        resolved[(name, marker)] = ResolvedDistribution(
            name, version, tuple(sorted(set(hashes))), url or source, marker
        )
    return tuple(resolved[key] for key in sorted(resolved))


def lock_missing_for_builtin(manifest: ProviderManifest) -> bool:
    """True for a `uv` manifest without a lock. Every built-in `uv` provider must ship one (FR-034); a third-party
    provider may go without, so this is the CI check over the built-in manifests only."""
    environment = manifest.environment
    return environment.kind == "uv" and environment.lock is None
