# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The M5 gate's owner scenario (design-v8.7 §14 M5.6 [C-29, K-7]; release-gate.toml's `gate-m5`): the owner's own
run of M5.6's journey, checked from the release tooling's wheels.

The journey's agent run is tests/test_acceptance_journey.py. The owner's half can't be automated: the owner runs the
journey from an empty folder and a brief through an agent host, from installed wheels, and ends in the two releases
`lamp-fdm-full` and `sheet-bracket`. Then the owner copies that repository by §1's backup rule, with no benchhand
process running, to a second machine, and names the copy in BENCHHAND_M5_OWNER_RUN when running the gate. Until then
the scenario is owed: the test fails as "not run", never skips and never passes. The folder named is the only binding
to the owner's run, as BENCHHAND_GATE_TEST is for the M1 to M4 and M6 gates (docs/phases/m5-6-journey.md, Known
gaps); the test prints each verified zip's name and sha256, for the lead to record with the owner's approval.

On the copy, which is copied again outside this checkout so the owner's folder is never written, each project's
installed `benchhand verify --json` passes every check with its zip present, and §10's recipient test opens the zip
that verify names, and no other (tests/_rc_release.py's `verified_zip`), with no benchhand. The recipient's checks
are M4's (tests/_rc_m4.py): every PDF opens with text on each page, the report names the version and each shipped
part, each sheet its part; the viewer opens offline, shows every made part and toggles one; and `assembly.html`
holds each step the record authors, with its instructions. The lamp's zip holds both reference sheets and its
FreeCAD document; the bracket's its flat pattern. The full release gate runs this as `pytest -m m5_gate`; the default
test run and CI's `--commands-only` gate leave it out."""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from _rc_candidate import Candidate, build_candidate, user_of
from _rc_m4 import Record, authored_steps, check_guide, check_pdfs, check_viewer
from _rc_mcp import record_digests
from _rc_release import ALL_PASS, DXF_HEAD, benchhand_verify, open_viewer, recipient, verdicts, verified_zip
from _rc_wheels import UV

pytestmark = [pytest.mark.m5_gate]

OWNER_RUN = "BENCHHAND_M5_OWNER_RUN"
"""Names the owner's journey repository, copied by §1's backup rule from the machine the owner ran it on."""
RELEASES: dict[str, set[str]] = {
    "lamp-fdm-full": {
        "assembly.html",
        "drawings/LMP-0001.pdf",
        "drawings/LMP-0004.pdf",
        "cad/lamp-fdm-full.FCStd",
    },
    "sheet-bracket": {"cut/BRK-0001.dxf", "cut/BRK-0001.bends.json", "report.pdf"},
}
"""Each project folder of the owner's run, with the zip entries its release must hold (design-v8.7 §14 M5.6)."""
FCSTD_HEAD = b"PK\x03\x04"
"""An FCStd is a zip archive."""


def _owner_run() -> Path:
    """The folder BENCHHAND_M5_OWNER_RUN names; the test fails as not run when it names none, or a repository
    without both project folders and a zip under each one's `exports/`."""
    given = os.environ.get(OWNER_RUN, "")
    if not given:
        pytest.fail(
            f"not run: the owner's M5.6 journey is owed; {OWNER_RUN} names the backup of its repository",
            pytrace=False,
        )
    repo = Path(given).expanduser().resolve()
    if not (repo / ".git").is_dir():
        pytest.fail(
            f"not run: {OWNER_RUN} names {repo}, which is no repository with its git dir", pytrace=False
        )
    lacking = [name for name in RELEASES if not list((repo / name / "exports").glob("*.zip"))]
    if lacking:
        pytest.fail(f"not run: {repo} holds no released zip of {', '.join(lacking)}", pytrace=False)
    return repo


def _held(failures: dict[str, object], key: str, check: Callable[..., None], *args: Any) -> None:
    """`check` run on `args`, its failure kept under `key`, so one project's failure doesn't hide the next one's."""
    try:
        check(*args)
    except AssertionError as failed:
        failures[key] = str(failed)


def _entries(found: dict[str, Any], wanted: set[str]) -> None:
    files = set(found["files"])
    assert files == set(found["listed"]) | {"manifest.json", "okh.toml"}, sorted(files)
    assert sorted(wanted - files) == [], "the zip lacks a required entry"
    assert (found["mismatched"], found["external"], found["broken"]) == ([], [], []), found
    dxfs = [
        path for path in wanted if path.endswith(".dxf") and not found["heads"][path].startswith(DXF_HEAD)
    ]
    assert dxfs == [], f"cut files that aren't a DXF: {dxfs}"
    if any(path.endswith(".FCStd") for path in wanted):
        documents = [path for path in wanted if path.endswith(".FCStd")]
        folder = Path(found["folder"])
        assert all((folder / path).read_bytes()[:4] == FCSTD_HEAD for path in documents), documents


def _released(candidate: Candidate, folder: Path, env: dict[str, str], scratch: Path) -> dict[str, object]:
    """Every check of the module docstring on the project `folder` of the copy; its failures, by check."""
    name = folder.name
    failures: dict[str, object] = {}
    code, envelope = benchhand_verify(candidate, folder, env)
    payload = envelope.get("payload") or {}
    if (code, envelope["status"]) != (0, "ok") or not payload or verdicts(payload) != ALL_PASS:
        failures[f"{name}: benchhand verify"] = (code, envelope["status"], envelope.get("findings"))
    zip_path = verified_zip(folder, payload) if payload else "benchhand verify gave no payload"
    if isinstance(zip_path, str):
        return failures | {f"{name}: zip": zip_path}
    print(f"{name}: {zip_path.name} sha256 {payload['zip']['sha256']}")  # noqa: T201 - the evidence the lead records
    found = recipient(zip_path, scratch)
    record = Record.of(folder)
    shipped = [pn for pn, supply in record.supply.items() if supply in ("make", "buy")]
    made = [pn for pn, supply in record.supply.items() if supply == "make"]
    _held(failures, f"{name}: entries", _entries, found, RELEASES[name])
    _held(failures, f"{name}: PDFs", check_pdfs, found, payload["version"], shipped)
    _held(failures, f"{name}: viewer", check_viewer, open_viewer(Path(found["folder"]) / "viewer.html"), made)
    if steps := authored_steps(folder):
        _held(failures, f"{name}: guide", check_guide, found, steps)
    return failures


@pytest.mark.timeout(3600)
def test_the_owner_s_journey_ends_in_two_releases_that_verify_and_that_a_recipient_opens(
    tmp_path: Path,
) -> None:
    """PR-justified: none; the lead runs it from the full release gate on the owner's run."""
    source = _owner_run()
    assert UV is not None, "the M5 gate installs the wheels with uv"
    before = record_digests(source)
    candidate = build_candidate(tmp_path / "candidate")
    unused, env, _ = user_of(candidate, tmp_path / "user")
    shutil.rmtree(unused)
    repo = tmp_path / "a clean folder" / source.name
    shutil.copytree(source, repo, symlinks=True)

    failures: dict[str, object] = {}
    for name in RELEASES:
        failures |= _released(candidate, repo / name, env, tmp_path / f"recipient of {name}")

    assert failures == {}
    assert record_digests(source) == before, "the gate changed the owner's run it copied"
