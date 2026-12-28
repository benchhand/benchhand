# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Sheet parts in the handover (design-v8.7 §§6 Sheet metal, 10; M4.16, bead bhn-hdcaj.16; C-53, K-7).

Each case saves a copy of ``tests/fixtures/sheet-bracket`` whose press brake has flatmat's catalogue V12, so
BRK-0001's bends are searched (``process/sheet_support.py``), builds it with the sheet plugin on :class:`SheetLaunched`,
attaches it, and prepares, approves and composes it with the real release tools. The kernel answers each unfold with
the real provider's recorded reply, and writes the DXF ``sheet-flatmat`` wrote for that request,
``providers/sheet-flatmat/tests/fixtures/BRK-0001.dxf``. That suite opens the same file with ezdxf and finds the
recorded flat size, 72.922123 x 30 mm, the size this zip's report states (``test_plugin_recordings.py``)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.release.view_schema import ReleaseWaiver
from benchhand_contracts.models.report.report_schema import BuildReport
from benchhand_contracts.models.store.release_manifest_schema import ReleaseManifest
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.process_stage import Processes
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.process.sheet import SheetPlugin
from benchhand_core.project.ulid import new_ulid
from benchhand_core.release.approve import approve
from kernel.test_attach import _attached
from kernel.test_build_lock import LAUNCHED, Launching, launched
from kernel.test_build_reuse import Accessor
from kernel.test_build_sheet_process import SheetFake
from process.sheet_support import FIXTURES
from project.save_support import World, saved, world
from repo_support import CHECKOUT

from release.test_release import _approval, _code
from release.test_release_compose import approved, composed, entries, prepared, tag_message
from release.test_release_tag import _kill_compose_at

PN = "BRK-0001"
DXF = f"cut/{PN}.dxf"
BENDS = f"cut/{PN}.bends.json"
FLATMAT_DXF = CHECKOUT / "providers" / "sheet-flatmat" / "tests" / "fixtures" / f"{PN}.dxf"
SEQUENCE = ("sheet.bend_sequence", PN)
FOLDER = "sheet-bracket"
_DATA = '<script id="report-data" type="application/json">'


@dataclass
class SheetLaunched(SheetFake, Launching):
    """:class:`SheetFake` with :class:`Launching`'s launch record, ``sheet-flatmat`` in it, so the build has its
    ``env/lock.txt``."""

    def request(self, name: str, out_dir: Path, stage: Any, hook: str = "kernel/build") -> Any:
        self._dispatch(name)
        return super().request(name, out_dir, stage, hook)


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1, old
    path.write_text(text.replace(old, new), encoding="utf-8")


def _bracket(tmp_path: Path, case: str, *, row: bool = True) -> tuple[World, str, dict[str, str]]:
    """A saved, built and attached copy of sheet-bracket on flatmat's catalogue die, its bend row kept or removed,
    built as the recorded ``case``; with the sha256 of each output its build's receipt lists."""
    project = world(tmp_path, source=FIXTURES / FOLDER, subfolder=FOLDER)
    machines = project.folder / "machines.toml"
    _edit(machines, "shoulder_radius_mm = 1.5", "shoulder_radius_mm = 1.2")
    if not row:
        text = machines.read_text(encoding="utf-8")
        machines.write_text(text[: text.index("[[brake-a.bends]]")], encoding="utf-8")
    project.git("commit", "-qam", "the catalogue die")
    version = saved(project.save("the bracket")).version
    environments = {**LAUNCHED, "sheet-flatmat": launched("f" * 64)}
    kernel = SheetLaunched(case=case, dxf=FLATMAT_DXF.read_bytes(), environments=environments)
    processes = Processes(ProcessRegistry.of(FdmPlugin(), SheetPlugin()), kernel)
    done = build_version(
        project.open(), kernel, BuildCall(version, new_ulid(), processes=processes), Accessor()
    )
    assert isinstance(done, BuildDone), done
    receipt = json.loads((done.job.folder / "receipt.json").read_bytes())
    _attached(project, done)
    return project, version, {row["role"]: row["sha256"] for row in receipt["outputs"]}


@dataclass(frozen=True)
class Released:
    """The bracket's release: the receipt's digests, the tagged zip's entries and the entries of the zip an
    earlier approval with another waiver reason composed before it was replaced."""

    digests: dict[str, str]
    tagged: dict[str, bytes]
    earlier: dict[str, bytes]


def _reasons(project: World, version: str, reason: str) -> dict[str, object]:
    """A waiver of each waivable pair, each with ``reason``."""
    found = prepared(project, version)
    waivers = [
        ReleaseWaiver(check=pair.check, subject=pair.subject, reason=f"{reason}: {pair.check}")
        for pair in found.view.waivable
    ]
    return {"waivers": waivers}


