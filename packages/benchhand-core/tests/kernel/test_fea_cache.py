# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""FEA per load case through the result cache (result cache design §2, §5 and §8, slice 4; bead bhn-cxy7r).

Every case runs a real build of the fea-beam fixture on the reuse suite's kernel and the stand-in solver of
``test_build_fea.py``, whose replies a test gives. Each assertion reads what the build gave: its part rows, the
solver's calls, ``checks.json``'s results and the receipt."""

from __future__ import annotations

import json
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_core.kernel.build_evidence import credited_receipt
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.result_cache import RESULT_CACHE_DIR
from benchhand_core.project.ulid import new_ulid
from project.save_support import World

from kernel.test_build_fea import (
    CONVERGING,
    KEYS,
    SIDE,
    FakeSolver,
    Kernel,
    SolverAccessor,
    _cached_build,
    _resave,
    _spec_only,
    beam,
    solved,
)

GROWING = [solved(2.0, stress) for stress in (10.0, 12.0, 14.4, 17.3, 20.7)]
"""Five levels whose stress never settles: the case ends not converged."""


def _states(done: BuildDone) -> list[str]:
    return [row["state"] for row in done.rows]


def _receipt(done: BuildDone) -> dict:
    return json.loads((done.job.folder / "receipt.json").read_bytes())


def _by_subject(done: BuildDone, subject: str) -> dict:
    return {each.check: each for each in done.checks if each.subject == subject}


def _fea_entries(root: Path) -> list[Path]:
    """The folders of the result cache's load-case entries in the project store below ``root``."""
    folder = next((each for each in root.rglob("fea") if each.parent.name == RESULT_CACHE_DIR), None)
    return (
        [] if folder is None else sorted(each for each in folder.iterdir() if (each / "entry.json").exists())
    )


def test_a_load_case_edit_reruns_that_case_alone_and_keeps_the_part_s_geometry(tmp_path: Path) -> None:
    """A part's solves are no longer tied to its entry: an edit of one load case keeps the part reused and the other
    case's solve, and solves the edited case alone."""
    project, version = beam(tmp_path, part=lambda text: f"{text}\n{SIDE}")
    first, _ = _cached_build(project, version, FakeSolver([*CONVERGING, *CONVERGING], key="tools-1"))
    assert _states(first) == ["built"]

    heavier = _resave(
        project,
        "parts/BEAM-0001/part.toml",
        'feature = "top", n = [0.0, 0.0, -10.0]',
        'feature = "top", n = [0.0, 0.0, -20.0]',
    )
    again = FakeSolver([solved(each, 5.6, applied=(0, 0, -20)) for each in (3.9, 4.0)], key="tools-1")
    later, tip = _cached_build(project, heavier, again)

    assert (_states(later), again.solves()) == (["reused"], 2)
    side = _by_subject(later, "BEAM-0001/side")
    assert {each.source for each in tip.values()} == {"reused"}
    assert {each.source for each in side.values()} == {None}
    assert (side["fea.stiffness"].report or {})["loads"][0]["applied_n"] == [0, 0, -20]
    reused = _receipt(later)["reused_results"]
    assert [(row["kind"], row["key_document"]["load_case"]["id"]) for row in reused] == [("fea", "tip")]
    assert reused[0]["reused_from"]["job"] == first.job_id


def test_a_case_that_did_not_converge_is_never_stored_and_solves_again(tmp_path: Path) -> None:
    """Truth rule 5.2: only a converged report is stored, so a case that ended not converged solves again in every
    build, and the build lists no reused result."""
    project, version = beam(tmp_path)
    first, found = _cached_build(project, version, FakeSolver(GROWING, key="tools-1"))
    assert (found["fea.stiffness"].report or {})["status"] == "not_converged"
    assert _fea_entries(tmp_path) == []

    again = FakeSolver(GROWING, key="tools-1")
    later, _ = _cached_build(project, _spec_only(project), again)

    assert (_states(later), again.solves()) == (["reused"], 5)
    assert "reused_results" not in _receipt(later)


def _fresh_build(project: World, version: str) -> tuple[BuildDone, FakeSolver]:
    solver = FakeSolver(CONVERGING, key="tools-1")
    call = BuildCall(version, new_ulid(), fresh=True)
    done = build_version(project.open(), Kernel(), call, SolverAccessor(dict(KEYS)), solver)
    assert isinstance(done, BuildDone), done
    return done, solver


def test_a_fresh_build_stores_what_it_solved_and_a_second_fresh_build_still_solves_every_case(
    tmp_path: Path,
) -> None:
    """``fresh`` reuses no load case, though the part cache is still used, and stores what it solves: from an
    empty result cache, a fresh build stores its case, a second fresh build solves it again with the entry there,
    and a normal build then reuses the case from the first fresh job."""
    project, version = beam(tmp_path)
    assert _fea_entries(tmp_path) == []

    first, solver = _fresh_build(project, version)
    assert (_states(first), solver.solves(), len(_fea_entries(tmp_path))) == (["built"], 3, 1)

    second, again = _fresh_build(project, version)
    assert (_states(second), again.solves()) == (["reused"], 3)
    assert {each.source for each in _by_subject(second, "BEAM-0001/tip").values()} == {None}
    assert "reused_results" not in _receipt(second)

    normal = FakeSolver(CONVERGING, key="tools-1")
    _, reused = _cached_build(project, version, normal)
    assert normal.solves() == 0
    came = reused["fea.stiffness"].reused_from
    assert came is not None
    assert came.job == first.job_id
    assert len(_fea_entries(tmp_path)) == 1


def test_a_damaged_entry_is_a_miss_that_solves_again_never_a_pass(tmp_path: Path) -> None:
    """A store or lookup fault degrades to a miss: an entry whose payload no longer hashes to its record is
    ``cache.entry_damaged`` and the case is solved again, with nothing marked reused."""
    project, version = beam(tmp_path)
    first, _ = _cached_build(project, version, FakeSolver(CONVERGING, key="tools-1"))
    (entry,) = _fea_entries(tmp_path)
    written = json.loads((entry / "entry.json").read_bytes())
    written["payload"]["report"]["displacement_mm"] = 0.01
    (entry / "entry.json").chmod(0o644)
    (entry / "entry.json").write_text(json.dumps(written), encoding="utf-8")

    again = FakeSolver(CONVERGING, key="tools-1")
    later, found = _cached_build(project, _spec_only(project), again)

    assert again.solves() == 3
    assert "cache.entry_damaged" in [each.code for each in later.findings]
    assert {each.source for each in found.values()} == {None}
    assert "reused_results" not in _receipt(later)


def test_a_receipt_that_drops_its_reused_results_binds_no_credit(tmp_path: Path) -> None:
    """A picture whose producer is a result-cache entry needs that entry among the receipt's reused results, so a
    receipt that lost its list doesn't read as a fresh build."""
    project, version = beam(tmp_path)
    _cached_build(project, version, FakeSolver(CONVERGING, key="tools-1"))
    later, _ = _cached_build(project, _spec_only(project), FakeSolver(CONVERGING, key="tools-1"))
    payload = {"payload": later.payload()}
    assert not isinstance(credited_receipt(project.open().folder, later.job_id, payload), Finding)

    path = later.job.folder / "receipt.json"
    receipt = json.loads(path.read_bytes())
    assert any(each["producer"].startswith("result-cache/fea/") for each in receipt["outputs"])
    del receipt["reused_results"]
    path.chmod(0o644)
    path.write_text(json.dumps(receipt), encoding="utf-8")

    found = credited_receipt(project.open().folder, later.job_id, payload)
    assert isinstance(found, Finding)
