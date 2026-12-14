# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``python -m pins check|refresh``: compare each pinned download's sha256 with its bytes, or rewrite it.

``--since REF`` limits the work to the pins whose url and sha256 pair isn't in the file at REF, which is a pin that
Renovate or a person just changed. Without it every pin is downloaded, as the nightly run does, so an upstream that
changed a file under its URL shows up too.
"""

from __future__ import annotations

import argparse
import subprocess
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

from .download import sha256_of_url
from .entries import Pin, PinsError, find_pin_files, read_pins, rewrite

REFRESH_HINT = "Run `just pins-refresh` to rewrite the stale hashes, then commit the result."

Digester = Callable[[str], str]


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=False, timeout=60
    )


def _pairs_at(root: Path, path: Path, since: str) -> set[tuple[str, str]]:
    """The (url, sha256) pairs of ``path`` at ``since``; none when the file didn't exist there."""
    spec = f"{since}:{path.relative_to(root).as_posix()}"
    if _git(root, "cat-file", "-e", spec).returncode != 0:
        return set()
    shown = _git(root, "show", spec)
    if shown.returncode != 0:
        raise PinsError(f"git show {spec} failed: {shown.stderr.strip()}")
    return {(pin.url, pin.sha256) for pin in read_pins(path, shown.stdout)}


def collect(root: Path, since: str | None) -> list[Pin]:
    if since is not None and _git(root, "rev-parse", "--verify", f"{since}^{{commit}}").returncode != 0:
        raise PinsError(f"--since {since}: not a commit in {root}")
    pins: list[Pin] = []
    for path in find_pin_files(root):
        found = read_pins(path, path.read_text(encoding="utf-8"))
        if since is not None:
            old = _pairs_at(root, path, since)
            found = [pin for pin in found if (pin.url, pin.sha256) not in old]
        pins.extend(found)
    return pins


def measure(pins: list[Pin], digest: Digester) -> list[tuple[Pin, str]]:
    """Each pin with the sha256 of its download. One download per URL."""
    by_url: dict[str, str] = {}
    for pin in pins:
        if pin.url not in by_url:
            by_url[pin.url] = digest(pin.url)
    return [(pin, by_url[pin.url]) for pin in pins]


def check(root: Path, since: str | None, digest: Digester = sha256_of_url) -> int:
    measured = measure(collect(root, since), digest)
    stale = [(pin, actual) for pin, actual in measured if actual != pin.sha256]
    for pin, actual in stale:
        print(
            f"stale: {pin.where}: {pin.url} is pinned to sha256 {pin.sha256}, but the download hashes to {actual}"
        )
    if stale:
        print(
            f"pins-check: {len(stale)} of {len(measured)} pinned downloads have a stale sha256. {REFRESH_HINT}"
        )
        return 1
    print(f"pins-check: {len(measured)} pinned downloads match their sha256")
    return 0


def refresh(root: Path, since: str | None, digest: Digester = sha256_of_url) -> int:
    measured = measure(collect(root, since), digest)  # a failed download raises before anything is written
    edits: dict[Path, dict[int, tuple[str, str]]] = defaultdict(dict)
    for pin, actual in measured:
        if actual != pin.sha256:
            edits[pin.path][pin.line] = (pin.sha256, actual)
            print(f"rewrote: {pin.where}: {pin.url}: sha256 {pin.sha256} -> {actual}")
    for path, replacements in edits.items():
        path.write_bytes(rewrite(path.read_bytes().decode("utf-8"), replacements).encode("utf-8"))
    print(f"pins-refresh: {len(measured)} pinned downloads, {sum(len(r) for r in edits.values())} rewritten")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pins", description=__doc__)
    parser.add_argument("command", choices=["check", "refresh"])
    parser.add_argument(
        "--root", type=Path, default=Path.cwd(), help="the repo root (default: the working directory)"
    )
    parser.add_argument("--since", help="only the pins that differ from the files at this git ref")
    args = parser.parse_args(argv)
    try:
        run = check if args.command == "check" else refresh
        return run(args.root.resolve(), args.since or None)
    except PinsError as exc:
        print(f"pins {args.command}: {exc}")
        return 1
