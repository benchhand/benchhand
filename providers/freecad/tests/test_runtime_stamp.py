# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The runtime report from the FreeCAD provider's ``initialize`` to spec 011's provenance stamp (spec 015, FR-033,
FR-050, FR-053, FR-058; research R13).

Each call is the real ``provider.cli`` tool through the registry's chain, with the provenance step asking the real
``ProviderHost``, which starts the FreeCAD provider's own entry point under a stand-in ``freecadcmd``. The stand-in's
``FreeCAD`` module gives the version, and ``freecad_test_addons`` beside it the addons its environment holds. The test
manifest, the tool's arguments and the provider's code are the same for every call, so only the runtime report can
make two stamps differ.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import benchhand
import pytest
from benchhand_contracts import ProvenanceStamp
from benchhand_core.middleware import ChainSlots, PlaceholderBody, ToolRegistry
from benchhand_core.middleware.descriptors import defined_flags
from benchhand_core.middleware.registry import REGISTRY_FILE, REGISTRY_FOLDER
from benchhand_core.tools.provider_cli import provider_cli_body
from freecad_stand_in import (
    CAD_APP,
    ENVIRONMENT_VARIABLE,
    World,
    host_over,
    make_environment,
    make_stand_in,
    private_state,  # noqa: F401 - an autouse fixture
)

MANIFEST = CAD_APP / "freecad-addons.toml"
FLAGS = defined_flags(Path(benchhand.__file__).parent / "flags.yaml")
SHEET_METAL = {
    "url": "https://github.com/shaise/FreeCAD_SheetMetal",
    "commit": "5c2a6d3e9f0b1a4c7d8e2f3a6b9c0d1e4f5a7b8c",
}
FASTENERS = {
    "url": "https://github.com/shaise/FreeCAD_FastenersWB",
    "commit": "e1f0d9c8b7a6958473625140f9e8d7c6b5a49382",
}
OTHER_COMMIT = "0123456789abcdef0123456789abcdef01234567"


@pytest.fixture
def worlds() -> Iterator[list[World]]:
    made: list[World] = []
    yield made
    for world in made:
        world.host.close()


def stamp_of_a_probe(  # noqa: PLR0913 - the session's folder, its worlds, the FreeCAD version and the addons
    root: Path,
    worlds: list[World],
    monkeypatch: pytest.MonkeyPatch,
    version: str = "1.1.4",
    addons: tuple[dict[str, str], ...] = (),
) -> dict[str, Any]:
    """The stamp of one ``provider.cli`` call of ``freecad probe`` in a fresh session, under a stand-in FreeCAD
    ``version``, in the selected environment whose record holds ``addons``."""
    stand_in = make_stand_in(root / "freecad", version)
    monkeypatch.setenv(ENVIRONMENT_VARIABLE, str(make_environment(root / "environment", addons=addons)))
    world = host_over(root / "world", stand_in, manifest=MANIFEST, name="freecad")
    worlds.append(world)
    entries = json.loads((REGISTRY_FOLDER / REGISTRY_FILE).read_bytes())["tools"]
    bodies: dict[str, Any] = {
        entry["descriptor"]["name"]: PlaceholderBody(entry["descriptor"]["name"]) for entry in entries
    }
    bodies["provider.cli"] = provider_cli_body(world.host, cache=root / "cache")
    chain = ToolRegistry.load(bodies, defined_flags=FLAGS, enabled_flags=()).chain(
        ChainSlots(providers=world.host)
    )
    arguments = {"provider": "freecad", "command": "probe", "args": []}
    result = chain.call("provider.cli", json.dumps(arguments).encode(), world.context())
    assert result.payload["coverage"]["status"] == "unknown", result.findings
    return ProvenanceStamp.model_validate(result.provenance).to_wire()


def test_runtime_report_reaches_the_stamp(
    tmp_path: Path, worlds: list[World], monkeypatch: pytest.MonkeyPatch
) -> None:
    stamp = stamp_of_a_probe(tmp_path, worlds, monkeypatch, addons=(SHEET_METAL, FASTENERS))

    (provider,) = stamp["providers"]
    assert (provider["name"], provider["version"]) == ("freecad", "0.0.0")
    assert provider["runtime"] == {"name": "freecad", "version": "1.1.4", "addons": [FASTENERS, SHEET_METAL]}


def test_stamp_follows_the_runtime_report(
    tmp_path: Path, worlds: list[World], monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-053, FR-058: the same arguments, input bytes and provider code in four sessions. Equal reports give equal
    stamps; one other addon commit, or another FreeCAD version, gives a stamp that differs in the runtime report
    only."""
    addons = (SHEET_METAL, FASTENERS)
    moved = (SHEET_METAL, {**FASTENERS, "commit": OTHER_COMMIT})
    first = stamp_of_a_probe(tmp_path / "first", worlds, monkeypatch, addons=addons)
    again = stamp_of_a_probe(tmp_path / "again", worlds, monkeypatch, addons=addons)
    other_commit = stamp_of_a_probe(tmp_path / "commit", worlds, monkeypatch, addons=moved)
    other_version = stamp_of_a_probe(tmp_path / "version", worlds, monkeypatch, "1.1.5", addons)

    assert again == first
    assert other_commit != first
    assert other_version != first
    for changed in (other_commit, other_version):
        assert without_runtime(changed) == without_runtime(first)
    assert other_commit["providers"][0]["runtime"]["addons"] == [
        {**FASTENERS, "commit": OTHER_COMMIT},
        SHEET_METAL,
    ]
    assert other_version["providers"][0]["runtime"]["version"] == "1.1.5"


def without_runtime(stamp: dict[str, Any]) -> dict[str, Any]:
    return {
        **stamp,
        "providers": [{k: v for k, v in each.items() if k != "runtime"} for each in stamp["providers"]],
    }
