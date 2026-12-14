# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The cross-reference checks: every name the catalogue uses resolves, and every pointer points at a line
that exists, in the repository, the reference map and the published contracts."""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any

from benchhand_contracts.models.tool.registry_schema import BenchhandToolRegistryProvisional
from reference_map.entries import load_map

from .catalogue import SCHEMAS_DIR, Catalogue

REFERENCE_MAP = "docs/architecture/reference-map.yaml"
REGISTRY_FILE = "packages/benchhand-contracts/src/benchhand_contracts/tools/registry.json"
"""The generated tool registry (spec 011, FR-010), which the catalogue is checked against."""
ARCHITECTURE_DIR = "docs/architecture"
REPO_SOURCES = ("plan", "adr", "contract", "architecture", "code", "design")
"""Source kinds that point into the repository."""
_LINE = re.compile(r"^(?P<path>[^:#]+)(?::(?P<line>[0-9]+)|#(?P<anchor>[A-Za-z0-9_-]+))?$")


def check_catalogue(catalogue: Catalogue, repo_root: Path, registry_file: str | None = None) -> list[str]:
    """Every cross-reference problem, in file order; empty when the catalogue holds together.

    ``registry_file`` is the tool registry to check against (absolute, or relative to ``repo_root``); it
    defaults to the generated one, ``REGISTRY_FILE``."""
    return [
        *_duplicates(catalogue),
        *_references(catalogue),
        *_cycles(catalogue),
        *_tool_reasons(catalogue),
        *_planned_sources(catalogue),
        *_replaced_without_tool(catalogue),
        *_prototype_paths(catalogue, repo_root),
        *_contracts(catalogue, repo_root),
        *_adrs(catalogue, repo_root),
        *_containers(catalogue, repo_root),
        *_owners(catalogue, repo_root),
        *_pointers(catalogue, repo_root),
        *_named_sources(catalogue, repo_root),
        *_registry(catalogue, repo_root, registry_file or REGISTRY_FILE),
    ]


def _duplicates(catalogue: Catalogue) -> Iterator[str]:
    for kind, key, items in (
        ("capability", "id", catalogue.capabilities),
        ("tool", "name", catalogue.tools),
        ("CLI command", "name", catalogue.cli),
        ("prototype command", "command", catalogue.prototype_commands),
        ("open question", "id", catalogue.open_questions),
    ):
        counts = Counter(item[key] for item in items)
        yield from (f"{kind} {name} is listed {count} times" for name, count in counts.items() if count > 1)


def _references(catalogue: Catalogue) -> Iterator[str]:
    capabilities = {item["id"] for item in catalogue.capabilities}
    questions = {item["id"] for item in catalogue.open_questions}
    tools = {item["name"] for item in catalogue.tools}
    commands = {item["command"] for item in catalogue.prototype_commands}
    for where, item in _all_items(catalogue):
        for name in item.get("depends_on", []):
            yield from _missing(where, "depends on", name, capabilities)
        if item.get("capability") is not None and "id" not in item:
            yield from _missing(where, "names the capability", item["capability"], capabilities)
        for name in item.get("open_questions", []):
            yield from _missing(where, "cites the open question", name, questions)
        for name in item.get("mcp", []) if isinstance(item.get("mcp"), list) else []:
            yield from _missing(where, "names the MCP tool", name, tools)
        for name in item["mcp"]["baseline"] if isinstance(item.get("mcp"), dict) else []:
            yield from _missing(where, "names the baseline tool", name, tools)
        for name in item.get("replaces", []):
            yield from _missing(where, "replaces the prototype command", name, commands)
    cited = {name for _, item in _all_items(catalogue) for name in item.get("open_questions", [])}
    yield from (f"open question {name} is cited by nothing" for name in sorted(questions - cited))


def _missing(where: str, verb: str, name: str, known: set[str]) -> Iterator[str]:
    if name not in known:
        yield f"{where} {verb} {name}, which isn't in the catalogue"


def _all_items(catalogue: Catalogue) -> Iterator[tuple[str, dict[str, Any]]]:
    yield from ((f"capability {item['id']}", item) for item in catalogue.capabilities)
    yield from ((f"tool {item['name']}", item) for item in catalogue.tools)
    yield from ((f"CLI command {item['name']}", item) for item in catalogue.cli)
    yield from ((f"prototype command {item['command']}", item) for item in catalogue.prototype_commands)


def _cycles(catalogue: Catalogue) -> Iterator[str]:
    """depends_on is a graph without cycles; each cycle is reported once, from its first capability."""
    edges = {item["id"]: item.get("depends_on", []) for item in catalogue.capabilities}
    done: set[str] = set()
    for start in edges:
        path = _cycle_from(start, edges, [], done)
        if path:
            yield "depends_on has a cycle: " + " -> ".join(path)
            done.update(path)


def _cycle_from(node: str, edges: dict[str, list[str]], trail: list[str], done: set[str]) -> list[str]:
    if node in trail:
        return [*trail[trail.index(node) :], node]
    if node in done or node not in edges:
        return []
    for target in edges[node]:
        found = _cycle_from(target, edges, [*trail, node], done)
        if found:
            return found
    done.add(node)
    return []


def _tool_reasons(catalogue: Catalogue) -> Iterator[str]:
    for item in catalogue.capabilities:
        if "no_tool_reason" in item and catalogue.tools_of(item["id"]):
            yield f"capability {item['id']} has tools, so it takes no `no_tool_reason`"


def _planned_sources(catalogue: Catalogue) -> Iterator[str]:
    """A planned capability cites the line of the requirement or phase that plans it."""
    for item in catalogue.capabilities:
        if item["status"] == "planned":
            found = _LINE.match(item["source"]["ref"])
            if not found or found["line"] is None:
                yield f"capability {item['id']} is planned, and its source {item['source']['ref']} needs a path:LINE"


def _replaced_without_tool(catalogue: Catalogue) -> Iterator[str]:
    replaced = {name for tool in catalogue.tools for name in tool.get("replaces", [])}
    for command in catalogue.prototype_commands:
        how = command.get("replaced_without_tool")
        where = f"prototype command {command['command']}"
        if how and command["command"] in replaced:
            yield f"{where}: a tool replaces it, so it takes no `replaced_without_tool`"
        elif how == "cli" and not (command["capability"] and catalogue.cli_of(command["capability"])):
            yield f"{where}: replaced by the CLI, and its capability has no CLI command"


def _prototype_paths(catalogue: Catalogue, repo_root: Path) -> Iterator[str]:
    """Every prototype path is a reference-map entry, and a command's path is one of its capability's."""
    entries = {entry.path for entry in load_map(repo_root / REFERENCE_MAP).entries}
    for item in catalogue.capabilities:
        for path in item.get("prototype", []):
            if path not in entries:
                yield f"capability {item['id']}: {path} is not an entry of {REFERENCE_MAP}"
    for command in catalogue.prototype_commands:
        if command["path"] not in entries:
            yield f"prototype command {command['command']}: {command['path']} is not an entry of {REFERENCE_MAP}"
        elif command["capability"] and command["path"] not in _capability_paths(
            catalogue, command["capability"]
        ):
            yield (
                f"prototype command {command['command']}: capability {command['capability']} "
                f"doesn't list {command['path']} among its prototype sources"
            )


def _capability_paths(catalogue: Catalogue, capability_id: str) -> list[str]:
    known = [item for item in catalogue.capabilities if item["id"] == capability_id]
    return known[0].get("prototype", []) if known else []


def _contracts(catalogue: Catalogue, repo_root: Path) -> Iterator[str]:
    """Every contract reference resolves to a published schema's $id, and its fragment to a $defs entry."""
    base = catalogue.data["contract_base"]
    for where, reference in _contract_references(catalogue):
        relative, _, fragment = reference.partition("#")
        schema_file = repo_root / SCHEMAS_DIR / relative
        if not schema_file.is_file():
            yield f"{where}: {reference} is not a published contract under {SCHEMAS_DIR}"
            continue
        schema = json.loads(schema_file.read_text(encoding="utf-8"))
        if schema.get("$id") != base + relative:
            yield f"{where}: {reference} resolves to {base + relative}, and the schema's $id is {schema.get('$id')}"
        name = fragment.removeprefix("/$defs/")
        if fragment and name not in schema.get("$defs", {}):
            yield f"{where}: {relative} has no $defs/{name}"


