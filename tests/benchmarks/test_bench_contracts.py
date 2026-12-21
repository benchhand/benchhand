# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Benchmarks of the contract validator the middleware chain calls: every packaged example of the provider
protocol's message shapes judged once, and the same messages with their first required key dropped."""

from __future__ import annotations

from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_contracts.validation import _registry
from pytest_codspeed import BenchmarkFixture

PROTOCOL = "https://benchhand.github.io/benchhand/contracts/provider/protocol.schema.json"

Message = tuple[str, Any]


def _shapes() -> dict[str, Any]:
    return _registry().contents(PROTOCOL)["$defs"]


@pytest.fixture(scope="module")
def valid_messages() -> list[Message]:
    """The valid examples of the protocol's message shapes, each with the id of its shape."""
    return [
        (f"{PROTOCOL}#/$defs/{name}", example)
        for name, shape in _shapes().items()
        for example in shape.get("examples", [])
    ]


@pytest.fixture(scope="module")
def invalid_messages() -> list[Message]:
    """The valid examples of the shapes that require keys, each with its first required key dropped. Each is judged
    once here, outside the measured call, to prove it breaks its shape."""
    messages = [
        (
            f"{PROTOCOL}#/$defs/{name}",
            {key: value for key, value in example.items() if key != shape["required"][0]},
        )
        for name, shape in _shapes().items()
        if shape.get("required")
        for example in shape.get("examples", [])
        if isinstance(example, dict) and shape["required"][0] in example
    ]
    assert messages
    assert all(violations(schema_id, instance) for schema_id, instance in messages)
    return messages


def judge_all(messages: list[Message]) -> int:
    return sum(len(violations(schema_id, instance)) for schema_id, instance in messages)


def test_validate_the_valid_protocol_messages(
    valid_messages: list[Message], bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    assert valid_messages
    found = benchmark(judge_all, valid_messages)
    assert found == 0


def test_validate_the_invalid_protocol_messages(
    invalid_messages: list[Message], bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    found = benchmark(judge_all, invalid_messages)
    assert found >= len(invalid_messages)
