# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The runtime report from the FreeCAD provider's ``initialize`` to spec 011's provenance stamp (spec 015, FR-033,
FR-050, FR-053, FR-058; research R13).

Each call is the real ``provider.cli`` tool through the registry's chain, with the provenance step asking the real
``ProviderHost``, which starts the FreeCAD provider's own entry point under a stand-in ``freecadcmd``. The stand-in's
``FreeCAD`` module gives the version. The selected environment is one spec 010's builder built with spec 015's steps
(``build_environment``), so the addons the stamp names are the ones it installed under ``Mod/`` and recorded. The test
manifest, the tool's arguments and the provider's code are the same for every call, so only the runtime report can
make two stamps differ.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from dataclasses import dataclass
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
    ADDONS_FILE,
    CAD_APP,
    ENVIRONMENT_VARIABLE,
    Codeload,
    StandIn,
    World,
    build_environment,
    codeload,  # noqa: F401 - a fixture
    host_over,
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
MOVED_FASTENERS = {**FASTENERS, "commit": OTHER_COMMIT}


@dataclass
class Sessions:
    """The worlds a test opened, closed at its end, and the codeload stand-in its environments' addons come from."""

    worlds: list[World]
    codeload: Codeload
    monkeypatch: pytest.MonkeyPatch


@pytest.fixture
def sessions(codeload: Codeload, monkeypatch: pytest.MonkeyPatch) -> Iterator[Sessions]:  # noqa: F811
    made = Sessions([], codeload, monkeypatch)
    yield made
    for world in made.worlds:
        world.host.close()


def stamp_of_a_probe(
    root: Path,
    sessions: Sessions,
    version: str = "1.1.4",
    addons: tuple[dict[str, str], ...] = (),
    record_from: Path | None = None,
) -> dict[str, Any]:
    """The stamp of one ``provider.cli`` call of ``freecad probe`` in a fresh session, under a stand-in FreeCAD
    ``version``, in the selected environment the builder built with ``addons``. ``record_from``, another built
    environment, has its ``addons.json`` copied over this one's first, as a cache restore of the wrong file would."""
    stand_in = make_stand_in(root / "freecad", version)
    environment = build_environment(root, stand_in, sessions.codeload, addons)
    if record_from is not None:
        shutil.copyfile(record_from / ADDONS_FILE, environment / ADDONS_FILE)
    sessions.monkeypatch.setenv(ENVIRONMENT_VARIABLE, str(environment))
    return stamp_or_findings(root, sessions, stand_in)


def stamp_or_findings(root: Path, sessions: Sessions, stand_in: StandIn) -> dict[str, Any]:
    world = host_over(root / "world", stand_in, manifest=MANIFEST, name="freecad")
    sessions.worlds.append(world)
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
    if result.payload is None:
        return {"findings": [finding.model_dump(mode="json") for finding in result.findings]}
    assert result.payload["coverage"]["status"] == "unknown", result.findings
    return ProvenanceStamp.model_validate(result.provenance).to_wire()


def test_runtime_report_reaches_the_stamp(tmp_path: Path, sessions: Sessions) -> None:
    """The stamp names the addons the builder installed in the selected environment, each at its commit."""
    stamp = stamp_of_a_probe(tmp_path, sessions, addons=(SHEET_METAL, FASTENERS))

    (provider,) = stamp["providers"]
    assert (provider["name"], provider["version"]) == ("freecad", "0.0.0")
    assert provider["runtime"] == {"name": "freecad", "version": "1.1.4", "addons": [FASTENERS, SHEET_METAL]}
    environment = next((tmp_path / "cache" / "envs").glob("[0-9a-f]" * 64))
    for addon, folder in ((SHEET_METAL, "FreeCAD_SheetMetal"), (FASTENERS, "FreeCAD_FastenersWB")):
        assert (
            environment / "Mod" / folder / "InitGui.py"
        ).read_text() == f"# {folder} at {addon['commit']}\n"


def test_a_record_copied_from_another_build_makes_no_stamp(tmp_path: Path, sessions: Sessions) -> None:
    """The selected environment holds Fasteners at one commit, and its ``addons.json`` was replaced by the record of
    a build with another commit: the provider refuses the record, whose key isn't the environment's, and starts
    no provider, so no stamp names the other commit."""
    other = build_environment(
        tmp_path / "other", make_stand_in(tmp_path / "other-freecad"), sessions.codeload, (MOVED_FASTENERS,)
    )

    refused = stamp_of_a_probe(tmp_path / "selected", sessions, addons=(FASTENERS,), record_from=other)

    (finding,) = refused["findings"]
    assert finding["code"] == "infra.provider.exited"
    assert "the environment's addon record" in finding["message"]
    assert "it was written for another environment than its marker names" in finding["message"]
    assert "providers" not in refused


def test_stamp_follows_the_runtime_report(tmp_path: Path, sessions: Sessions) -> None:
    """FR-053, FR-058: the same arguments, input bytes and provider code in four sessions. Equal reports give equal
    stamps; one other addon commit, or another FreeCAD version, gives a stamp that differs in the runtime report
    only."""
    addons = (SHEET_METAL, FASTENERS)
    moved = (SHEET_METAL, MOVED_FASTENERS)
    first = stamp_of_a_probe(tmp_path / "first", sessions, addons=addons)
    again = stamp_of_a_probe(tmp_path / "again", sessions, addons=addons)
    other_commit = stamp_of_a_probe(tmp_path / "commit", sessions, addons=moved)
    other_version = stamp_of_a_probe(tmp_path / "version", sessions, "1.1.5", addons)

    assert again == first
    assert other_commit != first
    assert other_version != first
    for changed in (other_commit, other_version):
        assert without_runtime(changed) == without_runtime(first)
    assert other_commit["providers"][0]["runtime"]["addons"] == [MOVED_FASTENERS, SHEET_METAL]
    assert other_version["providers"][0]["runtime"]["version"] == "1.1.5"


def without_runtime(stamp: dict[str, Any]) -> dict[str, Any]:
    return {
        **stamp,
        "providers": [{k: v for k, v in each.items() if k != "runtime"} for each in stamp["providers"]],
    }
