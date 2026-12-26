# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The fixed caps on a record file read (spec 007, FR-041; ADR-0026; bead bhn-5wqf.9): a file past the byte cap, an
alias bomb, an over-deep document and a matrix with too many rows are each refused with `record.too_large` and the one limit they broke, before
any value is built. The caps are constants, not settings."""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path

import pytest
from benchhand_core.record import documents, formats, store
from benchhand_core.record.errors import RecordTooLargeError
from benchhand_core.record.evidence import guideline_files
from benchhand_core.record.evidence.guideline_files import Layer, discover
from benchhand_core.record.formats import FormatError, TooLarge, parse_yaml
from benchhand_core.record.migrate.yaml_edit import Document
from benchhand_core.record.rules import run_limits
from store_support import patch_store

PRODUCT = documents.PRODUCT

ALIAS_BOMB = (
    "a: &a [x]\n"
    f"b: &b [{', '.join(['*a'] * 10)}]\n"
    f"c: &c [{', '.join(['*b'] * 10)}]\n"
    f"d: &d [{', '.join(['*c'] * 10)}]\n"
)
"""Ten aliases a line and four lines: an expansion of thousands of alias uses from a text of thirty."""


def _refusal(root: Path, text: str | bytes) -> RecordTooLargeError:
    """The refusal of reading the product document of `root` after `text` replaces it."""
    path = root / PRODUCT.path
    path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
    with pytest.raises(RecordTooLargeError) as caught:
        store.read_document(root, PRODUCT)
    return caught.value


def test_a_file_past_the_byte_cap_is_refused_unread(lamp_arm: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The cap of a file that isn't YAML (a YAML file has the tighter `record.yaml_max_bytes`, which
    test_record_yaml_limit.py covers)."""
    parsed: list[str] = []
    patch_store(monkeypatch, "parse_csv", lambda text, schema: parsed.append(text))
    with (lamp_arm / documents.BOM.path).open("wb") as sparse:
        sparse.truncate(formats.MAX_TEXT_BYTES + 1)

    with pytest.raises(RecordTooLargeError) as caught:
        store.read_document(lamp_arm, documents.BOM)

    refusal = caught.value
    assert (refusal.code, refusal.path) == ("record.too_large", documents.BOM.path)
    assert (refusal.limit.name, refusal.limit.value) == ("record.text_bytes", formats.MAX_TEXT_BYTES)
    assert parsed == []
    assert [(f.code, f.subject) for f in refusal.findings()] == [("record.too_large", "record.text_bytes")]


def test_an_alias_bomb_is_refused_before_it_expands(lamp_arm: Path) -> None:
    assert ALIAS_BOMB.count("*") < formats.MAX_YAML_ALIASES, "it is small as text and large only as expanded"

    refusal = _refusal(lamp_arm, ALIAS_BOMB)

    assert refusal.limit.name == "record.yaml_aliases"
    with pytest.raises(TooLarge) as loader:
        parse_yaml(ALIAS_BOMB)
    assert loader.value.bound == "max_aliases"


@pytest.mark.parametrize(
    "text",
    [
        "[" * (formats.MAX_YAML_DEPTH + 1) + "]" * (formats.MAX_YAML_DEPTH + 1) + "\n",
        "&root [*root]\n",
        "a: &a {b: *a}\n",
    ],
    ids=["nested-past-the-cap", "alias-to-its-own-list", "alias-back-to-its-own-mapping"],
)
def test_an_over_deep_document_is_refused_before_a_value_is_built(lamp_arm: Path, text: str) -> None:
    refusal = _refusal(lamp_arm, text)

    assert refusal.limit.name == "record.yaml_depth"
    with pytest.raises(TooLarge) as loader:
        parse_yaml(text)
    assert loader.value.bound == "max_depth"


ROW_CAP = 3


@pytest.fixture
def small_row_cap(monkeypatch: pytest.MonkeyPatch) -> int:
    """The row cap both readers apply, lowered to `ROW_CAP` (a header and 100_000 rows is a 30 s build)."""
    assert store.CSV_ROWS.value == formats.MAX_CSV_ROWS, "the reported cap is the enforced one"
    monkeypatch.setattr(formats, "MAX_CSV_ROWS", ROW_CAP)
    patch_store(monkeypatch, "CSV_ROWS", replace(store.CSV_ROWS, value=ROW_CAP))
    return ROW_CAP


