# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The lamp's flow for the companion page, as the host serves it, and the command that refreshes its fixture.

``ui/companion/scripts/lamp-flow.json`` is the real ``GET /api/flow`` of a lamp-fdm copy at ``specify`` whose
requirements.toml is emptied. ``test_companion_fixtures.py`` compares it with a fresh capture; ``task companion-flow``
(``python -m companion_flow_support``) rewrites it from one and regenerates ``fixtures/lamp/api/flow.json``."""

from __future__ import annotations

import http.client
import json
import tempfile
import threading
from pathlib import Path
from typing import Any

from benchhand_core.preview.host import LOOPBACK, PreviewHost, start
from project.save_support import world
from repo_support import CHECKOUT

REGENERATE = "task companion-flow"
SOURCE = CHECKOUT / "ui" / "companion" / "scripts" / "lamp-flow.json"


def capture_lamp_flow(tmp_path: Path) -> tuple[int, Any]:
    """The status and decoded body of ``GET /api/flow`` on a lamp-fdm copy under ``tmp_path`` at ``specify`` with
    its requirements emptied."""
    project = world(tmp_path, lamp=True)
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
        body = json.loads(response.read())
        connection.close()
    finally:
        host.stop()
        thread.join(10)
    return response.status, body


def main() -> None:
    """Write the captured body to ``lamp-flow.json``, two-space indented with a final newline."""
    with tempfile.TemporaryDirectory() as scratch:
        status, body = capture_lamp_flow(Path(scratch))
    if status != 200:  # noqa: PLR2004
        raise SystemExit(f"GET /api/flow answered {status}; {SOURCE} is unchanged")
    SOURCE.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
