# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Which tests tests/heavy-tests.txt marks `heavy` (tools/pytest_env)."""

from __future__ import annotations

import benchhand_pytest_env as env


def test_a_function_entry_marks_every_case_even_when_a_parameter_holds_a_double_colon() -> None:
    entries = frozenset({"tests/test_a.py::test_b"})

    assert env.is_heavy("tests/test_a.py::test_b[::1]", entries)
    assert env.is_heavy("tests/test_a.py::test_b[x]", entries)
    assert not env.is_heavy("tests/test_a.py::test_bc", entries)


def test_a_full_node_id_with_a_hash_in_its_parameter_is_one_entry(monkeypatch, tmp_path) -> None:
    listing = tmp_path / "heavy.txt"
    listing.write_text(
        "# a comment line\ntests/test_a.py::test_b[x#y]  # 2.0 s slowest case\ntests/test_c.py  # a whole file\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(env, "HEAVY_LIST", listing)

    entries = env._heavy_entries()

    assert entries == {"tests/test_a.py::test_b[x#y]", "tests/test_c.py"}
    assert env.is_heavy("tests/test_a.py::test_b[x#y]", entries)
    assert env.is_heavy("tests/test_c.py::test_any[1]", entries)
    assert not env.is_heavy("tests/test_a.py::test_b[x]", entries)
