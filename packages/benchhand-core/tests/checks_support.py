# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Shared setup of the build-check tests: the lamp-fdm fixture's parts through the production loaders, a flow file
from TOML text, and a stub FDM process that expects two checks of each of its parts."""

from __future__ import annotations

from pathlib import Path

from benchhand_contracts.models.project.flow_schema import FlowFile
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_core.checks.expected import CheckRegistry
from benchhand_core.project.load import FLOW, judge, load_part

LAMP_FDM = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "lamp-fdm"
PARTS = ("LMP-0001", "LMP-0003", "LMP-0004", "LMP-0008", "LMP-0009", "LMP-0010")

# The check list of M1.3's FlowFile example, which the lamp-fdm fixture's flow.toml extends.
EXAMPLE_BUILD = ["readback", "features_present", "no_interference", "mass_target", "fdm.*"]


def lamp_parts() -> dict[str, PartFile]:
    loaded = {pn: load_part(LAMP_FDM, pn) for pn in PARTS}
    assert all(each.model is not None for each in loaded.values())
    return {pn: each.model for pn, each in loaded.items() if each.model is not None}


def flow(text: str) -> FlowFile:
    loaded = judge("flow.toml", text, FLOW)
    assert loaded.model is not None, loaded.findings
    return loaded.model


def lamp_flow() -> FlowFile:
    """lamp-fdm's own flow.toml, through the production loader."""
    return flow((LAMP_FDM / "flow.toml").read_text(encoding="utf-8"))


def build_list(*entries: str, release: tuple[str, ...] = ("outputs_present",)) -> FlowFile:
    """A flow file with the given [build] list and [release] list."""
    quoted = ", ".join(f'"{entry}"' for entry in entries)
    released = ", ".join(f'"{entry}"' for entry in release)
    return flow(f"[build]\nchecks = [{quoted}]\n\n[release]\nchecks = [{released}]\n")


def fdm_registry() -> CheckRegistry:
    def expects(part: PartFile) -> list[str]:
        return ["fdm.enclosure", "fdm.min_feature"]

    return CheckRegistry(processes={"fdm": expects})
