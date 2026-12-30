# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Release candidate 10 acceptance (docs/release/candidates.md): the lamp's two reference sheets, LMP-0001 and
LMP-0004, drawn by the installed wheels (design-v8.7 §10 Part sheets, §14 M4.15; bead bhn-hdcaj.36, batch K). The
release gate runs it as `pytest -m rc10`.

The candidate is the release tooling's (tests/_rc_candidate.py). Through the installed `benchhand mcp`, on a copy of
`tests/fixtures/lamp-fdm-sheets`, it creates the printer, then saves and builds, as a job, one version of the copy
after another, each with the parts' drawing blocks changed as tests/_rc_sheets.py says:

1. **verbatim**: the reference's blocks. A sheet with entries in `KNOWN_UNSUPPORTED` is `unknown` with
   `drawing.unsupported`, and its findings name nothing the list doesn't hold; a sheet with none is drawn and paints
   every item of its block;
2. **stripped**: each block with every listed item taken out (`strip`). Both sheets are drawn, as `pass` or
   `unknown` with `drawing.texture_open` (the reference's open texture), and each paints every item left in its
   block (`unpainted`): so nothing beside the list is unsupported, and no item is silently missing from a sheet;
3. **one round per entry**: each block with every entry but one, and what it requires, taken out. The sheet must
   still be refused naming it (`stale`), so an entry that now draws fails the run until the list drops it. A part
   with no entry left for a round keeps no block, so no sheet of it is asked for.

The bead is done when `KNOWN_UNSUPPORTED` is empty and this passes: until then it fails on purpose, so rc.10 can't be
cut. Every check is collected, and the run fails once, listing them all.
"""

from __future__ import annotations

import shutil
import tomllib
from pathlib import Path
from typing import Any

import pytest
import tomlkit
from _rc_candidate import Candidate, build_candidate, user_of
from _rc_m2 import assert_contained
from _rc_m3 import Build, M3Run, Project, _build, _machines, consumed_edit
from _rc_mcp import Served, open_or_init
from _rc_sheets import (
    KNOWN_UNSUPPORTED,
    SHEETS,
    attached_sheet,
    known,
    refused_items,
    stale,
    strip,
    unlisted,
    unpainted,
)
from _rc_wheels import ROOT, UV

LAMP_SHEETS = ROOT / "tests" / "fixtures" / "lamp-fdm-sheets"
DRAWN = {("pass", None), ("unknown", "drawing.texture_open")}
"""What a drawn sheet of the lamp reads: its blocks state an open texture, which reads `unknown` and is waivable."""

pytestmark = [pytest.mark.rc10, pytest.mark.skipif(UV is None, reason="needs uv")]

Tables = dict[str, dict[str, Any] | None]
"""Each sheet's `[drawing]` block for one version, by part number; None leaves the part without one."""


def _reference(project: Path) -> dict[str, dict[str, Any]]:
    return {
        pn: tomllib.loads((project / "parts" / pn / "part.toml").read_text(encoding="utf-8"))["drawing"]
        for pn in SHEETS
    }


def versions(reference: dict[str, dict[str, Any]]) -> dict[str, Tables]:
    """The blocks of every version the run builds, by its name: `verbatim`, `stripped` and `round-<n>`."""
    every = {pn: [entry.item for entry in known(pn)] for pn in SHEETS}
    planned: dict[str, Tables] = {
        "verbatim": dict(reference),
        "stripped": {pn: strip(reference[pn], every[pn]) for pn in SHEETS},
    }
    for n in range(max(len(known(pn)) for pn in SHEETS)):
        tables: Tables = {}
        for pn in SHEETS:
            entries = known(pn)
            if n >= len(entries):
                tables[pn] = None
                continue
            kept = {entries[n].item, *entries[n].requires}
            tables[pn] = strip(reference[pn], [item for item in every[pn] if item not in kept])
        planned[f"round-{n}"] = tables
    return planned


def _write(project: Path, tables: Tables) -> None:
    """Each part's `part.toml` with its `[drawing]` block set to the version's, every other table kept."""
    for pn, table in tables.items():
        path = project / "parts" / pn / "part.toml"
        document = tomlkit.parse(path.read_text(encoding="utf-8"))
        document.pop("drawing", None)
        if table is not None:
            document["drawing"] = table
        path.write_text(tomlkit.dumps(document), encoding="utf-8")
        assert tomllib.loads(path.read_text(encoding="utf-8")).get("drawing") == table, path


def run_sheets(candidate: Candidate, root: Path, planned: dict[str, Tables]) -> M3Run:
    """Each version of `planned`, written to a copy of `lamp-fdm-sheets` under `root`, saved and built as a job
    through the installed candidate, as tests/_rc_m3.py runs M3's flow."""
    project, env, _ = user_of(candidate, root)
    shutil.rmtree(project)
    shutil.copytree(LAMP_SHEETS, project, symlinks=False, ignore=shutil.ignore_patterns(".git", ".benchhand"))
    project = project.resolve()
    assert_contained(project)
    run = M3Run(project, Project.of(project), consumed_edit(project), env)
    home = Path(env["HOME"])
    first = Served(candidate.venv, root, home, env)
    try:
        run.tools = first.request("tools/list", {})["tools"]
        run.replies["project.open"] = open_or_init(first, project)
        _machines(first, run)
        first.close()
    finally:
        first.kill()
    command = [str(candidate.venv / "bin" / "benchhand"), "mcp", "--project", str(project)]
    served = Served(candidate.venv, project, home, env, command=command)
    try:
        for name, tables in planned.items():
            _write(project, tables)
            _build(served, run, name)
        served.close()
    finally:
        served.kill()
    return run


def _sheet(build: Build, pn: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """`pn`'s `drawing.sheet` result in `build`, and its painted list, `sheet.json` as its PDF attaches it, when the
    result reads drawn and the PDF is there."""
    result = build.results("drawing.sheet").get(pn)
    pdf = build.folder / "drawings" / f"{pn}.pdf"
    if result is None or (result["status"], result.get("reason")) not in DRAWN or not pdf.is_file():
        return result, None
    return result, attached_sheet(pdf.read_bytes())


def _reads(result: dict[str, Any] | None) -> str:
    return (
        "no result"
        if result is None
        else f"{result['status']} {result.get('reason')}: {result.get('message')}"
    )


def check_verbatim(build: Build, reference: dict[str, dict[str, Any]]) -> list[str]:
    problems = []
    for pn in SHEETS:
        result, sheet = _sheet(build, pn)
        listed = [entry.item for entry in known(pn)]
        if not listed:
            if sheet is None:
                problems.append(
                    f"verbatim {pn}: KNOWN_UNSUPPORTED lists nothing, but the sheet {_reads(result)}"
                )
            else:
                problems += [
                    f"verbatim {pn}: not painted: {item}" for item in unpainted(reference[pn], sheet)
                ]
        elif result is None or result.get("reason") != "drawing.unsupported":
            problems.append(f"verbatim {pn}: the list holds {listed}, but the sheet {_reads(result)}")
        else:
            problems += [f"verbatim {each}" for each in unlisted(pn, refused_items(result), listed)]
    return problems


def check_stripped(build: Build, tables: Tables) -> list[str]:
    problems = []
    for pn, table in tables.items():
        assert table is not None
        result, sheet = _sheet(build, pn)
        if sheet is None:
            problems.append(f"stripped {pn}: with every listed item taken out, the sheet {_reads(result)}")
            continue
        problems += [f"stripped {pn}: not painted: {item}" for item in unpainted(table, sheet)]
    return problems


def check_round(build: Build, n: int) -> list[str]:
    problems = []
    for pn in SHEETS:
        entries = known(pn)
        if n >= len(entries):
            assert pn not in build.results("drawing.sheet"), (pn, n)
            continue
        result, sheet = _sheet(build, pn)
        if sheet is not None:
            named: list[str | None] = []
        elif result is None or result.get("reason") != "drawing.unsupported":
            problems.append(f"round {n} {pn}: with {entries[n].item} kept, the sheet {_reads(result)}")
            continue
        else:
            named = refused_items(result)
        why = stale(entries[n], named)
        if why is not None:
            problems.append(f"round {n} {why}")
    return problems


@pytest.mark.timeout(7200)
def test_the_installed_server_draws_both_lamp_sheets_but_for_the_known_unsupported_items_and_none_is_stale(
    tmp_path: Path,
) -> None:
    """PR-justified: none; it stamps and builds the candidate, its provider environments and one lamp build per
    version, so only the release gate runs it, outside PRs: the default run and the wheels job leave it out."""
    candidate = build_candidate(tmp_path / "candidate")
    (tmp_path / "user").mkdir()
    reference = _reference(LAMP_SHEETS)
    planned = versions(reference)

    run = run_sheets(candidate, tmp_path / "user", planned)

    problems = check_verbatim(run.builds["verbatim"], reference)
    problems += check_stripped(run.builds["stripped"], planned["stripped"])
    for n in range(len(planned) - 2):
        problems += check_round(run.builds[f"round-{n}"], n)
    listed = [f"{entry.pn}: {entry.item} ({entry.owner})" for entry in KNOWN_UNSUPPORTED]
    assert problems == [], "\n".join(problems)
    assert listed == [], (
        "both sheets draw but for these, which bead bhn-hdcaj.36 must still clear:\n" + "\n".join(listed)
    )
