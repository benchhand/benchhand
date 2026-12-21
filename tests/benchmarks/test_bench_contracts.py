# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Benchmarks of the contract validator the middleware chain calls: every packaged example of the provider
protocol's message shapes judged once, and the same messages with their first key dropped."""

from __future__ import annotations

from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_contracts.validation import _registry
from pytest_codspeed import BenchmarkFixture

PROTOCOL = "https://benchhand.github.io/benchhand/contracts/provider/protocol.schema.json"

Message = tuple[str, Any]


@pytest.fixture(scope="module")
def valid_messages() -> list[Message]:
    """The valid examples of the protocol's message shapes, each with the id of its shape."""
    shapes = _registry().contents(PROTOCOL)["$defs"]
    return [
        (f"{PROTOCOL}#/$defs/{name}", example)
        for name, shape in shapes.items()
        for example in shape.get("examples", [])
    ]


def judge_all(messages: list[Message]) -> int:
    return sum(len(violations(schema_id, instance)) for schema_id, instance in messages)


def test_validate_the_valid_protocol_messages(
    valid_messages: list[Message], bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    assert valid_messages
    found = benchmark(judge_all, valid_messages)
    assert found == 0


def test_validate_the_invalid_protocol_messages(
    valid_messages: list[Message], bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    invalid = [
        (schema_id, dict(list(instance.items())[1:]))
        for schema_id, instance in valid_messages
        if isinstance(instance, dict) and instance
    ]
    found = benchmark(judge_all, invalid)
    assert found > 0
