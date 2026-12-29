# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A save and a build through ``benchhand mcp`` reach a client of ``benchhand serve``'s event stream in another
process (design-v8.8-m6 §M6.1 Events; bead bhn-bn3w.9.3).

``benchhand serve`` runs as its own process, the production entry as the console script calls it, on a copy of
lamp-fdm. ``benchhand mcp`` runs as ``test_server_build`` runs it, with its own job service and the fixture kernel
provider's process, and saves and builds the lamp. The client reads the stream over HTTP and times each event from
the call or the job's end that made it.

Over 1 s: a provider process builds the lamp, and the event source polls once a second."""

from __future__ import annotations

import http.client
import json
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from test_cli_serve import _environ, _serving, runs  # noqa: F401  (runs is a fixture)
from test_server_build import (  # noqa: F401  (_locked, served and world are fixtures)
    Served,
    World,
    _finished,
    _initialised,
    _locked,
    _ok,
    _save,
    _serve,
    served,
    world,
)

pytestmark = pytest.mark.enable_socket

WITHIN_S = 5.0
SCHEMA = "https://benchhand.dev/contracts/serve/events.schema.json"


class Listener:
    """The event stream of ``serve`` on ``port``, read in a thread: each event's data with the time it came."""

    def __init__(self, port: int) -> None:
        self.connection = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        self.connection.request("GET", "/api/events")
        self.response = self.connection.getresponse()
        assert self.response.status == 200  # noqa: PLR2004
        self.events: list[tuple[dict[str, Any], float]] = []
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def _read(self) -> None:
        try:
            for raw in self.response:
                line = raw.decode()
                if line.startswith("data: "):
                    self.events.append((json.loads(line[6:]), time.monotonic()))
        except (OSError, ValueError, http.client.HTTPException):
            return

    def when(self, kind: str, since: float) -> tuple[dict[str, Any], float]:
        """The first ``kind`` event, and the seconds from ``since`` to it, waiting up to twice the bound for it."""
        deadline = since + 2 * WITHIN_S
        while time.monotonic() < deadline:
            for data, at in self.events:
                if data["type"] == kind:
                    return data, at - since
            time.sleep(0.05)
        raise AssertionError(f"no {kind}: {[data for data, _ in self.events]}")


def test_a_save_and_a_build_through_the_mcp_server_each_reach_a_serve_client_in_another_process_within_5_s(
    world: World,  # noqa: F811 - the imported fixture
    served: list[Served],  # noqa: F811 - the imported fixture
    runs: list[subprocess.Popen[str]],  # noqa: F811 - the imported fixture
    _locked: None,  # noqa: PT019, F811 - the imported fixture: each fixture provider is launched in a built environment
    tmp_path: Path,
) -> None:
    _initialised(world, served)
    server = _serve(world, world.lamp, served)
    _ok(server.call("project.open", {}))
    serving = _serving(["--project", str(world.lamp)], _environ(tmp_path / "serve"), runs)
    listener = Listener(serving.port)

    saved_at = time.monotonic()
    version = _save(server)
    saved, saved_s = listener.when("version.saved", saved_at)
    asked_at = time.monotonic()
    started = server.call("model.build", {"version": version})
    job = started["job"]["jobId"]
    queued, queued_s = listener.when("build.queued", asked_at)
    handle = _finished(server, job)
    ended_at = time.monotonic()
    attached, attached_s = listener.when("build.attached", ended_at)
    code, _, err = serving.interrupt()

    assert handle["status"] == "succeeded", handle
    assert (saved["version"], queued["job"], attached["version"]) == (version, job, version)
    assert max(saved_s, queued_s, attached_s) < WITHIN_S, (saved_s, queued_s, attached_s)
    assert "build.finished" in [data["type"] for data, _ in listener.events]
    assert (code, "Traceback" in err) == (0, False)
