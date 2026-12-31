# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The M5 gate's owner scenario (design-v8.7 §14 M5.6 [C-29, K-7]; release-gate.toml's `gate-m5`): the owner's own
run of M5.6's journey, checked from the release tooling's wheels.

The journey's agent run is tests/test_acceptance_journey.py. The owner's half can't be automated: the owner runs the
journey from an empty folder and a brief through an agent host, from installed wheels, and ends in the two releases
`lamp-fdm-full` and `sheet-bracket`. Then the owner copies that repository by §1's backup rule, with no benchhand
process running, to a second machine, and names the copy in BENCHHAND_M5_OWNER_RUN when running the gate. Until then
the scenario is owed: the test fails as "not run", never skips and never passes.

On the copy, which is copied again outside this checkout so the owner's folder is never written, each project's
installed `benchhand verify --json` passes every check with its zip present, and §10's recipient test opens each zip
with no benchhand (tests/_rc_release.py's `recipient`). The lamp's zip holds its assembly guide, both reference
sheets and its FreeCAD document; the bracket's its flat pattern. The full release gate runs this as
`pytest -m m5_gate`; the default test run and CI's `--commands-only` gate leave it out."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest
from _rc_candidate import build_candidate, user_of
from _rc_mcp import record_digests
from _rc_release import ALL_PASS, DXF_HEAD, PDF_HEAD, benchhand_verify, recipient, verdicts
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


def _owner_run() -> Path:
    """The folder BENCHHAND_M5_OWNER_RUN names; the test fails as not run when it names none, or a repository
    without both project folders and their released zips."""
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
    lacking = [name for name in RELEASES if not list((repo / name / "exports").glob(f"{name}-v*.zip"))]
    if lacking:
        pytest.fail(f"not run: {repo} holds no released zip of {', '.join(lacking)}", pytrace=False)
    return repo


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
    for name, wanted in RELEASES.items():
        folder = repo / name
        code, envelope = benchhand_verify(candidate, folder, env)
        passed = code == 0 and envelope["status"] == "ok" and verdicts(envelope["payload"]) == ALL_PASS
        if not passed:
            failures[f"{name}: benchhand verify"] = (code, envelope["status"], envelope.get("findings"))
        (zip_path,) = sorted((folder / "exports").glob(f"{name}-v*.zip"))[-1:]
        found = recipient(zip_path, tmp_path / f"recipient of {name}")
        files = set(found["files"])
        if files != set(found["listed"]) | {"manifest.json", "okh.toml"} or not wanted <= files:
            failures[f"{name}: entries"] = sorted(wanted - files)
        if (found["mismatched"], found["external"], found["broken"]) != ([], [], []):
            failures[f"{name}: recipient"] = (found["mismatched"], found["external"], found["broken"])
        heads = {path: head for path, head in found["heads"].items() if path in wanted}
        pdfs = [
            path for path in wanted if path.endswith(".pdf") and not heads.get(path, "").startswith(PDF_HEAD)
        ]
        dxfs = [
            path for path in wanted if path.endswith(".dxf") and not heads.get(path, "").startswith(DXF_HEAD)
        ]
        if pdfs or dxfs:
            failures[f"{name}: heads"] = pdfs + dxfs

    assert failures == {}
    assert record_digests(source) == before, "the gate changed the owner's run it copied"