@pytest.fixture(scope="module")
def released(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Released]:
    """One release of the bracket: an approval whose compose was killed once its zip was in ``exports/``, then a
    newer approval with other waiver reasons, composed and tagged."""
    tmp_path = tmp_path_factory.mktemp("bracket")
    with (
        pytest.MonkeyPatch.context() as patch
    ):  # an empty home: git finds no signing key of the machine's user
        home = tmp_path / "home"
        home.mkdir()
        patch.setenv("HOME", str(home))
        patch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
        project, version, digests = _bracket(tmp_path, "bracket-coupon")
        approved(project, version, **_reasons(project, version, "the first prototype"))
        _kill_compose_at(project, version, "release.zip_linked")
        (earlier,) = (project.folder / "exports").iterdir()
        approved(project, version, **_reasons(project, version, "the second prototype, for the shop"))
        done = composed(project, version)
        name = tag_message(project, done.release_tag).zip.name
        yield Released(
            digests,
            entries((project.folder / "exports" / name).read_bytes()),
            entries(earlier.read_bytes()),
        )


def test_a_waived_sheet_bracket_release_holds_both_cut_files_with_the_build_s_digests(
    released: Released,
) -> None:
    """The zip holds ``cut/BRK-0001.dxf`` and ``cut/BRK-0001.bends.json``, each the bytes the build's receipt lists,
    the DXF the one sheet-flatmat wrote; ``manifest.json`` lists both with those digests."""
    zipped = {path: hashlib.sha256(data).hexdigest() for path, data in released.tagged.items()}

    assert (zipped[DXF], zipped[BENDS]) == (released.digests[DXF], released.digests[BENDS])
    assert released.tagged[DXF] == FLATMAT_DXF.read_bytes()
    bends = json.loads(released.tagged[BENDS])
    assert (bends["part"], bends["flat_size_mm"], len(bends["bends"])) == (PN, {"x": 72.922123, "y": 30.0}, 2)
    manifest = ReleaseManifest.model_validate_json(released.tagged["manifest.json"])
    listed = {entry.path: entry.sha256 for entry in manifest.entries}
    assert (listed[DXF], listed[BENDS]) == (released.digests[DXF], released.digests[BENDS])


def test_the_zip_s_report_states_the_flat_size_of_its_dxf(released: Released) -> None:
    """The report in the zip, the data ``index.html`` embeds, gives the flat size of the zip's DXF, 72.922123 x 30 mm,
    which ezdxf finds in the same DXF in the provider's suite."""
    flat = _report(released.tagged["index.html"]).sheet[0].flat
    assert flat is not None
    assert (flat.flat_size_mm.x, flat.flat_size_mm.y) == (72.922123, 30.0)


def _report(page: bytes) -> BuildReport:
    """The report ``index.html`` embeds in its data script."""
    text = page.decode("utf-8")
    start = text.index(_DATA) + len(_DATA)
    return BuildReport.model_validate_json(text[start : text.index("</script>", start)])


def test_the_report_says_waiver_required_and_only_the_manifest_holds_the_waiver(released: Released) -> None:
    """[C-53] ``sheet.bend_sequence`` reads "waiver required" in the report; the waiver and its reason are in
    ``manifest.json`` alone."""
    manifest = ReleaseManifest.model_validate_json(released.tagged["manifest.json"])
    waivers = {(each.check, each.subject): each.reason for each in manifest.waivers}

    assert waivers[SEQUENCE] == "the second prototype, for the shop: sheet.bend_sequence"
    (part,) = _report(released.tagged["index.html"]).sheet
    needs = {(c.result.check, c.result.subject): c.release.value for c in part.checks}
    assert needs[SEQUENCE] == "waiver required"
    reasons = [entry for entry, data in released.tagged.items() if b"the second prototype" in data]
    assert reasons == ["manifest.json"]


def test_two_releases_with_different_waiver_reasons_have_identical_report_pdfs(released: Released) -> None:
    """[C-53] The two zips' ``manifest.json`` differ in their waiver reasons, and every other entry, the report's
    PDF among them, is the same bytes."""
    assert released.earlier["manifest.json"] != released.tagged["manifest.json"]
    assert released.earlier["report.pdf"] == released.tagged["report.pdf"]
    others = set(released.tagged) - {"manifest.json"}
    assert {path: released.earlier[path] for path in others} == {
        path: released.tagged[path] for path in others
    }


def test_a_release_with_bend_k_missing_unwaived_is_refused(tmp_path: Path) -> None:
    """With no bend row for the part, ``sheet.k_factor`` is ``unknown`` with ``bend.k_missing``: an approval that
    waives every other pair is ``release.blocked``; one that waives it too is approved."""
    project, version, _ = _bracket(tmp_path, "bracket-din", row=False)
    found = prepared(project, version)
    waivable = {(pair.check, pair.subject): pair.reasons for pair in found.view.waivable}
    assert waivable[("sheet.k_factor", PN)] == ["bend.k_missing"]
    all_but = [each for each in _approval(found).waivers if each.check != "sheet.k_factor"]

    refused = approve(project.open(), _approval(found, waivers=all_but))

    assert _code(refused) == "release.blocked"
    approved(project, version)
