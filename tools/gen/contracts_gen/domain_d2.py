# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""D2 diagrams of the domain model (``domain.py``).

The model is split per contract into *aggregates*: a root class plus the classes only it owns, meaning the
classes reached through compositions and union branches whose every parent sits in the same aggregate. A
class held from two aggregates, or from none, roots one of its own. An aggregate over ``MAX_DIAGRAM_NODES``
sheds its largest subtrees that fit, so none does. A diagram then packs the aggregates of one contract that
belong together, up to the same bound, each in a container named after its root; a class defined elsewhere
is a grey stub that links to the diagram that owns it.

Every class is in exactly one diagram. ``render_diagram`` writes the D2 of one, ``render_overview`` the
overview of the record contracts, and ``CLASSES_D2`` holds the colours the diagrams import. ``render_d2``
lays a diagram out with ``d2 --layout elk``, which this module pins to ``D2_VERSION``; the same source and
version give the same SVG bytes, so the SVGs are committed and checked for drift.

Each diagram is laid out twice, as ``<name>.svg`` and ``<name>.dark.svg``. The dark one has the same layout
in the colours of ``CLASSES_DARK_D2``, and its links name the dark SVGs (``dark_source``). The docs site shows
the one that matches its theme toggle; D2's own ``--dark-theme`` follows the OS setting, not the toggle.

