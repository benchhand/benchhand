# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Wall-time benchmarks of a provider round trip: the reference provider (packages/benchhand-provider/examples/echo)
as a child process, spoken to over its standard streams with the provider protocol's framing. They measure
processes and pipes, so they run on the macro runners, not in simulation."""

from __future__ import annotations

import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import IO, Any, cast

import pytest
from benchhand_provider import framing
from pytest_codspeed import BenchmarkFixture

ECHO = Path(__file__).resolve().parents[3] / "packages/benchhand-provider/examples/echo/provider.py"
CALLS = 50
LIMIT = 16 * 1024 * 1024


class Client:
    """The host's side of one provider process: framed JSON-RPC over its pipes."""

    def __init__(self, parent: Path) -> None:
        self.project = Path(tempfile.mkdtemp(dir=parent))
        self.process = subprocess.Popen(
            [sys.executable, str(ECHO)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=self.project
        )
        self.next_id = 0
        self.probes = 0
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

    def probe(self) -> dict[str, Any]:
        self.probes += 1
        out_dir = self.project / "out" / f"call-{self.probes}"
        out_dir.mkdir(parents=True)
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


@pytest.fixture
def client(tmp_path: Path) -> Iterator[Client]:
    started = Client(tmp_path)
    started.handshake()
    yield started
    started.close()


def test_provider_calls_over_a_started_provider(
    client: Client, bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    def calls() -> int:
        return sum("result" in client.probe() for _ in range(CALLS))

    answered = benchmark(calls)
    assert answered == CALLS


def test_provider_start_handshake_and_stop(
    tmp_path: Path, bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    def round_trip() -> dict[str, Any]:
        started = Client(tmp_path)
        started.handshake()
        reply = started.probe()
        started.close()
        return reply

    assert "result" in benchmark(round_trip)
