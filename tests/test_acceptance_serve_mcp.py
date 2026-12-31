# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""`serve.start` from installed wheels (design-v8.8-m6 §M6.1, serve from MCP; bead bhn-bn3w.9.4).

The wheels are installed into a fresh venv and its `benchhand mcp --project <copy of lamp-fdm>` is started by the
scripted stdio client of tests/_rc_mcp.py. `serve.start` gives a URL on 127.0.0.1 whose read API answers; a second
`serve.start` gives the same URL and starts nothing; `serve.status` reports it; after `serve.stop` it reports none
running and the URL no longer answers. Then `benchhand mcp --serve` serves the project at once, and ending the
client's input ends the server and its serve. The release gate runs it as `pytest -m wheel`, and as rc.12's
acceptance, `pytest -m rc12`."""

from __future__ import annotations

import http.client
import shutil
from pathlib import Path

import pytest
from _rc_mcp import Served, open_or_init
from _rc_wheels import ROOT, UV, install_wheels

LAMP_FDM = ROOT / "tests" / "fixtures" / "lamp-fdm"
WAIT_S = 60.0

pytestmark = [
    pytest.mark.wheel,
    pytest.mark.rc12,
    pytest.mark.enable_socket,
    pytest.mark.skipif(UV is None, reason="needs uv"),
]


def _answers(url: str) -> int | None:
    """The status of `GET /api/project` at `url`, None when nothing listens there."""
    assert url.startswith("http://127.0.0.1:"), url
    connection = http.client.HTTPConnection(
        "127.0.0.1", int(url.rstrip("/").rsplit(":", 1)[1]), timeout=WAIT_S
    )
    try:
        connection.request("GET", "/api/project")
        return connection.getresponse().status
    except ConnectionRefusedError:
        return None
    finally:
        connection.close()


def _page(url: str, path: str) -> tuple[int, dict[str, str], bytes]:
    """The status, headers and body of `GET path` at `url`: the companion page and its script, from the wheel."""
    connection = http.client.HTTPConnection(
        "127.0.0.1", int(url.rstrip("/").rsplit(":", 1)[1]), timeout=WAIT_S
    )
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        return response.status, {k.lower(): v for k, v in response.getheaders()}, response.read()
    finally:
        connection.close()


def _payload(served: Served, tool: str) -> dict[str, object]:
    envelope = served.call(tool, {})
    assert envelope["status"] == "ok", envelope
    return envelope["payload"]


def test_serve_start_from_installed_wheels_gives_a_url_that_answers_until_serve_stop(tmp_path: Path) -> None:
    """PR-justified: none; it builds and installs every wheel, so it runs with the `wheel` tests, outside PRs."""
    venv = install_wheels(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    project = tmp_path / "lamp-fdm"
    shutil.copytree(LAMP_FDM, project)
    project = project.resolve()
    program = str(venv / "bin" / "benchhand")

    served = Served(venv, tmp_path, home, command=[program, "mcp", "--project", str(project)])
    try:
        assert open_or_init(served, project)["status"] == "ok"
        first = _payload(served, "serve.start")
        answered = _answers(str(first["url"]))
        front = _page(str(first["url"]), "/")
        script = _page(str(first["url"]), "/app.js")
        builds = _page(str(first["url"]), "/builds")
        outside = _page(str(first["url"]), "/%2e%2e/%2e%2e/etc/passwd")
        second = _payload(served, "serve.start")
        status = _payload(served, "serve.status")
        stopped = _payload(served, "serve.stop")
        after = _payload(served, "serve.status")
        gone = _answers(str(first["url"]))
        served.close()
    finally:
        served.kill()

    assert (first["started"], answered) == (True, 200)
    # The wheel carries the companion page: `/` is it, with the policy that allows its own origin only, the script it
    # loads is served, the builds index moved to `/builds`, and a path outside its files is 404.
    assert front[0] == 200 and b"benchhand \xc2\xb7 companion" in front[2]
    assert (
        "default-src 'none'" in front[1]["content-security-policy"]
        and "'unsafe" not in front[1]["content-security-policy"]
    )
    assert (
        script[0] == 200
        and script[1]["content-type"].startswith("text/javascript")
        and len(script[2]) > 100_000
    )
    assert builds[0] == 200 and b"companion" not in builds[2]
    assert outside[0] == 404
    assert second == {"url": first["url"], "started": False}
    assert status == {"running": True, "url": first["url"]}
    assert (stopped, after, gone) == ({"stopped": True}, {"running": False, "url": None}, None)

    alongside = Served(venv, tmp_path, home, command=[program, "mcp", "--project", str(project), "--serve"])
    try:
        url = str(_payload(alongside, "serve.status")["url"])
        beside = _answers(url)
        alongside.close()
    finally:
        alongside.kill()

    assert beside == 200
    assert _answers(url) is None
