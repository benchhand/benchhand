# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Shared setup of the build-check tests: the lamp-fdm fixture's parts and assembly through the production loaders, a
flow file from TOML text, a stub FDM process that expects two checks of each of its parts, and a fresh build tree."""

from __future__ import annotations

import tempfile
from pathlib import Path

from benchhand_contracts.models.project.flow_schema import FlowFile
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_core.checks.expected import CheckRegistry, Record
from benchhand_core.project.assembly import load_assembly
from benchhand_core.project.load import FLOW, judge, load_interfaces, load_part
from repo_support import CHECKOUT

LAMP_FDM = CHECKOUT / "tests" / "fixtures" / "lamp-fdm"
PARTS = ("LMP-0001", "LMP-0003", "LMP-0004", "LMP-0008", "LMP-0009", "LMP-0010")

# The check list of M1.3's FlowFile example, which the lamp-fdm fixture's flow.toml extends.
EXAMPLE_BUILD = ["readback", "features_present", "no_interference", "mass_target", "fdm.*"]


def lamp_parts(root: Path = LAMP_FDM) -> dict[str, PartFile]:
    loaded = {pn: load_part(root, pn) for pn in PARTS}
    assert all(each.model is not None for each in loaded.values())
    return {pn: each.model for pn, each in loaded.items() if each.model is not None}


def lamp_record(root: Path = LAMP_FDM) -> Record:
    """lamp-fdm's parts, its assembly, with the revolute head tilt J-003 and six occurrences, and its interfaces,
    whose ends name features; ``root`` names a copy of it, such as lamp-fdm-fea."""
    assembly = load_assembly(root)
    assert assembly.model is not None, assembly.findings
    interfaces = load_interfaces(root)
    assert interfaces.model is not None, interfaces.findings
    return Record(lamp_parts(root), assembly.model, interfaces.model.root)


def flow(text: str) -> FlowFile:
    loaded = judge("flow.toml", text, FLOW)
    assert loaded.model is not None, loaded.findings
    return loaded.model


def lamp_flow(*, leave: str | None = None) -> FlowFile:
    """lamp-fdm's own flow.toml, through the production loader, with the entry ``leave`` taken out of its
    ``[build]`` list."""
    text = (LAMP_FDM / "flow.toml").read_text(encoding="utf-8")
    if leave is not None:
        entry = f'  "{leave}",\n'
        assert entry in text
        text = text.replace(entry, "")
    return flow(text)


def build_list(*entries: str, release: tuple[str, ...] = ("outputs_present",)) -> FlowFile:
    """A flow file with the given [build] list and [release] list."""
    quoted = ", ".join(f'"{entry}"' for entry in entries)
    released = ", ".join(f'"{entry}"' for entry in release)
    return flow(f"[build]\nchecks = [{quoted}]\n\n[release]\nchecks = [{released}]\n")


def fdm_registry() -> CheckRegistry:
    def expects(pn: str, part: PartFile) -> dict[str, str | None]:
        return dict.fromkeys(["fdm.enclosure", "fdm.min_feature"])

    return CheckRegistry(processes={"fdm": expects})


def fresh_tree(root: Path) -> Path:
    """A build tree for one run: ``root`` itself, made when missing, while it holds nothing, else a new folder in it.
    The run writes each output create-only, as into a job's fresh directory, so a second run needs a tree of its own."""
    root.mkdir(parents=True, exist_ok=True)
    return root if not any(root.iterdir()) else Path(tempfile.mkdtemp(dir=root))
