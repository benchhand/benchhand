# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F2 over the project TOML file kinds, with test_f03's decision cell (bead bhn-yxm1r.4, M1.4, INV-9; ports
``test_f02_record_files.py`` and the decision cell of ``test_f03_decision_policy.py``; spec 017 FR-027 to FR-030).

Each file kind of a project is a cell: a part, requirements, materials, interfaces, machines, the flow, the
assembly, a decision whose TOML front matter sits between ``+++`` lines, and ``benchhand.toml``, read through
the settings loader and its capped read, with the project's rule that an empty file is ``record.empty``. Its valid
files are the M1.3 fixtures, which stand in for ``lamp-fdm``'s until M1.5 lands it. Each generated example changes one place in a valid file,
as a structure-aware mutation of its document or as random bytes at one place in its text, writes it into the
cell's project folder and loads it with the kind's loader. Every changed file loads to a model or gives a named
finding, and none raises (the oracle is ``check_loaded``). The policy cell of test_f03 is the flow cell: ``gates.toml``
became ``flow.toml`` (design-v8.4 §5)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st
from project_fuzz_support import (
    BY_NAME,
    KIND_NAMES,
    Kind,
    check_loaded,
    document_of,
    invalid_text,
    text_of,
    write,
)
from release_eval.mutate import mutated_documents

pytestmark = pytest.mark.fuzz


@pytest.fixture
def cell(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("f02-cell")


# Seeds: each kind's valid files and its invalid variant


@pytest.mark.parametrize("kind", KIND_NAMES)
def test_each_kind_s_valid_files_load_to_a_model_with_no_finding(kind: str, cell: Path) -> None:
    spec = BY_NAME[kind]
    for index in range(len(spec.fixtures)):
        write(cell, spec, spec.valid_text(index))

        loaded = spec.load(cell)

        assert loaded.findings == ()
        assert loaded.model is not None


@pytest.mark.parametrize("kind", KIND_NAMES)
def test_each_kind_s_invalid_variant_is_a_schema_finding_and_keeps_its_document(
    kind: str, cell: Path
) -> None:
    spec = BY_NAME[kind]
    write(cell, spec, invalid_text(spec))

    loaded = spec.load(cell)

    assert loaded.model is None
    assert loaded.document is not None
    assert {finding.code for finding in loaded.findings} == {spec.invalid_code}
    assert all(finding.pointer is not None for finding in loaded.findings)


# The generated cells


def document_cell(cell: Path, spec: Kind) -> Callable[[Any], None]:
    def run(document: dict[str, Any]) -> None:
        try:
            text = text_of(spec, document)
        except Exception:  # noqa: BLE001 - tomlkit refuses a document TOML can't hold, such as a null
            assume(False)
            return
        write(cell, spec, text)
        check_loaded(spec.load(cell))

    return run


@pytest.mark.fuzz_generation
@pytest.mark.parametrize("kind", KIND_NAMES)
def test_f02_document_cell(kind: str, cell: Path) -> None:
    """A valid file's document with one place changed: a key left out, a value of the wrong type, a huge list, a deep
    nesting, a duplicated list element or a bad unit."""
    spec = BY_NAME[kind]
    bases = [document_of(spec, index) for index in range(len(spec.fixtures))]

    given(mutated_documents(bases))(document_cell(cell, spec))()


@st.composite
def damaged_bytes(draw: st.DrawFn, text: bytes) -> bytes:
    """``text`` with one place changed: a span replaced by random bytes, random bytes inserted or a span cut out."""
    start = draw(st.integers(0, len(text)))
    end = draw(st.integers(start, min(len(text), start + 32)))
    junk = draw(st.binary(max_size=16))
    return draw(
        st.sampled_from(
            [text[:start] + junk + text[end:], text[:start] + junk + text[start:], text[:start] + text[end:]]
        )
    )


@pytest.mark.fuzz_generation
@pytest.mark.parametrize("kind", KIND_NAMES)
def test_f02_bytes_cell(kind: str, cell: Path) -> None:
    """A valid file's bytes with one place changed: random bytes in a span, inserted or a span cut out, so the file
    may not be UTF-8, TOML or its contract."""
    spec = BY_NAME[kind]
    base = spec.valid_text().encode("utf-8")

    @given(damaged_bytes(base))
    def run(changed: bytes) -> None:
        write(cell, spec, changed)
        check_loaded(spec.load(cell))

    run()
