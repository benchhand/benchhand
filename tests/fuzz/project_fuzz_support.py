# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The project TOML file kinds of F2 and F6 (bead bhn-yxm1r.4, M1.4, INV-9): where each kind sits in a project, the
valid file that stands in for it until M1.5's ``lamp-fdm`` fixture lands (the fixtures under tests/fixtures/project/),
the loader that reads it, and the oracle every load must meet.

No shape is written here (ADR-0017): the valid files are the M1.3 fixtures, and the oracle asks the published
finding contract and the code registry."""

from __future__ import annotations

import os
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import tomlkit
from benchhand_contracts import Finding, violations
from benchhand_core.codes import CODES
from benchhand_core.project.assembly import load_assembly
from benchhand_core.project.load import (
    Loaded,
    load_decision,
    load_flow,
    load_interfaces,
    load_machines,
    load_materials,
    load_part,
    load_requirements,
)
from benchhand_core.project.settings import CONFIG_FILE, load_project_settings

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "project"
FINDING = "https://benchhand.dev/contracts/common/finding.schema.json"
DECISION_PATH = "decisions/DR-001-print-the-head-in-petg.md"
SPLIT_ASSEMBLY = '[subassembly.arm]\ntitle = "Arm"\n'


@dataclass(frozen=True)
class Kind:
    """One project file kind: its place, its valid files, its loader and one way to break its contract."""

    name: str
    relative: str
    fixtures: tuple[str, ...]
    load: Callable[[Path], Loaded[Any]]
    invalid: tuple[tuple[str | int, ...], Any]
    """The key path whose change makes the first valid file break its contract: ``...`` drops the key."""
    invalid_code: str = "record.schema"
    """The code of each finding that break gives."""
    damage_codes: tuple[tuple[str, str | None], ...] = ()
    """A damage whose finding this kind names otherwise, with its code, or ``None`` where the file still loads: the
    ``benchhand.toml`` loader gives the settings loader's finding, which names a refusal ``settings.*``, for each
    damage but an empty file, which is ``record.empty`` like every other project TOML file."""
    missing_code: str | None = "record.missing"
    """The code of a file that isn't there, or ``None`` where it holds the defaults: ``benchhand.toml`` is optional."""

    @property
    def decision(self) -> bool:
        return self.relative.endswith(".md")

    def code_for(self, damage: str, default: str) -> str | None:
        """The finding code that ``damage`` gives this kind's file, or ``None`` where it still loads."""
        return dict(self.damage_codes).get(damage, default)

    def valid_text(self, index: int = 0) -> str:
        return (FIXTURES / self.fixtures[index]).read_text(encoding="utf-8")


KINDS = [
    Kind(
        "part",
        "parts/LMP-0004/part.toml",
        ("part-fdm.toml", "part-string-parameter.toml"),
        lambda root: load_part(root, "LMP-0004"),
        (("title",), ...),
    ),
    Kind(
        "requirements",
        "requirements.toml",
        ("requirements-req-007.toml",),
        load_requirements,
        (("REQ-007", "text"), ...),
    ),
    Kind("materials", "materials.toml", ("materials.toml",), load_materials, (("petg", "name"), ...)),
    Kind("interfaces", "interfaces.toml", ("interfaces.toml",), load_interfaces, (("IF-001", "kind"), ...)),
    Kind("machines", "machines.toml", ("machines-h2d.toml",), load_machines, (("h2d", "nozzle_mm"), "wide")),
    Kind(
        "flow", "flow.toml", ("flow-graph.toml", "flow-checks.toml"), load_flow, (("stages", 0, "title"), ...)
    ),
    Kind(
        "assembly",
        "assembly.toml",
        ("assembly-occurrence.toml",),
        load_assembly,
        (("occurrence", "ring-elbow", "pn"), ...),
    ),
    Kind(
        "decision",
        DECISION_PATH,
        ("DR-001-print-the-head-in-petg.md",),
        lambda root: load_decision(root, DECISION_PATH),
        (("id",), ...),
    ),
    Kind(
        "config",
        CONFIG_FILE,
        ("benchhand-build-inputs.toml",),
        load_project_settings,
        (("build", "inputs", "font"), 5),
        invalid_code="settings.invalid_value",
        damage_codes=(
            ("truncate", "settings.parse_error"),
            ("directory", "settings.unreadable"),
            ("link-out", "settings.outside_roots"),
            ("fifo", "settings.unreadable"),
        ),
        missing_code=None,
    ),
]
KIND_NAMES = [kind.name for kind in KINDS]
BY_NAME = {kind.name: kind for kind in KINDS}
SPLIT = Kind("assembly-split", "assembly/arm.toml", ("assembly-occurrence.toml",), load_assembly, ((), ...))
"""A file split out of the assembly: damaged like the others, though the assembly loader reads both."""
DAMAGEABLE = [*KINDS, SPLIT]

