# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Proposed ``cited`` bindings: the spec citations in the repository's tests (spec 017 research R14).

A test cites a requirement as ``spec NNN, FR-MMM`` or ``NNN FR-MMM``, an issue of the register as ``IR-NNN``, and a
prototype test module by its path under ``reference/skills/``; a bare ``FR-MMM`` takes the spec named last
before it in the same test, or else the one spec its module docstring names. A range ``FR-018 to FR-027`` cites
each requirement in it. Only comments and docstrings cite: an id in any other string is test data, not what the
test proves. A citation in a test function proposes that test; one in a module-level comment proposes
the next test of the file, and one in the module docstring proposes the module. A proposal counts only once a lane
writes it into a bindings file."""

from __future__ import annotations

import ast
import io
import re
import tokenize
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import yaml

from .sources import SourceItem

TEST_GLOBS = ("packages/*/tests/**/test_*.py", "tests/**/test_*.py")
MAX_RANGE = 40
"""A wider range is a typo, not a citation."""

_TOKEN = re.compile(
    r"\b[Ss]pecs? (?P<spec>\d{3})\b"
    r"|\b(?P<prefix>\d{3}) (?=(?:FR|SC)-\d{3})"
    r"|\b(?P<kind>FR|SC)-(?P<first>\d{3})(?:\s*(?:to|–|—)\s*(?:(?:FR|SC)-)?(?P<last>\d{3})\b)?"
    r"|\b(?P<issue>IR-\d{3})\b"
    r"|\breference/skills/(?P<skill>[a-z0-9-]+)/tests/(?P<module>test_\w+)\.py"
)


@dataclass(frozen=True)
class Citation:
    """One requirement a test cites: the item id it names, the test node id and the file line of the citation."""

    item_id: str
    test: str
    line: int


@dataclass(frozen=True)
class _Unit:
    """A span of a test file whose citations share one test and one spec context."""

    start: int
    end: int
    test: str


def test_files(root: Path) -> list[Path]:
    return sorted({path for pattern in TEST_GLOBS for path in root.glob(pattern)})


def find_citations(root: Path, path: Path) -> list[Citation]:
    """Every citation in one test file, with the test it proposes."""
    text = path.read_text(encoding="utf-8")
    module = path.relative_to(root).as_posix()
    tree = ast.parse(text)
    units = _units(tree, module)
    default = _docstring_spec(tree)
    tests = sorted(units, key=lambda unit: unit.start)
    starts = _line_starts(text)
    citations = []
    spec_by_unit: dict[_Unit | int, str] = {}
    for match in _TOKEN.finditer(_prose(text, tree, starts)):
        line = _line_of(starts, match.start())
        unit = next((u for u in units if u.start <= line <= u.end), None)
        key: _Unit | int = unit if unit is not None else line
        if spec := match["spec"] or match["prefix"]:
            spec_by_unit[key] = spec
            continue
        test = unit.test if unit is not None else _next_test(tests, line, module)
        citations += [Citation(id_, test, line) for id_ in _item_ids(match, spec_by_unit.get(key) or default)]
    return citations


def _prose(text: str, tree: ast.AST, starts: list[int]) -> str:
    """`text` with everything but its comments and docstrings blanked, so offsets and lines stay where they are."""
    docstrings = {
        (node.body[0].lineno, node.body[0].col_offset)
        for node in ast.walk(tree)
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
        and ast.get_docstring(node, clean=False) is not None
    }
    prose = [char if char == "\n" else " " for char in text]
    for token in tokenize.generate_tokens(io.StringIO(text).readline):
        if token.type == tokenize.COMMENT or (token.type == tokenize.STRING and token.start in docstrings):
            first = starts[token.start[0] - 1] + token.start[1]
            last = starts[token.end[0] - 1] + token.end[1]
            prose[first:last] = text[first:last]
    return "".join(prose)


def _item_ids(match: re.Match[str], spec: str | None) -> list[str]:
    """The source item ids one citation names; a requirement with no spec in reach names none."""
    if match["issue"]:
        return [f"R-{match['issue']}"]
    if match["skill"]:
        return [f"P-{match['skill']}-{match['module']}"]
    return [f"S{spec}-{ref}" for ref in _refs(match)] if spec is not None else []


def _units(tree: ast.Module, module: str) -> list[_Unit]:
    units = [_Unit(1, tree.body[0].end_lineno or 1, module)] if ast.get_docstring(tree) is not None else []
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            units += [_test_unit(child, f"{module}::{node.name}") for child in node.body if _is_test(child)]
        elif _is_test(node):
            units.append(_test_unit(node, module))
    return units


def _is_test(node: ast.stmt) -> bool:
    return isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith("test")


def _test_unit(node: ast.stmt, prefix: str) -> _Unit:
    decorators = node.decorator_list if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) else []
    start = min([node.lineno, *(decorator.lineno for decorator in decorators)])
    return _Unit(start, node.end_lineno or node.lineno, f"{prefix}::{getattr(node, 'name', '')}")


def _docstring_spec(tree: ast.Module) -> str | None:
    """The spec the module docstring names, when it names exactly one."""
    docstring = ast.get_docstring(tree) or ""
    specs = {
        match["spec"] or match["prefix"]
        for match in _TOKEN.finditer(docstring)
        if match["spec"] or match["prefix"]
    }
    return specs.pop() if len(specs) == 1 else None


def _next_test(tests: list[_Unit], line: int, module: str) -> str:
    return next((unit.test for unit in tests if unit.start > line and "::" in unit.test), module)


def _refs(match: re.Match[str]) -> Iterator[str]:
    first = int(match["first"])
    last = int(match["last"]) if match["last"] else first
    if not first <= last <= first + MAX_RANGE:
        last = first
    return (f"{match['kind']}-{number:03d}" for number in range(first, last + 1))


def _line_starts(text: str) -> list[int]:
    return [0] + [index + 1 for index, char in enumerate(text) if char == "\n"]


def _line_of(starts: list[int], offset: int) -> int:
    low, high = 0, len(starts)
    while high - low > 1:
        middle = (low + high) // 2
        low, high = (middle, high) if starts[middle] <= offset else (low, middle)
    return low + 1


def propose_citations(root: Path, items: list[SourceItem]) -> dict[str, list[str]]:
    """Per source item, the tests that cite it: function-level tests first, each once, in file order."""
    known = {item["id"] for item in items}
    proposed: dict[str, list[str]] = {}
    for path in test_files(root):
        for citation in find_citations(root, path):
            tests = proposed.setdefault(citation.item_id, []) if citation.item_id in known else []
            if citation.item_id in known and citation.test not in tests:
                tests.append(citation.test)
    return {id_: sorted(tests, key=lambda test: "::" not in test) for id_, tests in sorted(proposed.items())}


def proposals_yaml(root: Path, items: list[SourceItem]) -> str:
    """The proposed cited bindings, for a lane to confirm into a bindings file."""
    digests = {item["id"]: item["source"]["text_sha256"] for item in items}
    proposals = [
        {"id": id_, "kind": "cited", "test": tests[0], "bound_sha256": digests[id_]}
        for id_, tests in propose_citations(root, items).items()
    ]
    return yaml.safe_dump(proposals, sort_keys=False, width=120)
