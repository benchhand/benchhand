# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The YAML bounds of the gate machinery's files (spec 001, FR-063; ADR-0026): `flow/policy.py` and the record rule
over the packaged flow.yaml refuse a file over the fixed size or depth, or with an alias to a collection, before they
parse it. The TOML flow has none of these (`test_loader.py`). This module goes with `gateflow/` in M5.7e."""

from __future__ import annotations

from pathlib import Path

import yaml
from benchhand_contracts import schema_at
from benchhand_core.flow import findings
from benchhand_core.flow.limits import over_byte_bound
from benchhand_core.gateflow.bounds import file_bound
from benchhand_core.record import documents
from benchhand_core.record.formats import MAX_TEXT_BYTES, MAX_YAML_DEPTH

SHIPPED = Path(__file__).resolve().parents[2] / "src" / "benchhand_core" / "flow" / "data"
SECRET = "hunter2-sensitive"  # gitleaks:allow (a synthetic sensitive literal the findings must never show)


def _padded(text: str, size: int) -> bytes:
    """`text` with a trailing YAML comment that brings it to `size` bytes. The comment holds the sensitive literal,
    so a finding that quoted the file would show it."""
    raw = (text if text.endswith("\n") else text + "\n").encode() + f"# {SECRET} ".encode()
    assert len(raw) < size
    return raw + b"x" * (size - len(raw))


def test_a_file_over_the_text_cap_is_refused_before_it_is_parsed() -> None:
    example = schema_at("https://benchhand.dev/contracts/record/policy.schema.json")["examples"][1]
    text = yaml.safe_dump(example, sort_keys=False)
    over = file_bound(documents.POLICY.path, _padded(text, MAX_TEXT_BYTES + 1))
    assert over is not None
    assert (over.code, over.file, over.pointer, over.line, over.excerpt) == (
        findings.LIMIT_EXCEEDED,
        "design/policy.yaml",
        "",
        None,
        None,
    )
    assert "fixed text-read cap" in over.message
    assert SECRET not in over.message
    assert file_bound(documents.POLICY.path, _padded(text, MAX_TEXT_BYTES)) is None


def test_a_file_nested_past_the_yaml_depth_is_refused_before_it_is_parsed() -> None:
    nested = "a: " + "[" * MAX_YAML_DEPTH + "]" * MAX_YAML_DEPTH + "\n"
    over = file_bound("flow.yaml", nested.encode())
    assert over is not None
    assert (over.code, over.file) == (findings.LIMIT_EXCEEDED, "flow.yaml")
    assert (
        file_bound(
            "flow.yaml", ("a: " + "[" * (MAX_YAML_DEPTH - 1) + "]" * (MAX_YAML_DEPTH - 1) + "\n").encode()
        )
        is None
    )


def test_an_alias_to_a_collection_is_refused_and_one_to_a_scalar_is_not() -> None:
    refused = file_bound("flow.yaml", f"{SECRET}: &loop [a, *loop]\n".encode())
    assert refused is not None
    assert (refused.code, refused.file, refused.line) == (findings.ALIAS_NOT_ALLOWED, "flow.yaml", 1)
    assert SECRET not in refused.message
    assert file_bound("flow.yaml", b"a: &x 1\nb: *x\n") is None


def test_an_oversized_version_directive_is_left_to_the_parse_after() -> None:
    raw = ("%YAML 1." + "9" * 5000 + "\n---\na: 1\n").encode()
    assert len(raw) < MAX_TEXT_BYTES
    assert file_bound("flow.yaml", raw) is None


def test_the_shipped_yaml_files_are_within_the_bounds() -> None:
    names = [
        "flow.yaml",
        "hybrid.yaml",
        "hybrid-2.yaml",
        *sorted(p.name for p in SHIPPED.glob("*.celpolicy")),
    ]
    assert len(names) == 7
    for name in names:
        assert file_bound(name, (SHIPPED / name).read_bytes()) is None, name


def test_the_byte_bound_alone_names_the_cap() -> None:
    over = over_byte_bound("flow.toml")
    assert (over.code, over.file, over.line) == (findings.LIMIT_EXCEEDED, "flow.toml", None)
    assert str(MAX_TEXT_BYTES) in over.message