def _contract_references(catalogue: Catalogue) -> Iterator[tuple[str, str]]:
    for item in catalogue.capabilities:
        yield from ((f"capability {item['id']}", reference) for reference in item.get("contracts", []))
    for tool in catalogue.tools:
        for field in ("input", "output"):
            if tool[field] != "not yet defined":
                yield f"tool {tool['name']} {field}", tool[field]


def _adrs(catalogue: Catalogue, repo_root: Path) -> Iterator[str]:
    present = {int(path.name[:4]) for path in (repo_root / "docs" / "adr").glob("[0-9][0-9][0-9][0-9]-*.md")}
    for item in catalogue.capabilities:
        for number in item["adrs"]:
            if number not in present:
                yield f"capability {item['id']}: there is no ADR-{number:04d} in docs/adr/"


def _containers(catalogue: Catalogue, repo_root: Path) -> Iterator[str]:
    """A container names a node that its architecture page draws, such as `record[` in containers.md."""
    for item in catalogue.capabilities:
        page, _, node = item["container"].partition(":")
        page_file = repo_root / ARCHITECTURE_DIR / page
        if not page_file.is_file():
            yield f"capability {item['id']}: {ARCHITECTURE_DIR}/{page} doesn't exist"
        elif not re.search(rf"\b{re.escape(node)}\s*[\[(]", page_file.read_text(encoding="utf-8")):
            yield f"capability {item['id']}: {page} draws no node {node}"


