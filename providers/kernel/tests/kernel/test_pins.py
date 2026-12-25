# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The pins of the build123d environment and bd_warehouse's row audit (spec 016, FR-009; CAD D-10, bead bhn-s63).

`task kernel-test -- build123d providers/kernel/tests/kernel/test_pins.py` runs it in the environment built from
kernel-build123d's lock. bd_warehouse 0.4.0 has two bad hex-nut rows. The audit pins what is wrong today, so a
release that fixes a row fails here and the override for it goes, and overrides each row with the ISO 4035 value to
check what a part gets from the corrected row. The fragment generators over bd_warehouse belong to list item 33."""

from __future__ import annotations

import csv
import importlib.metadata
import os
import tomllib
from collections.abc import Iterator
from importlib import resources

import pytest
from repo_support import CHECKOUT

pytestmark = pytest.mark.skipif(
    os.environ.get("BENCHHAND_KERNEL_SUITE") != "build123d",
    reason="bd_warehouse and bd_materials are in the build123d environment only",
)

MANIFEST = CHECKOUT / "providers" / "kernel" / "manifests" / "kernel-build123d.toml"
THIN = "iso4035"
"""The thin (jam) nut of bd_warehouse's HexNut, the type of both bad rows. A corner chamfer takes the box across
the corners a little under s / cos(30 deg), so the tests read its size as bd_warehouse builds it."""


@pytest.fixture
def hex_nut() -> Iterator[type]:
    from bd_warehouse.fastener import HexNut

    yield HexNut


@pytest.fixture
def overridden(hex_nut: type, monkeypatch: pytest.MonkeyPatch) -> type:
    """HexNut with its two bad rows replaced by ISO 4035's: M3 is keyed M3-0.5 with m 1.8 and s 5.5, and M14's
    across flats is 21, as ISO 4032 and 4033 give it."""
    data = hex_nut.fastener_data  # type: ignore[attr-defined]
    monkeypatch.delitem(data, "M3-0.45")
    monkeypatch.setitem(data, "M3-0.5", {**data["M3-0.5"], "iso4035:m": "1.8", "iso4035:s": "5.5"})
    monkeypatch.setitem(data, "M14-2", {**data["M14-2"], "iso4035:s": "21"})
    return hex_nut


def test_the_environment_holds_bd_warehouse_0_4_0_and_bd_materials_0_2_6_as_the_manifest_records() -> None:
    environment = tomllib.loads(MANIFEST.read_text(encoding="utf-8"))["environment"]

    assert importlib.metadata.version("bd_warehouse") == "0.4.0"
    assert importlib.metadata.version("bd_materials") == "0.2.6"
    assert {"bd_warehouse==0.4.0", "bd_materials==0.2.6"} <= set(environment["dependencies"])


def test_bd_warehouse_0_4_0_keys_the_m3_thin_nut_under_the_wrong_pitch(hex_nut: type) -> None:
    data = hex_nut.fastener_data  # type: ignore[attr-defined]

    assert (data["M3-0.45"]["iso4035:m"], data["M3-0.45"]["iso4035:s"]) == ("1.8", "5.5")
    assert (data["M3-0.5"]["iso4035:m"], data["M3-0.5"]["iso4035:s"]) == ("", "")
    with pytest.raises(ValueError, match=r"M3-0\.5 invalid"):
        hex_nut("M3-0.5", THIN)  # type: ignore[call-arg]


def test_bd_warehouse_0_4_0_gives_the_m14_thin_nut_22_across_flats_and_the_other_two_types_21(
    hex_nut: type,
) -> None:
    data = hex_nut.fastener_data["M14-2"]  # type: ignore[attr-defined]

    assert (data["iso4032:s"], data["iso4033:s"], data["iso4035:s"]) == ("21", "21", "22")
    assert hex_nut("M14-2", THIN).nut_data["s"] == 22.0  # type: ignore[call-arg]


def test_the_overridden_m3_row_builds_the_thin_nut_at_its_iso_4035_size(overridden: type) -> None:
    nut = overridden("M3-0.5", THIN)  # type: ignore[call-arg]
    box = nut.bounding_box().size

    assert nut.nut_data == {"m": 1.8, "s": 5.5}
    assert (round(box.X, 4), round(box.Y, 4), round(box.Z, 4)) == (6.3489, 5.5, 1.8)


def test_the_overridden_m14_row_builds_the_thin_nut_at_21_across_flats(overridden: type) -> None:
    nut = overridden("M14-2", THIN)  # type: ignore[call-arg]
    box = nut.bounding_box().size

    assert nut.nut_data == {"m": 7.0, "s": 21.0}
    assert (round(box.X, 4), round(box.Y, 4), round(box.Z, 4)) == (24.2467, 21.0, 7.0)


def test_the_override_leaves_every_other_hex_nut_row_as_bd_warehouse_ships_it(overridden: type) -> None:
    with (
        resources.files("bd_warehouse").joinpath("data/hex_nut_parameters.csv").open(encoding="utf-8") as file
    ):
        shipped = {row.pop("Size"): row for row in csv.DictReader(file)}
    data = overridden.fastener_data  # type: ignore[attr-defined]

    assert set(data) == set(shipped) - {"M3-0.45"}
    assert {size: row for size, row in data.items() if size not in {"M3-0.5", "M14-2"}} == {
        size: row for size, row in shipped.items() if size not in {"M3-0.45", "M3-0.5", "M14-2"}
    }
    assert overridden("M3-0.5", "iso4032").nut_data == {"m": 2.4, "s": 5.5}  # type: ignore[call-arg]
    assert overridden("M14-2", "iso4032").nut_data == {"m": 12.8, "s": 21.0}  # type: ignore[call-arg]
