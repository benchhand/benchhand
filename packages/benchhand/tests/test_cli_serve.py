# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand serve [--project DIR] [--open] [--port N]`` as a process (spec 009, FR-003; bead bhn-dvcjf.10).

Each test runs the production entry, ``benchhand.cli.main``, as the console script calls it, on a copy of
``tests/fixtures/lamp-fdm`` that an open recorded, and talks to it over HTTP on loopback; the default run blocks
sockets, so the module opts in. The kept builds themselves are served by the core host's tests
(``benchhand-core/tests/preview``)."""

from __future__ import annotations

import http.client
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pygit2
import pytest
from benchhand_core.project.open import Opened, open_project
from test_server_stdio import LAMP_FDM, WAIT_S

pytestmark = pytest.mark.enable_socket

ENTRY = "import sys; from benchhand.cli import main; main(['serve', *sys.argv[1:]])"
"""``benchhand serve``'s production entry, ``main``, as the console script of the wheel calls it."""
URL = re.compile(r"^http://127\.0\.0\.1:([0-9]+)/$")


@dataclass
class Run:
    process: subprocess.Popen[str]
    url: str
    port: int

    def get(self, path: str) -> tuple[int, bytes]:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=WAIT_S)
        try:
            connection.request("GET", path)
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def interrupt(self) -> tuple[int, str, str]:
        """Ctrl-C: SIGINT, then the exit code and the rest of stdout and stderr."""
        self.process.send_signal(signal.SIGINT)
        out, err = self.process.communicate(timeout=WAIT_S)
        return self.process.returncode, out, err


def _environ(tmp_path: Path) -> dict[str, str]:
    environ = {
        "BENCHHAND_STATE_DIR": str(tmp_path / "state"),
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(tmp_path / "home"),
        "XDG_CONFIG_HOME": str(tmp_path / "xdg"),
    }
    if "PYTHONPATH" in os.environ:  # the process runs the code this test imports
        environ["PYTHONPATH"] = os.environ["PYTHONPATH"]
    return environ


def _lamp(tmp_path: Path, *, opened: bool = True) -> Path:
    lamp = tmp_path / "lamp-fdm"
    shutil.copytree(LAMP_FDM, lamp, ignore=shutil.ignore_patterns("__pycache__"))
    if opened:
        assert isinstance(open_project(lamp, init=True), Opened)
    return lamp.resolve()


def _popen(arguments: list[str], environ: dict[str, str]) -> subprocess.Popen[str]:
    return subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", ENTRY, *arguments],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=environ,
    )


@pytest.fixture
def runs() -> Iterator[list[subprocess.Popen[str]]]:
    """Each process a test starts, killed at the test's end if it is still running."""
    started: list[subprocess.Popen[str]] = []
    yield started
    for process in started:
        if process.poll() is None:
            process.kill()
        process.communicate()


def _serving(arguments: list[str], environ: dict[str, str], runs: list[subprocess.Popen[str]]) -> Run:
    """A started ``serve``: its process, once its first line of stdout, the URL, is read."""
    process = _popen(arguments, environ)
    runs.append(process)
    assert process.stdout is not None
    line = process.stdout.readline().rstrip("\n")
    found = URL.match(line)
    assert found is not None, (
        line,
        process.stderr.read() if process.poll() is not None and process.stderr else "",
    )
    return Run(process, line, int(found.group(1)))


def _project_of(case: str, tmp_path: Path) -> Path:
    """The folder a refusal case runs ``serve`` on."""
    if case == "no project":
        folder = tmp_path / "empty"
        folder.mkdir()
        return folder
    if case == "no project id":
        return _lamp(tmp_path, opened=False)
    lamp = _lamp(tmp_path)
    if case != "not opened":
        return lamp
    copy = tmp_path / "copy"
    shutil.copytree(lamp, copy, ignore=shutil.ignore_patterns(".git", ".benchhand"))
    pygit2.init_repository(str(copy))
    return copy.resolve()


