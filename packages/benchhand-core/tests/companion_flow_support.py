# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The lamp's flow for the companion page, as the host serves it, and the command that refreshes its fixture.

``ui/companion/scripts/lamp-flow.json`` is the real ``GET /api/flow`` of a lamp-fdm copy at ``specify`` whose
requirements.toml is emptied. ``test_companion_fixtures.py`` compares it with a fresh capture; ``task companion-flow``
(``python -m companion_flow_support``) rewrites it from one, and ``fixtures/lamp/api/flow.json`` with it, and
``tests/flow-met.json`` with the same capture at ``specify`` with the requirements as they are (its
conditions pass, with no reason): nothing else is written, each file is replaced atomically, and the scratch
project's git is isolated from the caller's."""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import subprocess
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from benchhand_core.preview.host import LOOPBACK, PreviewHost, start
from benchhand_core.project.system_git import CONFIG_PREFIX, REPOSITORY_OVERRIDES
from project.save_support import world
from repo_support import CHECKOUT

REGENERATE = "task companion-flow"
SOURCE = CHECKOUT / "ui" / "companion" / "scripts" / "lamp-flow.json"
FIXTURE = CHECKOUT / "ui" / "companion" / "fixtures" / "lamp" / "api" / "flow.json"
MET = CHECKOUT / "ui" / "companion" / "tests" / "flow-met.json"
MAX_BODY = 1_000_000
"""The most bytes of the flow body read; the real one is about 4 KB."""
FORMAT_TIMEOUT = 120
"""Seconds the formatter gets."""
UI = CHECKOUT / "ui"
BIOME = UI / "node_modules" / ".bin" / "biome"
"""The formatter ``pnpm install`` in ``ui/`` puts there. It is run directly: ``pnpm exec`` installs what is missing and
writes its progress to stdout, which would end up in the flow file."""


@contextlib.contextmanager
def isolated_git() -> Iterator[None]:
    """Git as the scratch project runs it: no variable that points at another repository (the repository's own
    override list), no inherited ``GIT_CONFIG*``, no user or system configuration, no hooks. A caller's ``GIT_INDEX_FILE`` never reaches the scratch ``git add``. The environment is restored."""
    before = dict(os.environ)
    for name in list(os.environ):
        if name in REPOSITORY_OVERRIDES or name.startswith(CONFIG_PREFIX):
            del os.environ[name]
    settings = (("core.hooksPath", os.devnull), ("maintenance.auto", "false"), ("gc.auto", "0"))
    os.environ.update(
        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_COUNT=str(len(settings))
    )
    for index, (key, value) in enumerate(settings):
        os.environ[f"GIT_CONFIG_KEY_{index}"] = key
        os.environ[f"GIT_CONFIG_VALUE_{index}"] = value
    try:
        yield
    finally:
        os.environ.clear()
        os.environ.update(before)


def capture_lamp_flow(tmp_path: Path, *, emptied: bool = True) -> tuple[int, Any]:
    """The status and decoded body of ``GET /api/flow`` on a lamp-fdm copy under ``tmp_path`` at ``specify``, with
    its requirements emptied unless ``emptied`` is false (then both conditions out of ``specify`` pass, with no
    reason)."""
    project = world(tmp_path, lamp=True)
    if emptied:
        (project.folder / "requirements.toml").write_bytes(b"")
    with (project.folder / "benchhand.toml").open("a", encoding="utf-8") as settings:
        settings.write('\n[flow]\nstage = "specify"\n')
    host = start(project.folder)
    assert isinstance(host, PreviewHost), host
    thread = threading.Thread(target=host.serve, daemon=True)
    thread.start()
    try:
        connection = http.client.HTTPConnection(
            LOOPBACK, int(host.url.rsplit(":", 1)[1].rstrip("/")), timeout=30
        )
        connection.request("GET", "/api/flow")
        response = connection.getresponse()
        raw = response.read(MAX_BODY + 1)
        if len(raw) > MAX_BODY:
            raise SystemExit(f"GET /api/flow wrote more than {MAX_BODY} bytes")
        body = json.loads(raw)
        connection.close()
    finally:
        host.stop()
        thread.join(10)
    return response.status, body


def _replace(path: Path, text: str) -> None:
    """Write ``text`` beside ``path`` and move it over ``path``, so a kill leaves the old file or the new one."""
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False
    ) as staged:
        staged.write(text)
    try:
        Path(staged.name).replace(path)
    finally:
        Path(staged.name).unlink(missing_ok=True)


def _formatted(body: Any) -> str:
    """The source file's text: ``body`` indented and run through biome, with a final newline."""
    if not BIOME.is_file():
        raise SystemExit(f"no formatter at {BIOME}: run `pnpm install` in ui/")
    result = subprocess.run(
        [str(BIOME), "format", "--stdin-file-path=lamp-flow.json"],
        cwd=UI,
        input=json.dumps(body, indent=2, ensure_ascii=False) + "\n",
        capture_output=True,
        text=True,
        check=True,
        timeout=FORMAT_TIMEOUT,
    )
    return result.stdout


def refresh(source: Path = SOURCE, fixture: Path = FIXTURE, met: Path | None = None) -> None:
    """Capture the flow and replace ``source`` and ``fixture``, and ``met`` when it is given, and nothing else; the
    source is formatted first."""
    with tempfile.TemporaryDirectory() as scratch, isolated_git():
        status, body = capture_lamp_flow(Path(scratch))
    if met is not None:
        with tempfile.TemporaryDirectory() as scratch, isolated_git():
            met_status, met_body = capture_lamp_flow(Path(scratch), emptied=False)
        if met_status != 200:  # noqa: PLR2004
            raise SystemExit(f"GET /api/flow answered {met_status}; {met} is unchanged")
        met_text = _formatted(met_body)
        if not met.is_file() or met.read_text(encoding="utf-8") != met_text:
            _replace(met, met_text)
    if status != 200:  # noqa: PLR2004
        raise SystemExit(f"GET /api/flow answered {status}; {source} is unchanged")
    text = _formatted(body)
    fixture_text = json.dumps(body, indent=2, ensure_ascii=False) + "\n"
    if source.read_text(encoding="utf-8") != text:
        _replace(source, text)
    if fixture.read_text(encoding="utf-8") != fixture_text:
        _replace(fixture, fixture_text)


def main() -> None:
    """``task companion-flow``."""
    refresh(met=MET)


if __name__ == "__main__":
    main()
