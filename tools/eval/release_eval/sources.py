# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The source items of the eval inventory (spec 017 FR-006 to FR-008, research R13).

Every item comes from a file inside the checkout: the specs, the design plan, the issue register and the
prototype's tests under ``reference/``. Nothing outside the checkout is read."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

SCHEMA_VERSION = 1
SPEC_NUMBERS = range(1, 17)
"""The specs the inventory covers: specs/001-* to specs/016-*."""
DESIGN_PLAN_FILE = "docs/design-plan.md"
DESIGN_PLAN_SECTION = "## Verification"
REGISTER_FILE = "docs/migration/issue-register.yaml"
SKILLS_DIR = "reference/skills"
GAP_SKILLS = ("cad-review-dfm", "cad-review-mech")
"""The prototype skills that have no test under reference/: each is one report-only gap item."""

SourceItem = dict[str, Any]

_KIND_FILES = {"register": "register", "design-plan": "design-plan", "skill": "skills"}
"""The file of each item that belongs to no spec."""

_HEADING = re.compile(r"^(#{1,6}) (.*)")
_STORY = re.compile(r"^User Story (\d+)\b")
_SCENARIO = re.compile(r"^(\d+)\. (\*\*Given\*\*.*)")
_REQUIREMENT = re.compile(r"^- (\*\*((?:FR|SC)-\d{3})\*\*.*)")
_BULLET = re.compile(r"^\s*- (.*)")
_EDGE_CASES = "Edge Cases"
_HISTORY = re.compile(r"History(?:, superseded by [^\s:]+)?:")
"""The start of a History note: `History:`, or `History, superseded by X:` (spec 004 SC-009)."""
_BREAK = re.compile(r"\n\s*(?:- |\n)")
"""A blank line or the next list item ends a History note wherever it is."""
_SENTENCE_END = re.compile(r'\.("?)(?=\s+[A-Z(]|\s*$)')
"""A full stop, with the closing quote after it, before a capital, an opening bracket or the end of the text."""


class InventoryError(Exception):
    """A source file is missing, or two items share an id."""


@dataclass(frozen=True)
class Block:
    """A paragraph or list item of a Markdown file: a line at column 0 and the indented lines under it."""

    line: int
    text: str


def build_inventory(root: Path) -> dict[str, Any]:
    """The whole inventory document, read from the files under `root`."""
    items = [
        *(item for number in SPEC_NUMBERS for item in spec_items(root, number)),
        *register_items(root),
        *design_plan_items(root),
        *skill_items(root),
    ]
    _reject_duplicate_ids(items)
    return {"schema_version": SCHEMA_VERSION, "summary": summarise(items), "items": items}