def _until_exists(path: Path) -> None:
    """Wait for ``path``, which the browser a ``serve --open`` launches makes on its own thread, for at most
    :data:`WAIT_S`. ``serve`` stops waiting for the launcher it started after a wait of its own, so a test that stops
    ``serve`` before the browser has run can't tell a slow launch from none; the caller's assertion then names what is
    missing."""
    deadline = time.monotonic() + WAIT_S
    while not path.exists() and time.monotonic() < deadline:
        time.sleep(0.05)


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
    return port


def test_serve_prints_its_url_serves_the_companion_and_the_builds_index_and_exits_0_on_ctrl_c(
    tmp_path: Path, runs: list[subprocess.Popen[str]]
) -> None:
    """On a project an open recorded, with no saved version: the URL on stdout, ``/`` is the companion page, the
    builds index at ``/builds`` lists none, any other path is 404, and Ctrl-C ends it with exit 0 and no traceback."""
    lamp = _lamp(tmp_path)
    run = _serving(["--project", str(lamp)], _environ(tmp_path), runs)

    front = run.get("/")
    index = run.get("/builds")
    other = run.get("/v/0.1.0/viewer/index.html")
    code, out, err = run.interrupt()

    assert front[0] == 200 and b"benchhand \xc2\xb7 companion" in front[1]
    assert index[0] == 200 and b"No saved version yet." in index[1]
    assert other[0] == 404
    assert (code, out) == (0, "")
    assert "Traceback" not in err and "Aborted" not in err


def test_serve_listens_on_the_port_given_and_opens_the_browser_with_open(
    tmp_path: Path, runs: list[subprocess.Popen[str]]
) -> None:
    """``--port N`` binds that port on 127.0.0.1; ``--open`` opens the URL in the browser that ``BROWSER`` names.

    ``serve`` launches the browser on a thread of its own and, once stopped, waits only a bounded time for it, so the
    test stops ``serve`` after the browser has written the URL it was given: a host that was slow to run the launcher
    is no failure of ``--open`` (bead bhn-8jsyl)."""
    lamp = _lamp(tmp_path)
    opened = tmp_path / "opened.txt"
    browser = tmp_path / "browser.sh"
    browser.write_text(f'#!/usr/bin/env bash\nprintf "%s" "$1" > {opened}\n')
    browser.chmod(0o755)
    environ = {**_environ(tmp_path), "BROWSER": str(browser)}
    port = _free_port()

    run = _serving(["--project", str(lamp), "--port", str(port), "--open"], environ, runs)
    status = run.get("/")[0]
    _until_exists(opened)
    code, _, err = run.interrupt()

    assert (run.url, status, code) == (f"http://127.0.0.1:{port}/", 200, 0)
    assert opened.exists(), err
    assert opened.read_text() == run.url


@pytest.mark.parametrize(
    ("case", "code", "last"),
    [
        ("not opened", "project.not_opened", "refused: "),
        ("no project id", "project.not_found", "refused: "),
        ("port taken", "cli.port_unavailable", "  fix: give another port"),
        ("no project", "cli.project_required", "refused: "),
    ],
)
def test_serve_refuses_with_the_finding_and_exits_1(
    case: str, code: str, last: str, tmp_path: Path, runs: list[subprocess.Popen[str]]
) -> None:
    """A copy of an opened project in another repository, which no open recorded there, is refused with the open's
    finding and the ``project.open`` call that goes on; a ``benchhand.toml`` with no project id gives the open's
    ``project.not_found`` and its call; a port another socket holds gives ``cli.port_unavailable`` and its fix; a
    folder with no ``benchhand.toml`` gives ``cli.project_required``. Each prints its finding on stdout and no URL,
    and exits 1."""
    project = _project_of(case, tmp_path)
    with socket.socket() as holder:
        holder.bind(("127.0.0.1", 0))
        holder.listen()
        arguments = ["--project", str(project), "--port", str(holder.getsockname()[1])]
        process = _popen(arguments if case == "port taken" else arguments[:2], _environ(tmp_path))
        runs.append(process)
        out, _ = process.communicate(timeout=WAIT_S)

    assert process.returncode == 1
    assert out.splitlines()[0].startswith(f"error {code}")
    assert out.splitlines()[-1].startswith(last)
    assert "http://" not in out


