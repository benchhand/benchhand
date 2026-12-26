# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Limits that a consumer read as their defaults take the value in force for the call (bead bhn-04j49): the result
store's caps and the provider connection's timers. A consumer given its own value keeps it, and one given none, with
nothing in force, reads the entry's default."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.config import in_force
from benchhand_core.config.limits import REGISTRY, resolve_limits
from benchhand_core.config.load import ConfigPaths, load_config
from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.envelope.store import MARKER_BYTES, HandleRefused, ResultStore
from benchhand_core.middleware.step import CallContext, Surface
from benchhand_core.providers.deadlines import DeadlinePolicy

NOT_SAVED = "envelope.handle_not_saved"
EXPIRED = "envelope.handle_expired"


def _context() -> CallContext:
    return CallContext(
        project_root=Path("/p/one"), session_id="s1", call_id="c1", benchhand_version="0", surface=Surface.mcp
    )


def _whole(index: int, size: int = 1_000):  # noqa: ANN202
    return build(ResultParts(status=EnvelopeStatus.ok, payload={"part": str(index % 10) * size}))


def _code(store: ResultStore, context: CallContext, handle: str) -> str | None:
    found = store.lookup(context, handle)
    return found.code if isinstance(found, HandleRefused) else None


def test_a_result_over_the_store_limit_in_force_is_not_saved_and_one_outside_it_is() -> None:
    store, context = ResultStore(), _context()
    size = len(_whole(1).model_dump_json(exclude_none=True))

    with in_force.in_force(resolve_limits([], {"envelope.store_max_result_bytes": size - 1})):
        inside = store.save(context, _whole(1))
    outside = store.save(context, _whole(1))

    assert _code(store, context, inside) == NOT_SAVED
    assert _code(store, context, outside) is None


def test_a_session_keeps_the_results_the_limit_in_force_allows() -> None:
    store, context = ResultStore(), _context()

    with in_force.in_force(resolve_limits([], {"envelope.store_max_session_results": 1})):
        first = store.save(context, _whole(1))
        second = store.save(context, _whole(2))

    assert store.session_results(context) == 1
    assert _code(store, context, first) is not None
    assert _code(store, context, second) is None


def test_a_limit_given_to_the_store_wins_over_the_one_in_force() -> None:
    store, context = ResultStore(max_session_results=2), _context()

    with in_force.in_force(resolve_limits([], {"envelope.store_max_session_results": 1})):
        store.save(context, _whole(1))
        store.save(context, _whole(2))

    assert store.session_results(context) == 2


def test_a_connections_timers_are_the_resolved_limits_with_the_run_limit_flag_over_the_file(
    tmp_path: Path,
) -> None:
    project = tmp_path / "benchhand.toml"
    project.write_text("[providers]\nshutdown_timeout_s = 9\nrequest_queue_length = 5\n", encoding="utf-8")
    paths = ConfigPaths(user_file=tmp_path / "user.toml", project_file=project, home=tmp_path)
    loaded = load_config(paths, limit_paths=REGISTRY.key_paths())

    from_file = DeadlinePolicy.from_config(loaded.layers, resolve_limits(loaded.layers))
    from_flag = DeadlinePolicy.from_config(
        loaded.layers, resolve_limits(loaded.layers, {"providers.shutdown_timeout_s": 3})
    )

    assert (from_file.shutdown_s, from_file.request_queue_length) == (9, 5)
    assert (from_flag.shutdown_s, from_flag.request_queue_length) == (3, 5)
    assert DeadlinePolicy().shutdown_s == 5
    assert DeadlinePolicy().request_queue_length == 64


def test_nothing_in_force_reads_the_default() -> None:
    assert in_force.current() is None
    with in_force.in_force(None):
        assert in_force.current() is None


def test_the_stderr_ring_is_never_smaller_than_the_largest_tail() -> None:
    """The ring's minimum equals its default on purpose (bead bhn-04j49): it is the tail's ceiling, so the tail the
    ring is cut into always fits and a project can only raise the ring."""
    entries = {entry.name: entry for entry in REGISTRY.entries()}
    ring, tail = entries["providers.stderr_ring_bytes"], entries["providers.stderr_tail_bytes"]

    assert ring.minimum == ring.default == tail.ceiling


@pytest.mark.parametrize("limit", [1, MARKER_BYTES - 1, MARKER_BYTES, 4 * MARKER_BYTES])
def test_a_save_never_leaves_a_session_more_bytes_than_the_session_limit_in_force(limit: int) -> None:
    # Under one marker's size not even a marker fits: the handle is expired, never a marker kept over the limit.
    store, context = ResultStore(), _context()

    with in_force.in_force(resolve_limits([], {"envelope.store_max_session_bytes": limit})):
        handles = [store.save(context, _whole(index)) for index in range(3)]

    assert store.session_bytes(context) <= limit
    expected = EXPIRED if limit < MARKER_BYTES else NOT_SAVED
    assert _code(store, context, handles[-1]) == expected
