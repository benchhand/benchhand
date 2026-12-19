# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Structure-aware mutations of record documents for F2 (spec 017 FR-027, FR-029, US5 scenario 2).

A mutation starts from a legal document, the seed project's own file or a contract example, and changes one place
in it: a key left out, a value of the wrong type, a huge list, a deep nesting, a duplicated list element (a
duplicate id) or a bad unit. The base documents come from the published contract examples and the seed project;
no shape is written here (ADR-0017)."""

from __future__ import annotations

import copy
import csv
import io
import json
import re
from collections.abc import Mapping, Sequence
from importlib.resources import files
from typing import Any

import yaml
from benchhand_contracts import schema_at
from benchhand_contracts.validation import violations
from benchhand_core.record.contracts import schema as record_schema
from benchhand_core.record.formats import FormatError, parse_csv, parse_csv_by_header
from hypothesis import strategies as st

CONTRACTS = "https://benchhand.github.io/benchhand/contracts/"
HUGE_LIST = 2000
"""The length of a huge list."""
DEEP_NESTING = (64, 256)
"""The fewest and most levels of a deep nesting."""
BAD_UNIT = "furlong"
MUTATIONS = ("missing_key", "wrong_type", "huge_list", "deep_nesting", "duplicate_id", "bad_unit")
_QUANTITY = re.compile(r"^(?P<number>[-+]?\d+(?:\.\d+)?)\s*(?P<unit>\S+)$")
_WRONG = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(),
    st.floats(allow_nan=False),
    st.text(max_size=20),
    st.lists(st.integers(), max_size=3),
    st.dictionaries(st.text(max_size=5), st.integers(), max_size=2),
)

Path_ = tuple[str | int, ...]


def contract_id(contract: str) -> str:
    return f"{CONTRACTS}record/{contract}.schema.json"


def contract_examples(contract: str) -> list[Any]:
    """The valid examples the published contract of ``contract`` carries, for a CSV file one row each."""
    document = json.loads(
        (files("benchhand_contracts") / "examples" / "record" / f"{contract}.examples.json").read_text()
    )
    cases = [case for case in document["cases"] if case["schema_id"] == contract_id(contract)]
    return [copy.deepcopy(example) for case in cases for example in case["valid"]]


def contract_problems(contract: str, document: Any, csv_rows: bool) -> list[str]:
    """What the published contract says is wrong with ``document``, row by row for a CSV file."""
    rows = document if csv_rows and isinstance(document, list) else [document]
    return [str(found) for row in rows for found in violations(contract_id(contract), row)]


def _keyed_rows(text: str, schema: dict[str, Any], columns: tuple[str, ...]) -> tuple[list[str], list[Any]]:
    table = parse_csv_by_header(text, schema, columns)
    faults = [f"missing column {name}" for name in table.missing]
    faults += [f"unknown column {name}" for name in table.unknown]
    faults += [f"duplicated column {name}" for name in table.duplicated]
    faults += [f"line {row.line}: {row.width} cells" for row in table.rows if row.width != len(table.header)]
    return faults, [dict(row.cells) for row in table.rows]


def csv_problems(contract: str, text: str, keyed_columns: tuple[str, ...] | None) -> list[str]:
    """What is wrong with the CSV file ``text`` as the record's own decoder reads it: by header name when
    ``keyed_columns`` names the columns, as verification.csv is read, else in the row contract's column order;
    then each decoded row against the row contract. Text the decoder refuses is one problem."""
    schema = record_schema(contract)
    try:
        if keyed_columns is None:
            faults, rows = [], parse_csv(text, schema)
        else:
            faults, rows = _keyed_rows(text, schema, keyed_columns)
    except FormatError as error:
        return [f"unreadable: {error}"]
    return faults + contract_problems(contract, rows, csv_rows=True)


def without_first_needed_member(contract: str, document: Any) -> Any:
    """``document`` with the first member its contract's root needs left out, row by row for CSV rows: the
    invalid variant of a legal seed."""
    needed = _root_schema(contract).get("required", [])
    if not needed:
        raise ValueError(f"the {contract} contract needs no member")
    if isinstance(document, list):
        return [{key: value for key, value in row.items() if key != needed[0]} for row in document]
    return {key: value for key, value in document.items() if key != needed[0]}


def _root_schema(contract: str) -> Mapping[str, Any]:
    return schema_at(contract_id(contract))


# Places in a document


def places(document: Any, at: Path_ = ()) -> list[Path_]:
    """Every place in ``document``, the root first, by its key and index path."""
    found = [at]
    if isinstance(document, dict):
        for key, value in document.items():
            found.extend(places(value, (*at, key)))
    elif isinstance(document, list):
        for index, value in enumerate(document):
            found.extend(places(value, (*at, index)))
    return found


def _get(document: Any, at: Path_) -> Any:
    for part in at:
        document = document[part]
    return document


def _set(document: Any, at: Path_, value: Any) -> Any:
    if not at:
        return value
    _get(document, at[:-1])[at[-1]] = value
    return document


def _bad_unit(value: Any) -> Any:
    match = _QUANTITY.match(value) if isinstance(value, str) else None
    return f"{match['number']} {BAD_UNIT}" if match else f"12 {BAD_UNIT}"


def _drop(document: Any, at: Path_) -> Any:
    if not at:
        return {}
    parent = _get(document, at[:-1])
    del parent[at[-1]]
    return document


def _duplicate(document: Any, at: Path_) -> Any:
    value = _get(document, at)
    if isinstance(value, list) and value:
        value.append(copy.deepcopy(value[0]))
        return document
    if at and isinstance(_get(document, at[:-1]), list):
        _get(document, at[:-1]).append(copy.deepcopy(value))
        return document
    return _set(document, at, [value, copy.deepcopy(value)])


@st.composite
def mutated_documents(draw: st.DrawFn, bases: Sequence[Any]) -> Any:
    """One base document of ``bases`` with one place changed by one of ``MUTATIONS``."""
    document = copy.deepcopy(draw(st.sampled_from(bases)))
    at = draw(st.sampled_from(places(document)))
    mutation = draw(st.sampled_from(MUTATIONS))
    if mutation == "missing_key":
        return _drop(document, at)
    if mutation == "huge_list":
        return _set(document, at, [copy.deepcopy(_get(document, at))] * HUGE_LIST)
    if mutation == "deep_nesting":
        nested = _get(document, at)
        for _ in range(draw(st.integers(*DEEP_NESTING))):
            nested = [nested]
        return _set(document, at, nested)
    if mutation == "duplicate_id":
        return _duplicate(document, at)
    if mutation == "bad_unit":
        return _set(document, at, _bad_unit(_get(document, at)))
    return _set(document, at, draw(_WRONG))


# File text


def document_text(document: Any, csv_rows: bool) -> str:
    """The file text of ``document``: YAML, or for a CSV file its rows, one column per key in first-seen order. A
    CSV document whose rows aren't all objects is written as its JSON text, a malformed file."""
    if not csv_rows:
        return yaml.safe_dump(document, sort_keys=False, allow_unicode=True)
    if not isinstance(document, list) or not all(isinstance(row, dict) for row in document):
        return json.dumps(document)
    columns = list(dict.fromkeys(str(key) for row in document for key in row))
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    writer.writerows({str(key): value for key, value in row.items()} for row in document)
    return buffer.getvalue()


def read_document(text: str, csv_rows: bool) -> Any:
    """A record file's text as a document: its YAML, or its CSV rows."""
    if csv_rows:
        return list(csv.DictReader(io.StringIO(text)))
    return yaml.safe_load(text)


DECISION_BODY = "# A decision\n\nThe body that the fuzzed front matter stands over.\n"
"""The Markdown body of a fuzzed decision record: F3 changes the front matter, which the decision contract shapes."""


def front_matter_text(document: Any, body: str = DECISION_BODY) -> str:
    """A decision record's file text: ``document`` as the YAML front matter between ``---`` lines, then ``body``."""
    front = yaml.safe_dump(document, sort_keys=False, allow_unicode=True)
    return f"---\n{front}---\n{body}"


def read_front_matter(text: str) -> Any:
    """The front matter of a decision record's text, as a JSON document: a date is its ISO text, so the mutated
    document and its reproducer are plain JSON."""
    return json.loads(json.dumps(yaml.safe_load(text.split("---\n", 2)[1]), default=str))
