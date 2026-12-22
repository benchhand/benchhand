# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Wall-time benchmarks of a provider round trip: the reference provider (packages/benchhand-provider/examples/echo)
as a child process, spoken to over its standard streams with the provider protocol's framing. They measure
processes and pipes, so they run on the macro runners, not in simulation."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import IO, Any, cast

import pytest
from benchhand_provider import framing
from pytest_codspeed import BenchmarkFixture

ECHO = Path(__file__).resolve().parents[3] / "packages/benchhand-provider/examples/echo/provider.py"
CALLS = 50
ROUNDS = 10
LIMIT = 16 * 1024 * 1024


class Client:
    """The host's side of one provider process: framed JSON-RPC over its pipes."""

    def __init__(self, project: Path) -> None:
        self.project = project
        self.process = subprocess.Popen(
            [sys.executable, str(ECHO)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=self.project
        )
        self.next_id = 0
        self.stdin = cast(IO[bytes], self.process.stdin)
        self.stdout = cast(IO[bytes], self.process.stdout)

    def send(self, message: dict[str, Any]) -> None:
        self.stdin.write(framing.encode_frame(framing.dumps(message)))
        self.stdin.flush()

    def call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self.next_id += 1
        self.send({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params})
        while (body := framing.read_frame(self.stdout, lambda: LIMIT)) is not None:
            frame = framing.loads_strict(body)
            if "method" not in frame and frame.get("id") == self.next_id:
                return frame
        raise RuntimeError(f"the provider ended before it answered {method}")

    def handshake(self) -> None:
        reply = self.call(
            "initialize",
            {
                "protocolVersion": 1,
                "host": {"name": "benchhand", "version": "0"},
                "capabilities": {"hooks": ["cli"], "features": ["progress", "cancel", "artifacts"]},
                "limits": {},
            },
        )
        assert "result" in reply, reply
        self.send({"jsonrpc": "2.0", "method": "initialized"})

    def probe(self, out_dir: Path) -> dict[str, Any]:
        """One `cli/run` call whose output folder the caller made before the measured call."""
        return self.call(
            "cli/run",
            {
                "projectRoot": str(self.project),
                "outDir": str(out_dir),
                "input": {"command": "probe", "args": ["bench"]},
            },
        )

    def close(self) -> None:
        self.call("shutdown", {})
        self.send({"jsonrpc": "2.0", "method": "exit"})
        self.stdin.close()
        self.process.wait(timeout=30)
        self.stdout.close()


def make_out_dirs(project: Path, count: int) -> list[Path]:
    """The output folders of `count` calls, made outside the measured call."""
    folders = [project / "out" / f"call-{number}" for number in range(count)]
    for folder in folders:
        folder.mkdir(parents=True)
    return folders


@pytest.fixture
def client(tmp_path: Path) -> Iterator[Client]:
    project = tmp_path / "project"
    project.mkdir()
    started = Client(project)
    started.handshake()
    yield started
    started.close()


# walltime-justified: process spawn plus pipe round trips with the provider, outside the measured Python process
def test_provider_calls_over_a_started_provider(
    client: Client, tmp_path: Path, bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    rounds = 0

    def setup() -> tuple[tuple[list[Path]], dict[str, Any]]:
        nonlocal rounds
        rounds += 1
        return (make_out_dirs(tmp_path / f"round-{rounds}", CALLS),), {}

    def calls(out_dirs: list[Path]) -> int:
        return sum("result" in client.probe(out_dir) for out_dir in out_dirs)

    answered = benchmark.pedantic(calls, setup=setup, rounds=ROUNDS)
    assert answered == CALLS


# walltime-justified: process spawn plus pipe round trips with the provider, outside the measured Python process
def test_provider_start_handshake_and_stop(
    tmp_path: Path, bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    rounds = 0

    def setup() -> tuple[tuple[Path, Path], dict[str, Any]]:
        nonlocal rounds
        rounds += 1
        project = tmp_path / f"round-{rounds}"
        (out_dir,) = make_out_dirs(project, 1)
        return (project, out_dir), {}

    def round_trip(project: Path, out_dir: Path) -> dict[str, Any]:
        started = Client(project)
        started.handshake()
        reply = started.probe(out_dir)
        started.close()
        return reply

    assert "result" in benchmark.pedantic(round_trip, setup=setup, rounds=ROUNDS)
