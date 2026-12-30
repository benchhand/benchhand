# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ordered log's reading (spec 017 FR-021, FR-047): only the entries of the run asked about, and the digest of the
bytes they were read from."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from release_eval.agent_log import LogUnreadableError, append, load_log, read_log


def test_a_read_of_one_run_leaves_out_the_rows_of_another_and_of_none_and_counts_them(tmp_path: Path) -> None:
    log = tmp_path / "log.jsonl"
    append(log, "relay_start", relay="old", run="prior")
    append(log, "relay_start", relay="unstamped")
    append(log, "relay_start", relay="mine", run="this")

    loaded = load_log(log, "this")

    assert [item["relay"] for item in loaded.entries] == ["mine"]
    assert loaded.foreign == 2
    assert [item["relay"] for item in read_log(log)] == ["old", "unstamped", "mine"]


def test_the_digest_is_of_the_bytes_read_not_of_the_file_now(tmp_path: Path) -> None:
    log = tmp_path / "log.jsonl"
    append(log, "relay_start", relay="a", run="this")
    judged = load_log(log, "this")
    before = log.read_bytes()

    append(log, "relay_start", relay="b", run="this")

    assert judged.sha256 == hashlib.sha256(before).hexdigest()
    assert load_log(log, "this").sha256 != judged.sha256


def test_a_log_cut_inside_a_line_is_unreadable(tmp_path: Path) -> None:
    log = tmp_path / "log.jsonl"
    append(log, "relay_start", relay="a", run="this")
    log.write_bytes(log.read_bytes()[:-8])

    with pytest.raises(LogUnreadableError):
        load_log(log, "this")


def test_an_entry_with_a_field_no_kind_names_is_unreadable(tmp_path: Path) -> None:
    log = tmp_path / "log.jsonl"
    log.write_text('{"kind": "relay_start", "relay": "a", "argument_text": "x"}\n', encoding="utf-8")

    with pytest.raises(LogUnreadableError):
        read_log(log)
