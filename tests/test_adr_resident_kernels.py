# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""ADR-0028 (resident kernels fork a worker per job) is accepted, and the provider protocol's sections 2, 7 and 8
carry its amendments. The ADR's text is the owner's decision record, so these tests pin the decisions that later
code reads: the Windows cold path with its reason, the spawn-pool spike, the worker-crash rule and the worker count."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ADR = (ROOT / "docs/adr/0028-resident-kernels-fork-a-worker-per-job.md").read_text(encoding="utf-8")
PROTOCOL = (ROOT / "docs/contract/provider-protocol.md").read_text(encoding="utf-8")
INDEX = (ROOT / "docs/adr/README.md").read_text(encoding="utf-8")


def _section(text: str, heading: str) -> str:
    match = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    assert match, heading
    return match.group(1)


def test_the_adr_is_accepted_and_indexed() -> None:
    assert ADR.split("\n\n# ")[1].startswith(
        "ADR-0028: Kernel providers stay resident and fork a worker per job"
    )
    assert re.search(r"^Status: accepted 2026-\d\d-\d\d\.", ADR, re.MULTILINE)
    assert "(0028-resident-kernels-fork-a-worker-per-job.md)" in INDEX


def test_the_adr_records_the_windows_cold_path_and_the_spawn_pool_spike() -> None:
    decision = _section(ADR, "Decision")
    assert "Windows takes the cold path (owner decision Q1)" in decision
    assert "The result says `warm: false` with the reason `no fork on the platform`." in decision
    assert (
        "Spawn-based worker pools, which would keep a pool of started interpreters, stay a spike." in decision
    )


def test_protocol_section_2_separates_a_worker_crash_from_a_provider_crash() -> None:
    lifecycle = _section(PROTOCOL, "2. Lifecycle")
    assert "A worker crash is not a provider crash." in lifecycle
    assert "the crash doesn't count against the restart above" in lifecycle
    assert "`warm: {warm, reason?}`" in lifecycle
    assert (
        "takes the cold path and reports `warm: false` with the reason `no fork on the platform`" in lifecycle
    )
    assert "Spawn-based worker pools stay a spike" in lifecycle


def test_protocol_section_7_example_is_a_resident_kernel() -> None:
    manifest = _section(PROTOCOL, "7. Provider manifest")
    assert 'name = "kernel-build123d"' in manifest
    assert re.search(r"^resident = true ", manifest, re.MULTILINE)
    assert "resident = false" not in manifest


def test_protocol_section_8_counts_workers_in_max_in_flight() -> None:
    flight = _section(PROTOCOL, "8. Requests in flight, cancellation and timeouts")
    assert (
        "For a `kernel` provider the limit counts workers: each request in flight is one forked worker"
        in flight
    )