def _owners(catalogue: Catalogue, repo_root: Path) -> Iterator[str]:
    for item in catalogue.capabilities:
        if item["status"] in ("built", "partial"):
            for owner in item["owner"]:
                if not (repo_root / owner).exists():
                    yield f"capability {item['id']} is {item['status']}, and its owner {owner} doesn't exist"


def _pointers(catalogue: Catalogue, repo_root: Path) -> Iterator[str]:
    for where, pointer in _all_pointers(catalogue):
        problem = pointer_problem(repo_root, pointer)
        if problem:
            yield f"{where}: {problem}"


def _all_pointers(catalogue: Catalogue) -> Iterator[tuple[str, str]]:
    for correction in catalogue.doc_corrections:
        where = f"doc correction of {correction['pointer']}"
        yield from ((where, pointer) for pointer in [correction["pointer"], *correction["settled_by"]])
    for question in catalogue.open_questions:
        where = f"open question {question['id']}"
        yield from ((where, pointer) for pointer in question["pointers"])
        yield from ((where, position["source"]) for position in question.get("positions", []))
    for where, item in _all_items(catalogue):
        yield from ((where, pointer) for pointer in _item_pointers(item))


def _item_pointers(item: dict[str, Any]) -> Iterable[str]:
    yield from item.get("evidence", [])
    yield from item.get("implied_by", [])
    if isinstance(item.get("mcp"), dict):
        yield from (source["ref"] for source in item["mcp"]["sources"] if source["kind"] in REPO_SOURCES)
    if "id" in item and item.get("source", {}).get("kind") in REPO_SOURCES:
        yield item["source"]["ref"]


def pointer_problem(repo_root: Path, pointer: str) -> str | None:
    """Why ``pointer`` (a path, path:LINE or path#anchor) doesn't resolve, or None when it does."""
    found = _LINE.match(pointer)
    if not found:
        return f"{pointer} is not a path, path:LINE or path#anchor"
    target = repo_root / found["path"]
    if ".." in Path(found["path"]).parts:
        return f"{pointer}: a pointer stays inside the repository"
    if not target.is_file():
        return f"{pointer}: no file {found['path']}"
    if found["line"] is not None:
        count = len(target.read_text(encoding="utf-8").splitlines())
        if not 1 <= int(found["line"]) <= count:
            return f"{pointer}: {found['path']} has {count} lines"
    if found["anchor"] is not None and heading_section(target, found["anchor"]) is None:
        return f"{pointer}: {found['path']} has no heading with the anchor #{found['anchor']}"
    return None


_HEADING = re.compile(r"^(?P<marks>#{1,6})\s+(?P<title>.+?)\s*#*\s*$")


def _slug(title: str) -> str:
    """The anchor GitHub gives a heading: lower case, punctuation but `-` and `_` dropped, spaces to `-`."""
    return re.sub(r"[^\w\- ]", "", title.lower().replace("`", "")).replace(" ", "-")