D2 draws nothing a screen reader can read, so a diagram also yields its text alternative from the same
model: ``relationship_rows`` and ``overview_rows`` list every arrow as a row, ``diagram_caption`` and
``overview_caption`` name the diagram and describe it, and ``render_d2`` writes the caption into the SVG as
its ``<title>`` and ``<desc>``. Node types differ by more than colour: a table's header names its type, and
the overview's documents and libraries have different shapes.
"""

from __future__ import annotations

import hashlib
import os
import posixpath
import re
import subprocess
from collections import Counter, deque
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

from .domain import ClassNode, DomainModel, Relation, class_id

D2_VERSION = "0.9.0"
D2_LAYOUT = "elk"
D2_PAD = 40
RENDER_TIMEOUT_SECONDS = 300
RENDER_VARIABLES = ("SCALE",)
"""Variables outside the ``D2_`` prefix that change a render."""
D2_COMMAND = "d2"
CLASSES_FILE = "classes.d2"
CLASSES_DARK_FILE = "classes-dark.d2"
DARK_SVG_SUFFIX = ".dark.svg"
OVERVIEW_FILE = "overview"
MAX_DIAGRAM_NODES = 12
"""The classes one diagram owns, stubs not counted."""
SMALL_AGGREGATE = 3
"""An aggregate this small, with no relation to a diagram that has room, shares a diagram with its kind."""
MAX_TYPE_CHARS = 60
"""A table cell holds one line, so a longer type, such as an enum of many values, is cut here and ends in an ellipsis."""
CAPTION_TITLE_ID = "diagram-title"
CAPTION_DESC_ID = "diagram-desc"
OVERVIEW_GROUP = "record"
"""The contract directory whose documents and libraries the overview shows."""

_VERSION_PATTERN = re.compile(r"^v?(\d+\.\d+\.\d+\S*)$")
_CLASSES_IMPORT = re.compile(rf"^(\.\.\.@(?:\.\./)*){CLASSES_FILE.removesuffix('.d2')}$", re.MULTILINE)
_SVG_LINK = re.compile(r'^(\s*link: ".*)\.svg"$', re.MULTILINE)

CLASSES_D2 = """\
# The colours of every diagram, set once. A sql_table takes its header from `fill` and its body from `stroke`.
# Colour is never the only cue: a table's header names its type, the overview's documents and libraries are
# different shapes, a stub has a dashed border, and the line styles tell the relations apart.
classes: {
  document: { style: { fill: "#1d4ed8"; stroke: "#eff6ff"; font-color: "#ffffff" } }
  owned: { style: { fill: "#0f766e"; stroke: "#f0fdfa"; font-color: "#ffffff" } }
  union: { style: { fill: "#7c3aed"; stroke: "#f5f3ff"; font-color: "#ffffff" } }
  overview_document: {
    shape: page
    style: { fill: "#1d4ed8"; stroke: "#1e3a8a"; font-color: "#ffffff"; font-size: 20 }
  }
  overview_library: {
    shape: package
    style: { fill: "#b45309"; stroke: "#78350f"; font-color: "#ffffff"; font-size: 20 }
  }
  stub: {
    style: { fill: "#e5e7eb"; stroke: "#9ca3af"; font-color: "#4b5563"; font-size: 14; stroke-dash: 2 }
  }
  aggregate: {
    style: { fill: "#f8fafc"; stroke: "#94a3b8"; stroke-dash: 3; font-size: 22; font-color: "#334155" }
  }
  composition: { style: { stroke: "#334155"; stroke-width: 2 } }
  association: { style: { stroke: "#6b7280"; stroke-dash: 4 } }
  inheritance: {
    style: { stroke: "#7c3aed"; stroke-width: 2 }
    target-arrowhead: { shape: triangle; style: { filled: false } }
  }
  reference: { style: { stroke: "#64748b" } }
}
"""

CLASSES_DARK_D2 = """\
# The colours of every diagram's dark render, on the docs site's navy: the same classes as classes.d2, and the
# theme's own colours (the ground, table rows, edge labels) overridden to the site's dark tokens.
vars: {
  d2-config: {
    theme-overrides: {
      N1: "#e6edf5"
      N2: "#a6b5c8"
      N3: "#a6b5c8"
      N4: "#647b98"
      N5: "#223a57"
      N6: "#12243a"
      N7: "#0c1a2c"
      B1: "#e6edf5"
      B2: "#8fc3ff"
      B3: "#647b98"
      B4: "#223a57"
      B5: "#12243a"
      B6: "#12243a"
      AA2: "#ffc58f"
      AA4: "#223a57"
      AA5: "#12243a"
      AB4: "#223a57"
      AB5: "#12243a"
    }
  }
}
classes: {
  document: { style: { fill: "#1d4ed8"; stroke: "#12243a"; font-color: "#ffffff" } }
  owned: { style: { fill: "#0f766e"; stroke: "#12243a"; font-color: "#ffffff" } }
  union: { style: { fill: "#7c3aed"; stroke: "#12243a"; font-color: "#ffffff" } }
  overview_document: {
    shape: page
    style: { fill: "#1d4ed8"; stroke: "#8fc3ff"; font-color: "#ffffff"; font-size: 20 }
  }
  overview_library: {
    shape: package
    style: { fill: "#b45309"; stroke: "#ffc58f"; font-color: "#ffffff"; font-size: 20 }
  }
  stub: {
    style: { fill: "#12243a"; stroke: "#647b98"; font-color: "#a6b5c8"; font-size: 14; stroke-dash: 2 }
  }
  aggregate: {
    style: { fill: "#0c1a2c"; stroke: "#647b98"; stroke-dash: 3; font-size: 22; font-color: "#a6b5c8" }
  }
  composition: { style: { stroke: "#e6edf5"; stroke-width: 2 } }
  association: { style: { stroke: "#a6b5c8"; stroke-dash: 4 } }
  inheritance: {
    style: { stroke: "#c4a7ff"; stroke-width: 2 }
    target-arrowhead: { shape: triangle; style: { filled: false } }
  }
  reference: { style: { stroke: "#a6b5c8" } }
}
"""


class D2VersionError(RuntimeError):
    """The installed D2 is not the pinned one, or isn't there."""


def parse_d2_version(output: str) -> str:
    """The whole version in the output of ``d2 --version``: ``0.9.0`` for ``v0.9.0``, ``0.9.0-rc.1`` for a prerelease."""
    found = _VERSION_PATTERN.match(output.strip())
    if not found:
        raise D2VersionError(f"can't read a D2 version from {output!r}")
    return found.group(1)


def check_d2_version(output: str | None = None) -> None:
    """Refuse any D2 but ``D2_VERSION``: its layout is part of the output. ``output`` stands in for ``d2 --version``."""
    if output is None:
        try:
            output = subprocess.run(
                [D2_COMMAND, "--version"], capture_output=True, text=True, check=True, timeout=30
            ).stdout
        except (OSError, subprocess.SubprocessError) as error:
            raise D2VersionError(f"can't run `{D2_COMMAND} --version`: {error}") from error
    found = parse_d2_version(output)
    if found != D2_VERSION:
        raise D2VersionError(f"D2 {found} is installed, and the diagrams are pinned to D2 {D2_VERSION}")