def test_a_matrix_past_the_row_cap_is_refused_before_any_row_is_built(
    lamp_arm: Path, small_row_cap: int
) -> None:
    """A small matrix can hold millions of rows; the count is checked as the rows are read."""
    header = (lamp_arm / documents.VERIFICATION.path).read_text().splitlines()[0]
    text = header + "\n" + "x\n" * (small_row_cap + 1)
    assert len(text) < formats.MAX_TEXT_BYTES, "it is under the byte cap, so only the row cap refuses it"

    with pytest.raises(RecordTooLargeError) as by_header:
        store.matrix_from_text(text)
    with pytest.raises(TooLarge) as parsed:
        formats.parse_csv(text, store.contracts.schema(documents.VERIFICATION.contract))

    assert (by_header.value.limit.name, by_header.value.limit.value) == ("record.csv_rows", small_row_cap)
    assert parsed.value.bound == "max_rows"


def test_a_matrix_at_the_row_cap_is_read(small_row_cap: int) -> None:
    matrix, errors = store.matrix_from_text("name\n" + "x\n" * small_row_cap)

    assert len(matrix.rows) == small_row_cap
    assert errors  # the header and each row are faulty; the cap alone refuses nothing


def test_the_migration_editor_composes_under_the_same_caps() -> None:
    """The one bounded loader serves every YAML parse of project input, so a migration's targeted editor refuses
    the alias bomb too, as a format error, instead of composing it."""
    with pytest.raises(TooLarge):
        Document.parse(ALIAS_BOMB)


def test_an_alias_counts_the_depth_of_the_node_it_names() -> None:
    """An alias to an already composed collection adds that collection's height where the alias stands."""
    half = formats.MAX_YAML_DEPTH // 2 + 1
    deep = "[" * half + "]" * half
    text = f"a: &deep {deep}\nb: " + "[" * (half - 1) + "*deep" + "]" * (half - 1) + "\n"

    with pytest.raises(TooLarge) as refusal:
        parse_yaml(text)

    assert refusal.value.bound == "max_depth"


def test_a_save_past_both_byte_caps_is_refused_by_the_yaml_cap_and_keeps_the_existing_bytes(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = store.load_record(lamp_arm)
    before = (lamp_arm / PRODUCT.path).read_bytes()
    yaml_bound = len(before) + 512
    text_bound = yaml_bound + 512
    patch_store(monkeypatch, "MAX_DOCUMENT_BYTES", replace(store.MAX_DOCUMENT_BYTES, value=text_bound))
    product = record.product.model_copy(update={"general_tolerance": "t" * (text_bound + 1)})

    with run_limits.in_force(yaml_bytes=yaml_bound), pytest.raises(RecordTooLargeError) as refused:
        store.save_document(lamp_arm, PRODUCT, product)

    assert (refused.value.limit.name, refused.value.limit.value) == ("record.yaml_max_bytes", yaml_bound)
    assert (lamp_arm / PRODUCT.path).read_bytes() == before


def test_a_guideline_file_past_the_byte_cap_or_not_a_regular_file_is_refused_unread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(guideline_files, "MAX_TEXT_BYTES", 64)
    (tmp_path / "big.yaml").write_bytes(b"#" * 65)
    os.mkfifo(tmp_path / "fifo.yaml")  # reading a FIFO with no writer would block

    catalog = discover([Layer(tmp_path)])

    assert sorted(refusal.path for refusal in catalog.refused) == ["big.yaml", "fifo.yaml"]
    assert all("cannot read the file" in refusal.problems[0] for refusal in catalog.refused)
    assert catalog.sets == {}


def test_a_nul_byte_is_a_format_error_at_its_line_and_column() -> None:
    with pytest.raises(FormatError) as raised:
        parse_yaml("a: 1\nb:\x00\n")
    assert (raised.value.line, raised.value.column) == (2, 3)
    assert str(raised.value) == "line 2: is not valid YAML, at column 3"
