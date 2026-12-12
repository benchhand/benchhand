# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A read error of malformed input keeps its file and its line (spec 008 FR-035, bead bhn-hzwe; quickstart.md
scenario 4). Ports the prototype's behaviour of reference/skills/cad-record/tests/test_yaml_loader.py:122 (a YAML
error names its file) and test_validate.py:501 (a malformed value gives a finding and the run goes on)."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.envelope import ResultParts, build
from benchhand_core.record import store
from benchhand_core.record.finding import Finding
from benchhand_core.record.formats import FormatError, parse_yaml, split_front_matter

FINDING_ID = "https://benchhand.github.io/benchhand/contracts/common/finding.schema.json"
PRODUCT = "design/product.yaml"


def unreadable(root: Path) -> list[Finding]:
    """The findings of every read error of the project at ``root``; reading raises nothing."""
    return [finding for error in store.read_record(root).errors for finding in error.findings()]


def test_a_yaml_error_gives_one_finding_with_the_file_the_line_and_the_column(lamp_arm: Path) -> None:
    (lamp_arm / "design/interfaces.yaml").write_text(
        "interfaces:\n  - id: IF-001\n  bad: [unclosed\n", encoding="utf-8"
    )
    [finding] = unreadable(lamp_arm)
    assert finding.code == "record.unreadable"
    assert finding.path == "design/interfaces.yaml"
    assert (finding.line, finding.column) == (3, 3)
    assert "line 3" in finding.message
    assert violations(FINDING_ID, finding.model_dump(mode="json", exclude_none=True)) == []


def test_the_error_result_names_the_file_and_line_in_its_guidance(lamp_arm: Path) -> None:
    (lamp_arm / "design/interfaces.yaml").write_text("interfaces: [unclosed\n", encoding="utf-8")
    envelope = build(ResultParts(status=EnvelopeStatus.error, findings=unreadable(lamp_arm)))
    assert envelope.status is EnvelopeStatus.error
    assert [finding.code for finding in envelope.findings] == ["record.unreadable"]
    assert envelope.guidance is not None
    assert 'at "design/interfaces.yaml:2:1"' in envelope.guidance


def test_a_malformed_file_is_a_finding_and_the_read_goes_on(lamp_arm: Path) -> None:
    (lamp_arm / "design/interfaces.yaml").write_text("interfaces: [unclosed\n", encoding="utf-8")
    bom = lamp_arm / "design/bom.csv"
    lines = bom.read_text(encoding="utf-8").splitlines()
    cells = lines[2].split(",")
    cells[3] = "1" * 5000  # qty; int() refuses more than 4300 digits
    lines[2] = ",".join(cells)
    bom.write_text("\n".join(lines) + "\n", encoding="utf-8")

    read = store.read_record(lamp_arm)

    found = {finding.path: finding.line for finding in unreadable(lamp_arm)}
    assert found == {"design/interfaces.yaml": 2, "design/bom.csv": 3}
    assert read.product is not None, "the files that read fine are still read"


def test_a_csv_row_with_the_wrong_width_names_its_line(lamp_arm: Path) -> None:
    bom = lamp_arm / "design/bom.csv"
    lines = bom.read_text(encoding="utf-8").splitlines()
    lines[3] += ",extra"
    bom.write_text("\n".join(lines) + "\n", encoding="utf-8")
    [finding] = [item for item in unreadable(lamp_arm) if item.path == "design/bom.csv"]
    assert finding.line == 4


def test_a_yaml_error_in_decision_front_matter_names_the_line_in_the_file() -> None:
    with pytest.raises(FormatError) as raised:
        split_front_matter("---\nid: DR-001\nstatus: [unclosed\n---\nbody\n")
    assert (raised.value.line, raised.value.column) == (4, 1)
    assert str(raised.value).startswith("line 4:")


def test_front_matter_that_starts_with_a_byte_order_mark_parses_and_keeps_its_file_lines() -> None:
    # The parser drops a mark at the start of its text; an offset must not push the mark off the start.
    front, body = split_front_matter("---\n\ufeffid: DR-001\n---\nbody\n")
    assert front == {"id": "DR-001"}
    assert body == "body\n"
    with pytest.raises(FormatError) as raised:
        split_front_matter("---\n\ufeffid: DR-001\nid: DR-002\n---\nbody\n")
    assert (raised.value.line, raised.value.column) == (3, 1)
    assert str(raised.value).startswith("line 3:")


def test_a_yaml_error_keeps_the_parsers_line_but_never_quotes_the_text() -> None:
    with pytest.raises(FormatError) as raised:
        parse_yaml("a: 1\nb: [token-looking-text\n")
    assert raised.value.line == 3
    assert "token-looking-text" not in str(raised.value)
