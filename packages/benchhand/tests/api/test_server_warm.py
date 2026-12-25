# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``serve()`` starts spec 010's warm-up at the server's start, off the call path (spec 014, FR-003, FR-054, SC-004;
bead bhn-0w14k).

The warm-up is real: the real host, warmer and builder over a provider whose ``uv`` environment the test's stand-in
``uv`` holds open until the test releases it. The server runs on two pipes as in ``test_server_stdio``."""

from __future__ import annotations

import shutil
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import benchhand_core
import pytest
from benchhand.cli.edge import CONFIG_FILE, Edge, Host, build_edge
from benchhand.flags import file_provider
from test_server_stdio import INSTRUCTIONS, LAMP_FDM, WAIT_S, Client, v8_view

HELD_UV = """#!{python}
import os, sys, time
if sys.argv[1:] == ["--version"]:
    print("uv 0.9.7")
    sys.exit(0)
with open({started!r}, "a") as started:
    started.write("built\\n")
while not os.path.exists({released!r}):
    time.sleep(0.02)
sys.exit(1)
"""
"""A ``uv`` that reports its start, then holds the build until the release file exists, then fails it."""

PROVIDER = """name = "alpha"
version = "1.0.0"
kinds = ["solver"]
command = ["python", "provider.py"]

[protocol]
min = 1
max = 1

[[hooks]]
kind = "solver"
id = "solve"

[environment]
kind = "uv"
requires-python = ">=3.12"
dependencies = ["synthpkg"]

[needs]
freecad = false
chromium = false
network = false
"""


@dataclass
class Machine:
    """A lamp project, a user folder that lists the provider ``alpha``, and a ``uv`` that holds its build."""

    project: Path
    user: Path
    bin: Path
    started: Path
    released: Path

    def host(self, tmp_path: Path) -> Host:
        return Host(
            cwd=self.project,
            user_config_dir=self.user,
            home=tmp_path,
            package_dir=Path(benchhand_core.__file__).parent,
            flag_provider=file_provider,
            environ={"BENCHHAND_STATE_DIR": str(tmp_path / "state"), "PATH": str(self.bin)},
            uv=str(self.bin / "uv"),
        )

    def select(self, names: str) -> None:
        (self.user / CONFIG_FILE).write_text(
            f'[providers]\nmanifests = ["alpha/benchhand-provider.toml"]\nselect = [{names}]\n',
            encoding="utf-8",
        )

    def edge(self, tmp_path: Path) -> Edge:
        return build_edge(self.project, self.host(tmp_path), server=True)

    def wait_started(self) -> None:
        """Wait until the held build has started its ``uv``, so the warm-up is running."""
        deadline = time.monotonic() + WAIT_S
        while not self.started.exists():
            assert time.monotonic() < deadline, "the warm-up never started its build"
            time.sleep(0.01)


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Machine]:
    project = tmp_path / "lamp-fdm"
    shutil.copytree(LAMP_FDM, project)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    started, released = tmp_path / "started", tmp_path / "released"
    uv = bin_dir / "uv"
    uv.write_text(
        HELD_UV.format(python=sys.executable, started=str(started), released=str(released)), encoding="utf-8"
    )
    uv.chmod(0o755)
    user = tmp_path / "user-config"
    (user / "alpha").mkdir(parents=True)
    (user / "alpha" / "benchhand-provider.toml").write_text(PROVIDER, encoding="utf-8")
    monkeypatch.setenv("PATH", str(bin_dir))
    machine = Machine(project.resolve(), user, bin_dir, started, released)
    yield machine
    released.touch()  # never leave a held build behind


def alpha_warm_up(edge: Edge) -> str:
    """The warm-up state of the provider ``alpha``'s environment on the start host."""
    assert edge.providers is not None
    return next(
        each for each in edge.providers.inspect().providers if each.name == "alpha"
    ).environment.warm_up


def test_initialize_and_tools_list_answer_while_the_warm_up_is_held_open(
    machine: Machine, tmp_path: Path
) -> None:
    """FR-003, SC-004: the build of the selected provider's environment is running, held open, and the server
    has answered ``initialize`` and answers ``tools/list`` and a call that needs no provider."""
    machine.select('"alpha"')
    edge = machine.edge(tmp_path)
    client = Client(edge)  # a server that waited for the warm-up never answers this: the build is held
    try:
        machine.wait_started()
        listed = client.request("tools/list", {})["result"]["tools"]
        guide = client.call("flow.guide", {})

        assert client.initialized["result"]["instructions"] == INSTRUCTIONS
        assert sorted(tool["name"] for tool in listed) == v8_view()
        assert guide["status"] == "ok"
        assert alpha_warm_up(edge) == "running"
    finally:
        machine.released.touch()
        assert edge.providers is not None
        assert edge.providers.wait_warm(WAIT_S)
        assert client.end_input() == 0
    assert alpha_warm_up(edge) == "finished"


def test_a_provider_the_selection_leaves_out_is_never_warmed(machine: Machine, tmp_path: Path) -> None:
    """FR-054: an authorized provider that ``providers.select`` doesn't name causes no build."""
    machine.select("")
    edge = machine.edge(tmp_path)
    client = Client(edge)

    assert client.request("tools/list", {})["result"]["tools"]
    assert client.end_input() == 0
    assert not machine.started.exists()