def heading_section(path: Path, anchor: str) -> list[str] | None:
    """The lines of the Markdown section whose heading has ``anchor``, its heading to the next heading of the
    same or a higher level, or None when no heading has it or ``path`` is not Markdown. A repeated heading takes
    the suffix `-1`, `-2`, as on GitHub."""
    if path.suffix != ".md":
        return None
    lines = path.read_text(encoding="utf-8").splitlines()
    seen: Counter[str] = Counter()
    start, level, fenced = None, 0, False
    for number, line in enumerate(lines):
        fenced ^= line.startswith("```")
        heading = None if fenced else _HEADING.match(line)
        if not heading:
            continue
        if start is not None and len(heading["marks"]) <= level:
            return lines[start:number]
        base = _slug(heading["title"])
        name = base if not seen[base] else f"{base}-{seen[base]}"
        seen[base] += 1
        if start is None and name == anchor:
            start, level = number, len(heading["marks"])
    return None if start is None else lines[start:]


def _named_sources(catalogue: Catalogue, repo_root: Path) -> Iterator[str]:
    """A tool or command whose source points into the repository is named on the line it points to."""
    for kind, items, named in (
        ("tool", catalogue.tools, tool_named),
        ("CLI command", catalogue.cli, cli_named),
    ):
        for item in items:
            if item["source"]["kind"] in REPO_SOURCES:
                problem = _named_on_line(repo_root, item["source"]["ref"], item["name"], named)
                if problem:
                    yield f"{kind} {item['name']}: {problem}"


def _word_named(name: str, line: str) -> bool:
    return re.search(rf"(?<![\w.-]){re.escape(name)}(?![\w-])", line) is not None


def cli_named(name: str, line: str) -> bool:
    """``line`` names the command's words in order, in full or in the usage forms the sources use: optional
    words in brackets (`mcp [--http]`), alternatives (`policy get|set`) and a Typer group's command
    (`@record.command("migrate")`)."""
    text = re.sub(r'\.command\("([\w-]+)"\)', r" \1", line).replace("[", " ").replace("]", " ")
    words = r"\s+".join(rf"(?:[\w-]+\|)*{re.escape(word)}(?:\|[\w-]+)*" for word in name.split())
    return re.search(rf"(?<![\w.-]){words}(?![\w-])", text) is not None


_CODE_SPAN = r"`([\w.]+)(?:\([^`]*\))?`"
_TOOL_LIST = re.compile(rf"{_CODE_SPAN}(?:(?:,\s*(?:(?:and|or)\s+)?|\s+(?:and|or)\s+){_CODE_SPAN})*")
"""Code spans joined by commas, `and` or `or`: a list of tool names."""


def tool_named(name: str, line: str) -> bool:
    """``line`` names the tool in full, or in the one shorthand the plan uses: in a list of code spans, the rest
    of the name alone after a tool of the same namespace, as in "`model.measure`, `section` and `mass_props`"."""
    if _word_named(name, line):
        return True
    namespace, _, rest = name.rpartition(".")
    for found in _TOOL_LIST.finditer(line):
        spans = re.findall(_CODE_SPAN, found.group())
        if any(
            span == rest and any(s.startswith(f"{namespace}.") for s in spans[:i])
            for i, span in enumerate(spans)
        ):
            return True
    return False


def _named_on_line(repo_root: Path, pointer: str, name: str, named: Callable[[str, str], bool]) -> str | None:
    found = _LINE.match(pointer)
    if not found or found["line"] is None and found["anchor"] is None:
        return f"its {pointer} needs a path:LINE or a path#anchor"
    problem = pointer_problem(repo_root, pointer)
    if problem:
        return problem
    target = repo_root / found["path"]
    if found["anchor"] is not None:
        section = heading_section(target, found["anchor"]) or []
        return None if any(named(name, line) for line in section) else f"{pointer} doesn't name {name}"
    line = target.read_text(encoding="utf-8").splitlines()[int(found["line"]) - 1]
    return None if named(name, line) else f"{pointer} doesn't name {name}"


# --- the generated tool registry (spec 011, FR-015, research R12) ---------------------------------------------

_TOOL_FIELDS = (
    ("access", "access", "access"),
    ("gate", "stage_gate_class", "stage-gate class"),
    ("envelope", "execution_mode", "execution mode"),
    ("phase", "phase", "phase"),
    ("flag", "flag", "flag"),
)
"""The catalogue field, the descriptor field and the label of each value the two must agree on."""