def test_serve_opens_the_browser_only_while_it_serves_so_a_browser_that_waits_loads_the_page(
    tmp_path: Path, runs: list[subprocess.Popen[str]]
) -> None:
    """``--open`` with a browser that fetches the URL before it exits, as a launcher that waits for its browser
    does: the browser gets the companion page, and Ctrl-C then ends the host with exit 0 (PR #1407 review r1, P1)."""
    lamp = _lamp(tmp_path)
    fetched = tmp_path / "fetched.html"
    browser = tmp_path / "browser.py"
    browser.write_text(
        f"#!{sys.executable}\nimport sys, urllib.request\n"
        f"data = urllib.request.urlopen(sys.argv[1], timeout={WAIT_S}).read()\n"
        f"open({str(fetched)!r}, 'wb').write(data)\n"
    )
    browser.chmod(0o755)
    environ = {**_environ(tmp_path), "BROWSER": str(browser)}

    run = _serving(["--project", str(lamp), "--open"], environ, runs)
    _until_exists(fetched)
    status = run.get("/")[0]
    code, _, err = run.interrupt()

    assert fetched.exists(), err
    assert b"benchhand \xc2\xb7 companion" in fetched.read_bytes()
    assert (status, code) == (200, 0)


def test_serve_refuses_a_project_benchhand_toml_that_isn_t_toml_with_the_open_s_finding_and_exits_1(
    tmp_path: Path, runs: list[subprocess.Popen[str]]
) -> None:
    """A project whose ``benchhand.toml`` isn't valid TOML is the open's refusal, ``settings.parse_error``, exit 1, as
    FR-003 says of a project that doesn't open, not the edge's exit 2; nothing says the settings take their
    defaults. A user's file that isn't TOML is still the edge's refusal, exit 2."""
    lamp = _lamp(tmp_path)
    settings = lamp / "benchhand.toml"
    settings.write_text(settings.read_text() + "\n[[[ broken\n")

    project = _popen(["--project", str(lamp)], _environ(tmp_path))
    runs.append(project)
    out, err = project.communicate(timeout=WAIT_S)
    settings.write_text(settings.read_text().replace("\n[[[ broken\n", ""))
    user = tmp_path / "xdg" / "benchhand" / "benchhand.toml"
    user.parent.mkdir(parents=True)
    user.write_text("[[[ broken\n")
    by_user = _popen(["--project", str(lamp)], _environ(tmp_path))
    runs.append(by_user)
    user_out, user_err = by_user.communicate(timeout=WAIT_S)

    assert project.returncode == 1, (out, err)
    assert out.splitlines()[0].startswith("error settings.parse_error benchhand.toml")
    assert "takes its default" not in err and "http://" not in out
    assert by_user.returncode == 2, (user_out, user_err)
    assert "settings.parse_error" in user_err


def test_ctrl_c_ends_every_event_stream_and_serve_exits_0(
    tmp_path: Path, runs: list[subprocess.Popen[str]]
) -> None:
    """Two open ``/api/events`` streams: SIGINT ends both, each reaching its end, and the process exits 0 (bead
    bhn-bn3w.9.3)."""
    run = _serving(["--project", str(_lamp(tmp_path))], _environ(tmp_path), runs)
    streams = []
    for _ in range(2):
        connection = http.client.HTTPConnection("127.0.0.1", run.port, timeout=WAIT_S)
        connection.request("GET", "/api/events")
        response = connection.getresponse()
        assert (response.status, response.getheader("content-type")) == (200, "text/event-stream")
        assert response.readline() == b": benchhand serve events\n"
        streams.append(response)

    code, out, err = run.interrupt()

    assert [response.read() for response in streams] == [b"\n", b"\n"]
    assert (code, out) == (0, "")
    assert "Traceback" not in err