def dump_inventory(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def split_inventory(data: dict[str, Any]) -> dict[str, str]:
    """The inventory as one file per group, as ``{file name: text}``: one for each spec, then ``design-plan``,
    ``register`` and ``skills``. Each file is a whole inventory document of its own items, so a change to one
    spec only touches that spec's file. The names and the items inside are sorted by group and source order."""
    groups: dict[str, list[SourceItem]] = {}
    for item in data["items"]:
        source = item["source"]
        groups.setdefault(source.get("spec") or _KIND_FILES[source["kind"]], []).append(item)
    return {
        f"{name}.json": dump_inventory(
            {"schema_version": data["schema_version"], "summary": summarise(items), "items": items}
        )
        for name, items in sorted(groups.items())
    }


def read_inventory(root: Path, folder: str) -> dict[str, Any]:
    """The committed files of `folder` merged back into one inventory document, in file-name order."""
    files = sorted((root / folder).glob("*.json"))
    if not files:
        raise InventoryError(f"{folder} has no inventory files")
    parts = [json.loads(file.read_text(encoding="utf-8")) for file in files]
    items = [item for part in parts for item in part["items"]]
    return {"schema_version": SCHEMA_VERSION, "summary": summarise(items), "items": items}


def summarise(items: list[SourceItem]) -> dict[str, Any]:
    """The counts the plan's table and the register check read: per spec, and per kind."""
    kinds = Counter(item["source"]["kind"] for item in items)
    specs: dict[str, Counter[str]] = {}
    for item in items:
        spec = item["source"].get("spec")
        if spec:
            specs.setdefault(spec, Counter())[item["source"]["kind"]] += 1
    return {
        "total": len(items),
        "by_kind": dict(sorted(kinds.items())),
        "specs": {
            spec: {
                "stories": counts["user-story"],
                "scenarios": counts["acceptance-scenario"],
                "edge_cases": counts["edge-case"],
                "frs": counts["fr"],
                "scs": counts["sc"],
            }
            for spec, counts in sorted(specs.items())
        },
    }


def _reject_duplicate_ids(items: list[SourceItem]) -> None:
    twice = sorted(id_ for id_, count in Counter(item["id"] for item in items).items() if count > 1)
    if twice:
        raise InventoryError("item ids used twice: " + ", ".join(twice))


def _read(root: Path, relative: str) -> str:
    path = root / relative
    if not path.is_file():
        raise InventoryError(f"{relative} is missing")
    return path.read_text(encoding="utf-8")


@dataclass(frozen=True)
class Origin:
    """Where an item comes from: its kind, file and line (None for a gap item), reference and spec number."""

    kind: str
    file: str | None
    line: int | None
    ref: str
    spec: str | None = None


def make_item(item_id: str, origin: Origin, text: str, *, report_only: bool = False) -> SourceItem:
    """One source item; `text` is hashed as given, so the caller cuts any History part first."""
    source: dict[str, Any] = {
        "kind": origin.kind,
        "file": origin.file,
        "line": origin.line,
        "ref": origin.ref,
        "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "text": text,
    }
    if origin.spec is not None:
        source["spec"] = origin.spec
    return {"id": item_id, "source": source, "report_only": report_only}


def normalise(text: str) -> str:
    return " ".join(text.split())


def cut_history(raw: str) -> str:
    """The text without its History notes, which is where an item's old wording lives; whitespace collapsed.

    The note goes with or without a `Superseded by` marker before it, and the current text after it stays."""
    kept: list[str] = []
    rest = raw
    while found := _HISTORY.search(rest):
        kept.append(rest[: found.start()])
        rest = rest[found.start() + _history_note_length(rest[found.start() :]) :]
    kept.append(rest)
    return normalise("".join(kept))


def _history_note_length(note: str) -> int:
    """How far a note that starts with a History marker runs. A quoted note ends at its first sentence end outside a
    quote; an unquoted note runs on. Either stops at a blank line or the next list item."""
    stop = _BREAK.search(note)
    limit = stop.start() if stop else len(note)
    marker = _HISTORY.match(note)
    if not marker or not note[marker.end() :].lstrip().startswith('"'):
        return limit
    for end in _SENTENCE_END.finditer(note, 0, limit):
        quotes = note.count('"', 0, end.start()) + len(end.group(1))
        if quotes % 2 == 0:
            return end.end()
    return limit


def blocks(text: str) -> Iterator[Block]:
    """Split Markdown into blocks: a line at column 0 with the blank and indented lines that follow it."""
    current: list[str] = []
    start = 0
    for number, line in enumerate(text.splitlines(), start=1):
        if line and not line[0].isspace():
            if current:
                yield Block(start, "\n".join(current))
            current, start = [line], number
        elif current:
            current.append(line)
    if current:
        yield Block(start, "\n".join(current))


@dataclass(frozen=True)
class Label:
    """The id (without the spec prefix), kind and reference of a spec item."""

    local_id: str
    kind: str
    ref: str


class _SpecReader:
    """Walks the blocks of one spec in order, keeping the story and section the next block belongs to."""

    def __init__(self, number: str, file: str) -> None:
        self.number = number
        self.file = file
        self.story: str | None = None
        self.in_edge_cases = False
        self.edge_cases = 0

    def item(self, block: Block) -> SourceItem | None:
        first = block.text.split("\n", 1)[0]
        if match := _HEADING.match(first):
            return self._heading(block, match)
        if match := _REQUIREMENT.match(first):
            label = Label(match[2], match[2][:2].lower(), match[2])
            return self._made(label, block, cut_history(block.text)[2:])
        if self.story and (match := _SCENARIO.match(first)):
            label = Label(
                f"US{self.story}-AS{match[1]}", "acceptance-scenario", f"US{self.story} scenario {match[1]}"
            )
            return self._made(label, block, cut_history(match[2] + block.text[len(first) :]))
        if self.in_edge_cases and first.startswith("- "):
            return self._edge_case(block)
        return None

    def _heading(self, block: Block, match: re.Match[str]) -> SourceItem | None:
        if len(match[1]) > 3:
            return None
        self.story = None
        self.in_edge_cases = match[2] == _EDGE_CASES
        story = _STORY.match(match[2])
        if story is None:
            return None
        self.story = story[1]
        return self._made(Label(f"US{story[1]}", "user-story", f"US{story[1]}"), block, match[2])

    def _edge_case(self, block: Block) -> SourceItem:
        self.edge_cases += 1
        text = cut_history(block.text)[2:]
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        label = Label(f"EDGE-{self.edge_cases}-{digest[:6]}", "edge-case", f"edge case {self.edge_cases}")
        return self._made(label, block, text)

    def _made(self, label: Label, block: Block, text: str) -> SourceItem:
        origin = Origin(label.kind, self.file, block.line, label.ref, self.number)
        return make_item(f"S{self.number}-{label.local_id}", origin, text)


def spec_items(root: Path, number: int) -> Iterator[SourceItem]:
    """The user stories, acceptance scenarios, edge cases, FRs and SCs of specs/<number>-*/spec.md."""
    prefix = f"{number:03d}-"
    folders = sorted(
        path.name for path in (root / "specs").iterdir() if path.is_dir() and path.name.startswith(prefix)
    )
    if len(folders) != 1:
        raise InventoryError(f"specs/{prefix}* must be one folder, found {len(folders)}")
    file = f"specs/{folders[0]}/spec.md"
    reader = _SpecReader(f"{number:03d}", file)
    for block in blocks(_read(root, file)):
        if item := reader.item(block):
            yield item


def register_items(root: Path) -> Iterator[SourceItem]:
    """One item per issue of the register, with the line of its id and its title as the text."""
    document = yaml.compose(_read(root, REGISTER_FILE))
    issues = _mapping_value(document, "issues")
    for issue in issues.value:
        issue_id = _mapping_value(issue, "id")
        title = _mapping_value(issue, "title")
        origin = Origin("register", REGISTER_FILE, issue_id.start_mark.line + 1, issue_id.value)
        yield make_item(f"R-{issue_id.value}", origin, normalise(title.value))


def _mapping_value(node: yaml.Node, key: str) -> Any:
    for key_node, value_node in node.value:
        if key_node.value == key:
            return value_node
    raise InventoryError(f"{REGISTER_FILE}: an entry has no `{key}`")


def design_plan_items(root: Path) -> Iterator[SourceItem]:
    """One item per bullet, at any depth, of the design plan's Verification section."""
    bullets: list[tuple[int, list[str]]] = []
    in_section = False
    for number, line in enumerate(_read(root, DESIGN_PLAN_FILE).splitlines(), start=1):
        if line.startswith("## "):
            in_section = line.strip() == DESIGN_PLAN_SECTION
        elif in_section and (match := _BULLET.match(line)):
            bullets.append((number, [match[1]]))
        elif in_section and bullets and line.strip():
            bullets[-1][1].append(line)
    for position, (number, lines) in enumerate(bullets, start=1):
        origin = Origin("design-plan", DESIGN_PLAN_FILE, number, f"bullet {position}")
        yield make_item(f"D-VER-{position:02d}", origin, normalise(" ".join(lines)))


def skill_items(root: Path) -> Iterator[SourceItem]:
    """One item per test module of each prototype skill, and a report-only item per skill with none."""
    skills = root / SKILLS_DIR
    names = sorted({*GAP_SKILLS, *(path.name for path in skills.iterdir() if path.is_dir())})
    for name in names:
        modules = sorted((skills / name / "tests").glob("test_*.py"))
        for module in modules:
            relative = module.relative_to(root).as_posix()
            yield make_item(f"P-{name}-{module.stem}", Origin("skill", relative, 1, module.stem), relative)
        if not modules and name in GAP_SKILLS:
            text = f"{name} has no test under {SKILLS_DIR}/"
            yield make_item(f"P-{name}", Origin("skill", None, None, name), text, report_only=True)