def _registry(catalogue: Catalogue, repo_root: Path, registry_file: str) -> list[str]:
    path = repo_root / registry_file
    if not path.is_file():
        return [f"the tool registry {registry_file} doesn't exist; run `just contracts`"]
    try:
        text = path.read_text(encoding="utf-8")
        BenchhandToolRegistryProvisional.model_validate_json(text)
        registry = json.loads(text)
    except (OSError, ValueError):  # a ValidationError and a JSON decode error are both a ValueError
        return [f"the tool registry {registry_file} can't be read as a registry; run `just contracts`"]
    return check_registry(catalogue, registry)


def check_registry(catalogue: Catalogue, registry: dict[str, Any]) -> list[str]:
    """Every disagreement between the catalogue and ``registry`` (the parsed ``registry.json``): a built tool
    with no descriptor, a descriptor with no catalogue entry, and a difference in access, stage-gate class,
    execution mode, phase or flag. The descriptor is the source and the catalogue is checked against it.

    An admin descriptor is no MCP tool, so it matches the CLI entry that names it in ``descriptor``, or else the
    entry of the same words (``policy.set`` matches ``policy set``). A ``descriptor`` that names no descriptor,
    and two entries that claim one descriptor, are problems. Any MCP tool row of its name, built or planned, is a problem (FR-018). A CLI entry has
    no stage-gate class, execution mode or flag: it must have role ``admin``
    and the descriptor's phase."""
    descriptors = {entry["descriptor"]["name"]: entry["descriptor"] for entry in registry["tools"]}
    tools = {tool["name"]: tool for tool in catalogue.tools}
    commands, problems = _commands_by_descriptor(catalogue, set(descriptors))
    problems += [
        f"tool {name} is built and has no descriptor in the tool registry"
        for name, tool in tools.items()
        if tool["status"] == "built" and name not in descriptors
    ]
    for name, descriptor in descriptors.items():
        if descriptor["access"] == "admin":
            problems += _admin_problems(name, descriptor, commands.get(name))
            if name in tools:
                problems.append(
                    f"tool {name}: the descriptor's access is admin, and the catalogue lists an MCP tool for it"
                    " (an admin command has no MCP tool, spec 011 FR-018)"
                )
        else:
            problems += _tool_problems(name, descriptor, tools.get(name))
    return problems


def _commands_by_descriptor(
    catalogue: Catalogue, descriptors: set[str]
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Each CLI entry under the descriptor it claims, and the problems of a bad or doubled claim."""
    claims: dict[str, list[dict[str, Any]]] = {}
    problems: list[str] = []
    for command in catalogue.cli:
        claimed = command.get("descriptor") or command["name"].replace(" ", ".")
        if "descriptor" in command and claimed not in descriptors:
            problems.append(
                f"CLI command {command['name']}: descriptor {claimed} is in no tool registry entry"
            )
        elif claimed in descriptors:
            claims.setdefault(claimed, []).append(command)
    for name, claimants in claims.items():
        if len(claimants) > 1:
            names = " and ".join(command["name"] for command in claimants)
            problems.append(f"descriptor {name} is claimed by more than one CLI command: {names}")
    return {name: claimants[0] for name, claimants in claims.items()}, problems


def _admin_problems(name: str, descriptor: dict[str, Any], command: dict[str, Any] | None) -> Iterator[str]:
    if command is None:
        yield f"descriptor {name} has no catalogue entry: no CLI command {name.replace('.', ' ')}"
        return
    where = f"CLI command {command['name']}, the entry of descriptor {name}"
    if command["role"] != "admin":
        yield f"{where}: access is admin in the descriptor and the entry's role is {command['role']}"
    if command["phase"] != descriptor["phase"]:
        yield f"{where}: phase is {descriptor['phase']} in the descriptor and {command['phase']} in the catalogue"


def _tool_problems(name: str, descriptor: dict[str, Any], tool: dict[str, Any] | None) -> Iterator[str]:
    if tool is None:
        yield f"descriptor {name} has no catalogue entry"
        return
    for catalogue_field, descriptor_field, label in _TOOL_FIELDS:
        declared, listed = descriptor.get(descriptor_field), tool.get(catalogue_field)
        if declared != listed:
            yield f"tool {name}: {label} is {declared} in the descriptor and {listed} in the catalogue"
