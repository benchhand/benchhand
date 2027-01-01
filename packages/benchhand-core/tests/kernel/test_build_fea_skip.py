# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Which builds skip their FEA because they fail whatever the solves give (bead bhn-nzo1t; PR #1805 review r1). The
server-level case, a print export that failed, is ``packages/benchhand/tests/api/test_server_build.py``."""

from __future__ import annotations

from types import SimpleNamespace

from benchhand_core.kernel import build_job
from benchhand_core.record.finding import error


def _built(assembly_error: object) -> SimpleNamespace:
    """What ``_doomed`` reads of a build of every part that built them all, with ``assembly_error``."""
    return SimpleNamespace(
        rows={"LMP-0001": {"state": "built"}, "LMP-0004": {"state": "reused"}},
        assembly_error=assembly_error,
        process=SimpleNamespace(findings=[], published={}),
        printed={},
    )


def test_a_build_whose_assembly_failed_is_doomed_and_one_whose_assembly_held_is_not() -> None:
    """PR #1805 review r1 (P2): an assembly error fails the build, so the FEA is skipped with that reason (at
    ed83b73ee the build solved every load case after a fatal assembly error)."""
    failed = error("build.assembly_failed", "assemble", "the assembly didn't stand", subject="lamp")
    call = SimpleNamespace(parts=None)

    doomed = build_job._doomed(call, _built(failed), ())  # type: ignore[arg-type]  # only what it reads

    assert doomed == "the assembly failed with build.assembly_failed"
    assert build_job._doomed(call, _built(None), ()) is None  # type: ignore[arg-type]
