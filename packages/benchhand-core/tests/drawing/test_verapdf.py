# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The release gate's veraPDF run (bead bhn-hdcaj.31; ``task verapdf``, ``pytest -m verapdf``): every golden part
sheet in ``fixtures/`` is painted by ``paint_sheet`` and the PDF goes through veraPDF for PDF/A-3a and for PDF/UA-1.
A failed rule fails the test with the rule's id in its message.

The default run leaves these out: veraPDF needs a Java runtime, which ``tools/ci/install_verapdf.py`` downloads
(pinned by version and sha256, ``tools/ci/verapdf-pins.toml``) into a temporary folder that ``VERAPDF_HOME`` names.
Without it the tests fail as "not run" and never skip, so the gate can't pass without veraPDF. They run in
the veraPDF step of ci.yml's ``lint (contracts)``, on a pull request that changes their inputs and on every merge group."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
import typst
from benchhand_core.drawing import paint_sheet
from install_verapdf import PINS, Layout, platform_key, read_pins
from verapdf_check import PDF_A_3A, PROFILES, Profile, validate

pytestmark = [pytest.mark.verapdf]

HOME = "VERAPDF_HOME"
GOLDEN = sorted((Path(__file__).parent / "fixtures").glob("*.sheet.json"))


@pytest.fixture(scope="module")
def layout() -> Layout:
    given = os.environ.get(HOME, "")
    if not given:
        pytest.fail(f"not run: {HOME} names no veraPDF install; run `task verapdf`", pytrace=False)
    found = Layout(Path(given))
    if not found.launcher.is_file():
        pytest.fail(f"not run: {HOME} names {given}, which holds no veraPDF launcher", pytrace=False)
    return found


@pytest.fixture(scope="module")
def version() -> str:
    return read_pins(PINS.read_text(encoding="utf-8"), platform_key()).version


def test_the_fixtures_hold_golden_sheets() -> None:
    """A moved or emptied fixture folder fails the gate instead of leaving it with nothing to validate."""
    # Every golden sheet in the folder is validated below; BRK-0001 is the one that must always be there.
    assert "BRK-0001.sheet.json" in [path.name for path in GOLDEN]


@pytest.mark.parametrize("profile", PROFILES, ids=lambda profile: profile.name)
@pytest.mark.parametrize("golden", GOLDEN, ids=lambda path: path.name.removesuffix(".sheet.json"))
def test_a_golden_sheet_passes_veraPDF_for_the_profile(  # noqa: N802 - the tool's own name
    layout: Layout, version: str, tmp_path: Path, golden: Path, profile: Profile
) -> None:
    pdf = tmp_path / f"{golden.name.removesuffix('.sheet.json')}.pdf"
    pdf.write_bytes(paint_sheet(json.loads(golden.read_text(encoding="utf-8"))))

    failed = validate(layout, pdf, profile, version)

    assert not failed, "\n".join(failed)


def test_a_pdf_that_is_not_pdf_a_fails_the_gate_with_the_rule_s_id(
    layout: Layout, version: str, tmp_path: Path
) -> None:
    """The gate is no rubber stamp: Typst's default PDF has no PDF/A identification, and veraPDF names that rule."""
    pdf = tmp_path / "plain.pdf"
    pdf.write_bytes(typst.compile(b"hello"))

    failed = validate(layout, pdf, PDF_A_3A, version)

    assert [message.split(" failed:")[0] for message in failed] == [
        "plain.pdf: PDF/A-3a: rule ISO 19005-3:2012 6.6.4-1"
    ]
