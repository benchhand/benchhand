# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Wall-time benchmarks of the middleware chain: one tool call through the real chain around a synthetic tool
(tools/chain_run), for a read that stamps one input and for a write, each on a 10 KB argument. The chain's audit
append is part of a call, so they do filesystem work and run on the macro runners, not in simulation."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from chain_run.run import first_record_input, padded  # pyright: ignore[reportMissingImports]
from chain_run.synthetic import READ, WRITE, Bench  # pyright: ignore[reportMissingImports]
from pytest_codspeed import BenchmarkFixture


@pytest.fixture
def bench(lamp_arm: Path) -> Bench:
    """The chain over a project that holds the record; the first call, which creates the audit folder, has run."""
    (lamp_arm / "hw").mkdir()
    (lamp_arm / "hw" / "input.txt").write_text("a record file the read tool reads\n", encoding="utf-8")
    chain = Bench(lamp_arm, first_record_input(lamp_arm / "hw"))
    assert chain.chain.call(WRITE, padded("warm-up"), chain.context()).to_wire()["status"] == "ok"
    return chain


# walltime-justified: the chain appends to its audit file on every call: a write system call per call
def test_a_read_call_of_10_kb(bench: Bench, bench_arch: str, benchmark: BenchmarkFixture) -> None:
    raw = padded("read")
    result = benchmark(bench.chain.call, READ, raw, bench.context())
    assert result.to_wire()["status"] == EnvelopeStatus.ok.value


# walltime-justified: the chain appends to its audit file on every call: a write system call per call
def test_a_write_call_of_10_kb(bench: Bench, bench_arch: str, benchmark: BenchmarkFixture) -> None:
    raw = padded("write")
    result = benchmark(bench.chain.call, WRITE, raw, bench.context())
    assert result.to_wire()["status"] == EnvelopeStatus.ok.value