BODY = "\nThe Markdown body that the fuzzed front matter stands over.\n"


def split_decision(text: str) -> tuple[dict[str, Any], str]:
    """A valid decision file's front matter as a document, and its body."""
    _, front, body = text.split("+++\n", 2)
    return tomllib.loads(front), body


def document_of(kind: Kind, index: int = 0) -> dict[str, Any]:
    """The first valid file of ``kind`` as a document."""
    text = kind.valid_text(index)
    return split_decision(text)[0] if kind.decision else tomllib.loads(text)


def text_of(kind: Kind, document: dict[str, Any]) -> str:
    """``document`` as the file text of ``kind``: a decision gets its front matter between ``+++`` lines."""
    dumped = tomlkit.dumps(document)
    return f"+++\n{dumped}+++\n{BODY}" if kind.decision else dumped


def invalid_text(kind: Kind) -> str:
    """The first valid file of ``kind`` with its one known break."""
    document = document_of(kind)
    steps, change = kind.invalid
    holder: Any = document
    for step in steps[:-1]:
        holder = holder[step]
    if change is ...:
        del holder[steps[-1]]
    else:
        holder[steps[-1]] = change
    return text_of(kind, document)


def plant(root: Path) -> None:
    """A project folder holding the first valid file of every kind, and a split-out assembly file."""
    for kind in KINDS:
        target = root / kind.relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(kind.valid_text(), encoding="utf-8")
    split = root / SPLIT.relative
    split.parent.mkdir(parents=True, exist_ok=True)
    split.write_text(SPLIT_ASSEMBLY, encoding="utf-8")


def write(root: Path, kind: Kind, content: str | bytes) -> None:
    target = root / kind.relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)


def finding_problems(loaded: Loaded[Any]) -> list[str]:
    """What is wrong with the findings of a load: each is a contract finding with a registered code, at the file's
    path (the assembly's findings may name one of its split files)."""
    problems = []
    for finding in loaded.findings:
        if not isinstance(finding, Finding):
            problems.append(f"{finding!r} isn't a Finding")
            continue
        problems += [
            str(each) for each in violations(FINDING, finding.model_dump(mode="json", exclude_none=True))
        ]
        if finding.code not in CODES:
            problems.append(f"{finding.code} isn't a registered code")
        if finding.path != loaded.path and loaded.path != "assembly.toml":
            problems.append(f"{finding.code} is at {finding.path}, not at {loaded.path}")
    return problems


def closure_problems(loaded: Loaded[Any]) -> list[str]:
    """Why a load doesn't fail closed: it has a model exactly when it has no finding, and a model has its document,
    so the file loaded or is named."""
    problems = []
    if (loaded.model is not None) != (not loaded.findings):
        problems.append(f"model {loaded.model is not None} with {len(loaded.findings)} findings")
    if loaded.model is not None and loaded.document is None:
        problems.append("a model without its document")
    return problems


def check_loaded(loaded: Loaded[Any]) -> None:
    """The oracle of every load, whatever the file held: it is a ``Loaded``, its findings are contract findings with
    registered codes, and it fails closed."""
    assert isinstance(loaded, Loaded)
    assert finding_problems(loaded) == []
    assert closure_problems(loaded) == []


Snapshot = dict[str, tuple[str, bytes | str | None]]


def snapshot(*roots: Path) -> Snapshot:
    """Every entry below ``roots`` by path: its kind, and its bytes or its link target, so a loader that writes,
    removes, replaces or follows a link into a write shows. A FIFO's bytes are never read."""
    found: Snapshot = {}
    for root in roots:
        found[str(root)] = ("root", None)
        for folder, names, files in os.walk(root):
            for name in [*names, *files]:
                path = Path(folder, name)
                found[str(path)] = _entry(path)
    return found


def _entry(path: Path) -> tuple[str, bytes | str | None]:
    if path.is_symlink():
        return "link", os.readlink(path)
    if path.is_dir():
        return "folder", None
    if path.is_file():
        return "file", path.read_bytes()
    return "special", None
