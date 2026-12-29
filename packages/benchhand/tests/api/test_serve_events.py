# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A save and a build through ``benchhand mcp`` reach a client of ``benchhand serve``'s event stream in another
process (design-v8.8-m6 §M6.1 Events; bead bhn-bn3w.9.3).

``benchhand serve`` runs as its own process, the production entry as the console script calls it, on a copy of
lamp-fdm. ``benchhand mcp`` runs as ``test_server_build`` runs it, with its own job service and the fixture kernel
provider's process, and saves and builds the lamp. The client reads the stream over HTTP and waits for each event
the save and the build make. The test takes no time: pytest-timeout ends one whose event never comes, and a clock
would fail a loaded host that delivers every event in the end (bead bhn-5zvbq).

Over 1 s: a provider process builds the lamp, and the event source polls once a second."""

from __future__ import annotations

import http.client
import json
import subprocess
import threading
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
    _no_freecad,
    _ok,
    _save,
    _serve,
    served,
    world,
)

pytestmark = pytest.mark.enable_socket

SCHEMA = "https://benchhand.dev/contracts/serve/events.schema.json"


class Listener:
    """The event stream of ``serve`` on ``port``, read in a thread: each event's data in the order it came.

    A wait has no deadline of its own: pytest-timeout ends a test whose event never comes. A clock in the test would
    fail a loaded host that delivers every event in the end (bead bhn-5zvbq)."""

    def __init__(self, port: int) -> None:
        self.connection = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        self.connection.request("GET", "/api/events")
        self.response = self.connection.getresponse()
        assert self.response.status == 200  # noqa: PLR2004
        self.events: list[dict[str, Any]] = []
        self.ended = False
        self.came = threading.Condition()
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def _read(self) -> None:
        try:
            for raw in self.response:
                line = raw.decode()
                if line.startswith("data: "):
                    with self.came:
                        self.events.append(json.loads(line[6:]))
                        self.came.notify_all()
        except (OSError, ValueError, http.client.HTTPException):
            pass
        with self.came:
            self.ended = True
            self.came.notify_all()

    def when(self, kind: str, **fields: str) -> dict[str, Any]:
        """The first ``kind`` event with ``fields``, once it came."""

        def found() -> dict[str, Any] | None:
            return next(
                (
                    data
                    for data in self.events
                    if data["type"] == kind and all(data.get(key) == value for key, value in fields.items())
                ),
                None,
            )

        with self.came:
            self.came.wait_for(lambda: self.ended or found() is not None)
            event = found()
        assert event is not None, f"no {kind} {fields}: {self.events}"
        return event


def test_a_save_and_a_build_through_the_mcp_server_each_reach_a_serve_client_in_another_process(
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

    version = _save(server)
    saved = listener.when("version.saved", version=version)
    started = server.call("model.build", {"version": version})
    job = started["job"]["jobId"]
    queued = listener.when("build.queued", job=job)
    handle = _finished(server, job)
    attached = listener.when("build.attached", version=version)
    finished = listener.when("build.finished", job=job)
    code, _, err = serving.interrupt()

    assert handle["status"] == "succeeded", handle
    assert (saved["version"], queued["version"], attached["version"], finished["version"]) == (version,) * 4
    kinds = [data["type"] for data in listener.events]
    assert kinds.index("version.saved") < kinds.index("build.queued") < kinds.index("build.finished")
    assert (code, "Traceback" in err) == (0, False)
