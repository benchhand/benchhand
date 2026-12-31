# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The project TOML file kinds of F2 and F6 (bead bhn-yxm1r.4, M1.4, INV-9): where each kind sits in a project, the
valid file that stands in for it until M1.5's ``lamp-fdm`` fixture lands (the fixtures under tests/fixtures/project/),
the loader that reads it, and the oracle every load must meet.

No shape is written here (ADR-0017): the valid files are the M1.3 fixtures, and the oracle asks the published
finding contract and the code registry."""

from __future__ import annotations

import copy
import os
import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import tomlkit
from benchhand_contracts import Finding, violations
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_core.codes import CODES
from benchhand_core.config.load import RETIRED_KEYS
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
PROJECT_CONTRACTS = "https://benchhand.dev/contracts/project/"
SETTINGS_CONTRACT = "https://benchhand.dev/contracts/config/benchhand.schema.json"
DECISION_PATH = "decisions/DR-001-print-the-head-in-petg.md"
SPLIT_ASSEMBLY = '[subassembly.arm]\ntitle = "Arm"\n'
FRONT_MATTER = re.compile(r"\A\+\+\+\r?\n(?P<front>.*?)^\+\+\+(?:\r?\n|\Z)", re.DOTALL | re.MULTILINE)
"""A decision's TOML front matter, between a first line ``+++`` and the next line ``+++`` (design-v8.4 §1)."""


def load_lmp_part(root: Path) -> Loaded[Any]:
    """The part ``LMP-0004``, the part every project of these targets holds."""
    return load_part(root, "LMP-0004")


def load_dr001(root: Path) -> Loaded[Any]:
    """The decision ``DR-001``, the decision every project of these targets holds."""
    return load_decision(root, DECISION_PATH)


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
    contract: str | None = None
    """The ``$id`` of the published contract the kind's document must meet, which says what its loader must refuse."""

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
        load_lmp_part,
        (("title",), ...),
        contract=PROJECT_CONTRACTS + "part.schema.json",
    ),
    Kind(
        "requirements",
        "requirements.toml",
        ("requirements-req-007.toml",),
        load_requirements,
        (("REQ-007", "text"), ...),
        contract=PROJECT_CONTRACTS + "requirements.schema.json",
    ),
    Kind(
        "materials",
        "materials.toml",
        ("materials.toml",),
        load_materials,
        (("petg", "name"), ...),
        contract=PROJECT_CONTRACTS + "materials.schema.json",
    ),
    Kind(
        "interfaces",
        "interfaces.toml",
        ("interfaces.toml",),
        load_interfaces,
        (("IF-001", "kind"), ...),
        contract=PROJECT_CONTRACTS + "interfaces.schema.json",
    ),
    Kind(
        "machines",
        "machines.toml",
        ("machines-h2d.toml",),
        load_machines,
        (("h2d", "nozzle_mm"), "wide"),
        contract=PROJECT_CONTRACTS + "machines.schema.json",
    ),
    Kind(
        "flow",
        "flow.toml",
        ("flow-graph.toml", "flow-checks.toml"),
        load_flow,
        (("stages", 0, "title"), ...),
        contract=PROJECT_CONTRACTS + "flow.schema.json",
    ),
    Kind(
        "assembly",
        "assembly.toml",
        ("assembly-occurrence.toml",),
        load_assembly,
        (("occurrence", "ring-elbow", "pn"), ...),
        contract=PROJECT_CONTRACTS + "assembly.schema.json",
    ),
    Kind(
        "decision",
        DECISION_PATH,
        ("DR-001-print-the-head-in-petg.md",),
        load_dr001,
        (("id",), ...),
        contract=PROJECT_CONTRACTS + "decision.schema.json",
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
        contract=SETTINGS_CONTRACT,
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
    """Why a load doesn't fail closed: it has a model exactly when no error finding stands, and a model has its
    document, so the file loaded or is named. A warning, such as ``settings.retired_key``, keeps the model."""
    problems = []
    errors = [finding for finding in loaded.findings if finding.severity == Severity.error]
    if (loaded.model is not None) != (not errors):
        problems.append(f"model {loaded.model is not None} with {len(errors)} error findings")
    if loaded.model is not None and loaded.document is None:
        problems.append("a model without its document")
    return problems


def refusal_expected(kind: Kind, content: bytes) -> str | None:
    """Why the published rules say a file of ``kind`` holding ``content`` must be refused, None when they don't: a
    file with no bytes is ``record.empty``, one that isn't UTF-8 or TOML can't be parsed, a decision needs its front
    matter between ``+++`` lines, and a document must meet the kind's published contract. Told from the bytes alone,
    with the standard library's TOML parser and the contract, never from what the loader gave. Other refusals, such
    as a nesting past the loaders' depth or a rule the contract can't state, are the loader's to add."""
    if not content:
        return "the file has no bytes"
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        return "the file isn't UTF-8 text"
    if kind.decision:
        front = FRONT_MATTER.match(text)
        if front is None:
            return "the decision has no front matter between +++ lines"
        text = front["front"]
    try:
        document = tomllib.loads(text)
    except (
        ValueError,
        RecursionError,
    ) as refusal:  # TOMLDecodeError is a ValueError, as is an overlong integer
        return f"the file isn't TOML: {type(refusal).__name__}"
    broken = (
        [] if kind.contract is None else list(violations(kind.contract, without_retired_keys(kind, document)))
    )
    if broken:
        return f"the document breaks its contract: {broken[0]}"
    return None


def without_retired_keys(kind: Kind, document: dict[str, Any]) -> dict[str, Any]:
    """``document`` as the contract judges it: for ``benchhand.toml``, each key the settings loader retired left out,
    with a table that holds nothing after that, as the loader leaves them out before its contract check and only
    warns of them (``RETIRED_KEYS``). Any other kind's document as it is."""
    if kind.contract != SETTINGS_CONTRACT:
        return document
    kept = copy.deepcopy(document)
    for parts in RETIRED_KEYS:
        holder: Any = kept
        for step in parts[:-1]:
            holder = holder.get(step) if isinstance(holder, dict) else None
        if isinstance(holder, dict):
            holder.pop(parts[-1], None)
    for name in {str(parts[0]) for parts in RETIRED_KEYS if len(parts) == 2}:
        if kept.get(name) == {}:
            del kept[name]
    return kept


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