def render_env(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment D2 renders in: ``environ`` without the variables that change a render.

    D2 reads each flag from a ``D2_*`` variable (theme, sketch, fonts, layout, padding, bundling) and the
    scale from ``SCALE``; a developer's own setting must not reach the committed SVGs.
    """
    source = os.environ if environ is None else environ
    return {
        name: value
        for name, value in source.items()
        if not name.startswith("D2_") and name not in RENDER_VARIABLES
    }


def render_d2(source: Path, target: Path, caption: Caption | None = None, *, dark: bool = False) -> bytes:
    """Lay ``source`` out with ELK into ``target``; return the SVG, titled and described when ``caption`` is given.

    With ``dark``, D2 reads ``dark_source`` of the source from stdin, in the source's directory so that its
    import of the dark classes resolves.
    """
    if dark:
        source_arg, stdin, cwd = "-", dark_source(source.read_text(encoding="utf-8")), source.parent
    else:
        source_arg, stdin, cwd = str(source), None, None
    command = [D2_COMMAND, "--layout", D2_LAYOUT, "--pad", str(D2_PAD), source_arg, str(target.resolve())]
    result = subprocess.run(
        command,
        input=stdin,
        capture_output=True,
        text=True,
        timeout=RENDER_TIMEOUT_SECONDS,
        check=False,
        env=render_env(),
        cwd=cwd,
    )
    if result.returncode:
        raise RuntimeError(f"d2 failed on {source}:\n{result.stderr}")
    if caption is not None:
        target.write_bytes(add_caption(target.read_bytes(), caption))
    return target.read_bytes()


def dark_source(text: str) -> str:
    """``text``, a diagram's D2, for the dark render: it imports ``CLASSES_DARK_FILE``, and each link names a dark SVG."""
    text = _CLASSES_IMPORT.sub(rf"\g<1>{CLASSES_DARK_FILE.removesuffix('.d2')}", text)
    return _SVG_LINK.sub(rf'\g<1>{DARK_SVG_SUFFIX}"', text)


def dark_svg(svg: Path) -> Path:
    """The dark render beside ``svg``: ``01-part.dark.svg`` for ``01-part.svg``."""
    return svg.with_name(svg.name.removesuffix(".svg") + DARK_SVG_SUFFIX)


@dataclass(frozen=True)
class Caption:
    """The text alternative of a diagram: a short name, and a description that spells out its arrows."""

    title: str
    description: str


def add_caption(svg: bytes, caption: Caption) -> bytes:
    """``svg`` with ``role="img"``, a ``<title>`` and a ``<desc>`` on its outermost element.

    D2 writes none of them. The ``<title>`` and ``<desc>`` are the element's first children, where an
    assistive technology looks, and ``aria-labelledby`` names both.
    """
    text = svg.decode("utf-8")
    start = text.index("<svg ")
    end = text.index(">", start)
    labelled = f' role="img" aria-labelledby="{CAPTION_TITLE_ID} {CAPTION_DESC_ID}"'
    children = (
        f'<title id="{CAPTION_TITLE_ID}">{escape(caption.title)}</title>'
        f'<desc id="{CAPTION_DESC_ID}">{escape(caption.description)}</desc>'
    )
    return (text[:end] + labelled + ">" + children + text[end + 1 :]).encode("utf-8")


# --- aggregates and diagrams


@dataclass(frozen=True)
class Aggregate:
    root: str
    members: tuple[str, ...]
    """Class ids, the root included, in model order."""


@dataclass(frozen=True)
class Diagram:
    stem: str
    number: int
    """One-based, within the contract."""
    title: str
    aggregates: tuple[Aggregate, ...]
    key: str
    """The file name, with no position in it: the slug of the first type, so that adding a type elsewhere in
    the contract renames no file. A slug that two diagrams share gets a short hash of the first type's id."""

    @property
    def owned(self) -> list[str]:
        return [member for aggregate in self.aggregates for member in aggregate.members]

    @property
    def path(self) -> str:
        """Where the diagram is written, without a suffix: ``record/part/part``."""
        return f"{self.stem}/{self.key}"


@dataclass(frozen=True)
class DiagramPlan:
    """The diagrams of every contract, and the diagram that owns each class."""

    diagrams: dict[str, list[Diagram]]
    home: dict[str, Diagram]


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "type"


def plan_diagrams(model: DomainModel) -> DiagramPlan:
    """Split every contract of ``model`` into aggregates and pack them into diagrams."""
    stems = sorted({node.stem for node in model.classes.values()})
    diagrams = {stem: _diagrams_of(model, stem) for stem in stems}
    home = {member: diagram for found in diagrams.values() for diagram in found for member in diagram.owned}
    return DiagramPlan(diagrams, home)


def _diagrams_of(model: DomainModel, stem: str) -> list[Diagram]:
    ids = [node.id for node in model.classes.values() if node.stem == stem]
    inside = set(ids)
    parents: dict[str, list[str]] = {class_: [] for class_ in ids}
    links: set[frozenset[str]] = set()
    for relation in model.relations:
        if relation.source in inside and relation.target in inside and relation.source != relation.target:
            links.add(frozenset((relation.source, relation.target)))
            if relation.kind != "association":
                parents[relation.target].append(relation.source)
    root = next((class_ for class_ in ids if class_ == _root_id(stem)), None)
    aggregates = _aggregates(ids, parents, root)
    pages = _pack(aggregates, links, root)
    slugs = [_slug(model.classes[page[0].root].label) for page in pages]
    shared = {slug for slug, count in Counter(slugs).items() if count > 1}
    return [
        Diagram(
            stem,
            number,
            model.classes[page[0].root].label,
            tuple(page),
            _diagram_key(slug, page[0].root, slug in shared),
        )
        for number, (page, slug) in enumerate(zip(pages, slugs, strict=True), start=1)
    ]


def _diagram_key(slug: str, root: str, shared: bool) -> str:
    if not shared:
        return slug
    return f"{slug}-{hashlib.sha256(root.encode()).hexdigest()[:6]}"


def _root_id(stem: str) -> str:
    return class_id(stem, None)


def _aggregates(ids: list[str], parents: dict[str, list[str]], root: str | None) -> list[Aggregate]:
    owner = _owners(ids, parents, root)
    found: list[Aggregate] = []
    for head in dict.fromkeys(owner.values()):
        members = [class_ for class_ in ids if owner[class_] == head]
        found += _shed(head, members, parents)
    return found


def _owners(ids: list[str], parents: dict[str, list[str]], root: str | None) -> dict[str, str]:
    """The root of each class's aggregate: that of its parents when they agree, else the class itself."""
    owner = {class_: class_ for class_ in ids if class_ == root or not parents[class_]}
    while len(owner) < len(ids):
        for class_ in _ready(ids, parents, owner):
            heads = {owner[parent] for parent in parents[class_] if parent in owner}
            owner[class_] = heads.pop() if len(heads) == 1 else class_
    return owner


def _ready(ids: list[str], parents: dict[str, list[str]], owner: dict[str, str]) -> list[str]:
    """The classes without an owner whose parents all have one; with none, the first class of a cycle."""
    pending = [class_ for class_ in ids if class_ not in owner]
    ready = [class_ for class_ in pending if all(parent in owner for parent in parents[class_])]
    if ready:
        return ready
    # a cycle with no way in: take the first class that something already placed holds
    held = [class_ for class_ in pending if any(parent in owner for parent in parents[class_])]
    return held[:1] or pending[:1]


def _children(head: str, members: list[str], parents: dict[str, list[str]]) -> dict[str, list[str]]:
    """A spanning tree of the aggregate from its root, breadth first; what it doesn't reach hangs off the root."""
    held = set(members)
    tree: dict[str, list[str]] = {class_: [] for class_ in members}
    seen = {head}
    queue = deque([head])
    while queue:
        current = queue.popleft()
        for class_ in members:
            if class_ not in seen and current in parents[class_]:
                seen.add(class_)
                tree[current].append(class_)
                queue.append(class_)
    tree[head] += [class_ for class_ in members if class_ not in seen and class_ in held]
    return tree


def _subtree(head: str, tree: dict[str, list[str]]) -> list[str]:
    found = [head]
    for child in tree[head]:
        found += _subtree(child, tree)
    return found


def _shed(head: str, members: list[str], parents: dict[str, list[str]]) -> list[Aggregate]:
    """The aggregate, or the aggregate less the largest subtrees that fit, each of those an aggregate."""
    found: list[Aggregate] = []
    while len(members) > MAX_DIAGRAM_NODES:
        tree = _children(head, members, parents)
        sizes = {class_: len(_subtree(class_, tree)) for class_ in members if class_ != head}
        best = max(
            (class_ for class_ in members if sizes.get(class_, MAX_DIAGRAM_NODES + 1) <= MAX_DIAGRAM_NODES),
            key=lambda class_: sizes[class_],
        )
        shed = set(_subtree(best, tree))
        found.append(Aggregate(best, tuple(class_ for class_ in members if class_ in shed)))
        members = [class_ for class_ in members if class_ not in shed]
    return [Aggregate(head, tuple(members)), *found]


def _pack(aggregates: list[Aggregate], links: set[frozenset[str]], root: str | None) -> list[list[Aggregate]]:
    """Diagrams of at most ``MAX_DIAGRAM_NODES`` classes: an aggregate joins the diagram it is most linked to."""
    order = sorted(aggregates, key=lambda aggregate: (aggregate.root != root, -len(aggregate.members)))
    pages: list[list[Aggregate]] = []
    shared: list[int] = []  # the diagrams made for small aggregates that belong to no other
    for aggregate in order:
        room = [
            index
            for index, page in enumerate(pages)
            if _size(page) + len(aggregate.members) <= MAX_DIAGRAM_NODES
        ]
        linked = {index: _linked(pages[index], aggregate, links) for index in room}
        joined = max(
            (index for index in room if linked[index]), key=lambda index: linked[index], default=None
        )
        if joined is None and len(aggregate.members) <= SMALL_AGGREGATE:
            joined = next((index for index in shared if index in room), None)
            if joined is None:
                shared.append(len(pages))
        if joined is None:
            pages.append([aggregate])
        else:
            pages[joined].append(aggregate)
    return pages


def _size(page: list[Aggregate]) -> int:
    return sum(len(aggregate.members) for aggregate in page)


def _linked(page: list[Aggregate], aggregate: Aggregate, links: set[frozenset[str]]) -> int:
    held = {member for other in page for member in other.members}
    return sum(1 for pair in links if len(pair & held) == 1 and len(pair & set(aggregate.members)) == 1)


# --- one diagram


def _quote(text: str) -> str:
    """A D2 double-quoted string."""
    escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$")
    return '"' + escaped.replace("\n", "\\n") + '"'


def _cell(type_label: str) -> str:
    return type_label if len(type_label) <= MAX_TYPE_CHARS else type_label[: MAX_TYPE_CHARS - 1] + "…"


def _node_class(node: ClassNode, stem_root: str) -> str:
    if node.stereotype:
        return "union"
    return "document" if node.id == stem_root else "owned"


def _node_type(node: ClassNode, stem_root: str) -> str:
    """What a table's header names, so that colour is not the only cue: ``document``, ``type`` or the stereotype."""
    return node.stereotype or ("document" if node.id == stem_root else "type")


def _table(node: ClassNode, stem_root: str, indent: str) -> list[str]:
    label = f"{node.label}  «{_node_type(node, stem_root)}»"
    lines = [f"{indent}{_quote(node.id)}: {{", f"{indent}  class: {_node_class(node, stem_root)}"]
    lines += [f"{indent}  label: {_quote(label)}", f"{indent}  shape: sql_table"]
    for field in node.fields:
        marker = ' { constraint: "req" }' if field.required else ""
        lines.append(f"{indent}  {_quote(field.name)}: {_quote(_cell(field.type))}{marker}")
    return [*lines, f"{indent}}}"]


def _stub(node: ClassNode, here: Diagram, target: Diagram) -> list[str]:
    label = node.label if node.stem == here.stem else f"{node.label}\n({node.stem})"
    link = svg_link(f"{target.path}.svg", posixpath.dirname(here.path))
    return [
        f"{_quote(_stub_id(node.id))}: {{",
        "  class: stub",
        f"  label: {_quote(label)}",
        f"  link: {_quote(link)}",
        "}",
    ]


def svg_link(target: str, start: str) -> str:
    """``target`` as a link from the directory ``start``, written as D2 keeps it: with a ``./`` or ``../`` start.

    D2 drops a link such as ``02-b.svg`` or ``sub/02-b.svg`` from the SVG: it does not read it as a URL.
    """
    relative = posixpath.relpath(target, start or ".")
    return relative if relative.startswith("../") else f"./{relative}"


def _stub_id(class_id: str) -> str:
    return f"stub__{class_id}"


def shown_relations(model: DomainModel, owned: set[str]) -> list[Relation]:
    """The relations a diagram draws: those a class it owns holds, and any inheritance one end of which it owns."""
    return [
        relation
        for relation in model.relations
        if relation.source in model.classes
        and relation.target in model.classes
        and (
            relation.source in owned or relation.target in owned
            if relation.kind == "inheritance"
            else relation.source in owned
        )
    ]


def stubs_of(model: DomainModel, diagram: Diagram) -> list[str]:
    """The classes a diagram draws without owning them, in id order."""
    owned = set(diagram.owned)
    ends = {end for relation in shown_relations(model, owned) for end in (relation.source, relation.target)}
    return sorted(ends - owned)


# --- the text alternative


@dataclass(frozen=True)
class RelationshipRow:
    """One arrow of a diagram, as text: the same relation that D2 draws."""

    source: str
    relation: str
    target: str
    cardinality: str


def _described(node: ClassNode, stem: str) -> str:
    """A class as a table row names it: its label, and its contract when that is not the diagram's."""
    return node.label if node.stem == stem else f"{node.label} ({node.stem})"


def _relation_text(relation: Relation) -> str:
    if relation.kind == "inheritance":
        return "inheritance (the source is the parent)"
    return f"{relation.kind} via `{relation.label}`" if relation.label else relation.kind


def relationship_rows(model: DomainModel, diagram: Diagram) -> list[RelationshipRow]:
    """Every arrow of ``diagram`` as a row, in the order of ``shown_relations``."""
    return [
        RelationshipRow(
            _described(model.classes[relation.source], diagram.stem),
            _relation_text(relation),
            _described(model.classes[relation.target], diagram.stem),
            relation.cardinality or "\u2014",
        )
        for relation in shown_relations(model, set(diagram.owned))
    ]


def _spelled_out(rows: list[RelationshipRow]) -> str:
    return "; ".join(
        f"{row.source} to {row.target}: {row.relation.replace('`', '')}, {row.cardinality}" for row in rows
    )


def _refs_label(count: int) -> str:
    return f"{count} ref" if count == 1 else f"{count} refs"


def diagram_caption(model: DomainModel, diagram: Diagram) -> Caption:
    """The title and description of one diagram's SVG: its types, then each relationship."""
    title = f"{diagram.stem}: {diagram.title}"
    types = ", ".join(model.classes[member].label for member in diagram.owned)
    rows = relationship_rows(model, diagram)
    arrows = f"{len(rows)} relationships: {_spelled_out(rows)}." if rows else "No relationships."
    return Caption(title, f"Types: {types}. {arrows}")


def _overview_name(stem: str, libraries: list[str]) -> str:
    name = stem.rsplit("/", 1)[-1]
    return f"{name} (library)" if stem in libraries else name


def overview_rows(model: DomainModel, refs: Counter[tuple[str, str]]) -> list[RelationshipRow]:
    """Every arrow of the overview as a row: the documents or libraries it joins, and its ``$ref`` count."""
    documents, libraries = overview_nodes(model, refs)
    shown = set(documents) | set(libraries)
    return [
        RelationshipRow(
            _overview_name(source, libraries),
            "references",
            _overview_name(target, libraries),
            _refs_label(count),
        )
        for (source, target), count in sorted(refs.items())
        if source in shown and target in shown
    ]


def overview_caption(model: DomainModel, refs: Counter[tuple[str, str]]) -> Caption:
    """The title and description of the overview's SVG."""
    documents, libraries = overview_nodes(model, refs)
    rows = overview_rows(model, refs)
    return Caption(
        "The record documents and libraries",
        f"{len(documents)} record documents and {len(libraries)} libraries. {len(rows)} arrows, each counting "
        f"the $refs from one to another: {_spelled_out(rows)}.",
    )


def render_diagram(model: DomainModel, plan: DiagramPlan, diagram: Diagram) -> str:
    """The D2 source of ``diagram``; it imports ``classes.d2`` from the root of the output."""
    depth = diagram.path.count("/")
    owned = set(diagram.owned)
    stem_root = _root_id(diagram.stem)
    lines = [f"...@{'../' * depth}{CLASSES_FILE.removesuffix('.d2')}", "direction: right", ""]
    where: dict[str, str] = {}
    for aggregate in diagram.aggregates:
        boxed = len(aggregate.members) > 1
        prefix = f"{_quote('aggregate__' + aggregate.root)}." if boxed else ""
        where.update({member: f"{prefix}{_quote(member)}" for member in aggregate.members})
        lines += _aggregate_lines(model, aggregate, stem_root, boxed=boxed)
    for stub in stubs_of(model, diagram):
        where[stub] = _quote(_stub_id(stub))
        lines += _stub(model.classes[stub], diagram, plan.home[stub])
    lines += [""]
    lines += _edges(model, shown_relations(model, owned), where)
    return "\n".join(lines) + "\n"


def _aggregate_lines(model: DomainModel, aggregate: Aggregate, stem_root: str, *, boxed: bool) -> list[str]:
    nodes = [model.classes[member] for member in aggregate.members]
    if not boxed:
        return [line for node in nodes for line in _table(node, stem_root, "")]
    head = model.classes[aggregate.root]
    lines = [
        f"{_quote('aggregate__' + aggregate.root)}: {{",
        "  class: aggregate",
        f"  label: {_quote(head.label)}",
    ]
    lines += [line for node in nodes for line in _table(node, stem_root, "  ")]
    return [*lines, "}"]


def _edges(model: DomainModel, relations: list[Relation], where: dict[str, str]) -> list[str]:
    """One edge per inheritance, and one per pair of classes and kind of relation between them.

    The edge of several fields lists them under their cardinality: ``a, b [1]`` and ``c [0..1]``.
    """
    lines = []
    held: dict[tuple[str, str, str], list[Relation]] = {}
    for relation in relations:
        if relation.kind == "inheritance":
            lines.append(f"{where[relation.target]} -> {where[relation.source]}: {{ class: inheritance }}")
        else:
            held.setdefault((relation.source, relation.target, relation.kind), []).append(relation)
    for (source, target, kind), group in held.items():
        start = where[source]
        if len(group) == 1 and any(field.name == group[0].label for field in model.classes[source].fields):
            start = f"{start}.{_quote(group[0].label)}"
        lines.append(f"{start} -> {where[target]}: {_quote(_edge_label(group))} {{ class: {kind} }}")
    return lines


def _edge_label(group: list[Relation]) -> str:
    """The fields of a group of relations, under each cardinality in turn."""
    names: dict[str, list[str]] = {}
    for relation in group:
        names.setdefault(relation.cardinality, []).append(relation.label)
    return "\n".join(f"{', '.join(fields)} [{cardinality}]" for cardinality, fields in names.items())


# --- the overview


def overview_nodes(model: DomainModel, refs: Counter[tuple[str, str]]) -> tuple[list[str], list[str]]:
    """The documents and the libraries of the overview: record contracts that hold a document, and those that don't."""
    prefix = f"{OVERVIEW_GROUP}/"
    documents = [stem for stem in model.document_stems if stem.startswith(prefix)]
    libraries = sorted({end for pair in refs for end in pair if end.startswith(prefix)} - set(documents))
    return documents, libraries


def render_overview(model: DomainModel, plan: DiagramPlan, refs: Counter[tuple[str, str]]) -> str:
    """The D2 source of the overview: documents and libraries, an edge per pair, labelled by its ``$ref`` count."""
    documents, libraries = overview_nodes(model, refs)
    shown = set(documents) | set(libraries)
    lines = [f"...@{CLASSES_FILE.removesuffix('.d2')}", "direction: right", ""]
    for stem, kind in [(stem, "document") for stem in documents] + [(stem, "library") for stem in libraries]:
        link = svg_link(f"{plan.diagrams[stem][0].path}.svg", "")
        lines += [
            f"{_quote(stem)}: {{",
            f"  class: overview_{kind}",
            f"  label: {_quote(stem.rsplit('/', 1)[-1])}",
            f"  link: {_quote(link)}",
            "}",
        ]
    lines.append("")
    for (source, target), count in sorted(refs.items()):
        if source in shown and target in shown:
            lines.append(
                f"{_quote(source)} -> {_quote(target)}: {_quote(_refs_label(count))} {{ class: reference }}"
            )
    return "\n".join(lines) + "\n"
