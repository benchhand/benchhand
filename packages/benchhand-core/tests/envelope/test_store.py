# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The result store's limits, drop-oldest order and whole-or-nothing saves (spec 008, FR-048; research R12;
security review S4; task review T4)."""

from __future__ import annotations

import tracemalloc
from pathlib import Path

from benchhand_contracts import Envelope
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.envelope.limits import (
    STORE_RESULT_MAX_BYTES,
    STORE_SESSION_MAX_BYTES,
    STORE_SESSION_MAX_RESULTS,
)
from benchhand_core.envelope.store import (
    DROPPED_HANDLES_MAX,
    HANDLE_EXPIRED,
    HANDLE_NOT_SAVED,
    HANDLE_UNKNOWN,
    MARKER_BYTES,
    HandleRefused,
    PartFound,
    ResultStore,
)
from benchhand_core.middleware.step import CallContext, Surface

# One result of ``whole(index, 1_000)`` is 1,100 to 1,150 bytes of JSON, so a session limit of 3,600 holds three.
ONE_KB = 1_000
THREE_RESULTS = 3_600


def context(project: str = "/p/one", session: str = "s1") -> CallContext:
    return CallContext(
        project_root=Path(project),
        session_id=session,
        call_id="c1",
        benchhand_version="0",
        surface=Surface.mcp,
    )


def whole(index: int, size: int = ONE_KB) -> Envelope:
    """A whole result whose payload is ``size`` characters of the digit ``index`` mod 10, so each differs."""
    payload = {"part": str(index % 10) * size}
    return build(ResultParts(status=EnvelopeStatus.ok, payload=payload))


def returns_part(store: ResultStore, ctx: CallContext, handle: str, index: int) -> bool:
    found = store.lookup(ctx, handle)
    return isinstance(found, PartFound) and found.part == 1 and found.whole == whole(index)


def refusal(store: ResultStore, ctx: CallContext, handle: str) -> str:
    found = store.lookup(ctx, handle)
    assert isinstance(found, HandleRefused)
    return found.code


def test_defaults_are_the_spec_numbers() -> None:
    assert STORE_RESULT_MAX_BYTES == 16_777_216
    assert STORE_SESSION_MAX_BYTES == 67_108_864
    assert STORE_SESSION_MAX_RESULTS == 256


def test_saved_result_comes_back_whole() -> None:
    store, ctx = ResultStore(), context()
    handle = store.save(ctx, whole(7))
    assert returns_part(store, ctx, handle, 7)


def test_session_byte_limit_drops_oldest() -> None:
    store, ctx = ResultStore(max_session_bytes=THREE_RESULTS), context()
    handles = [store.save(ctx, whole(i)) for i in range(3)]
    assert all(returns_part(store, ctx, h, i) for i, h in enumerate(handles))
    handles.append(store.save(ctx, whole(3)))
    assert refusal(store, ctx, handles[0]) == HANDLE_EXPIRED
    assert [returns_part(store, ctx, h, i) for i, h in enumerate(handles) if i > 0] == [True, True, True]
    handles.append(store.save(ctx, whole(4)))
    assert refusal(store, ctx, handles[1]) == HANDLE_EXPIRED
    assert refusal(store, ctx, handles[0]) == HANDLE_EXPIRED
    assert [returns_part(store, ctx, h, i) for i, h in enumerate(handles) if i > 1] == [True, True, True]
    assert store.session_bytes(ctx) <= THREE_RESULTS


def test_session_count_limit_drops_oldest() -> None:
    store, ctx = ResultStore(max_session_results=4), context()
    handles = [store.save(ctx, whole(i)) for i in range(6)]
    assert [refusal(store, ctx, h) for h in handles[:2]] == [HANDLE_EXPIRED, HANDLE_EXPIRED]
    assert [returns_part(store, ctx, h, i) for i, h in enumerate(handles) if i >= 2] == [True] * 4
    assert store.session_results(ctx) == 4


def test_dropping_a_result_drops_the_handles_of_all_its_parts() -> None:
    store, ctx = ResultStore(max_session_results=1), context()
    first = store.save(ctx, whole(1))
    second = store.issue_part(ctx, first, 2)
    assert second is not None
    assert isinstance(store.lookup(ctx, second), PartFound)
    later = store.save(ctx, whole(2))
    assert [refusal(store, ctx, first), refusal(store, ctx, second)] == [HANDLE_EXPIRED, HANDLE_EXPIRED]
    assert returns_part(store, ctx, later, 2)


def test_each_part_has_its_own_handle_and_number() -> None:
    store, ctx = ResultStore(), context()
    first = store.save(ctx, whole(5))
    third = store.issue_part(ctx, first, 3)
    assert third is not None
    found = store.lookup(ctx, third)
    assert isinstance(found, PartFound)
    assert (found.part, found.whole) == (3, whole(5))
    assert store.lookup(ctx, first) == PartFound(whole=whole(5), part=1)


def test_result_over_limit_not_saved() -> None:
    store, ctx = ResultStore(), context()
    kept = store.save(ctx, whole(1))
    huge = store.save(ctx, whole(2, STORE_RESULT_MAX_BYTES + 1))
    found = store.lookup(ctx, huge)
    assert isinstance(found, HandleRefused)
    assert found.code == HANDLE_NOT_SAVED
    assert "command line prints the result whole" in found.reason
    assert store.session_bytes(ctx) < 2_000 + MARKER_BYTES
    assert store.session_results(ctx) == 2
    assert returns_part(store, ctx, kept, 1)
    assert store.issue_part(ctx, huge, 2) is None


def test_result_at_the_limit_is_saved() -> None:
    probe = whole(3)
    size = len(probe.model_dump_json(exclude_none=True))
    store, ctx = ResultStore(max_result_bytes=size), context()
    assert returns_part(store, ctx, store.save(ctx, probe), 3)
    over = ResultStore(max_result_bytes=size - 1)
    assert refusal(over, ctx, over.save(ctx, probe)) == HANDLE_NOT_SAVED


def test_result_over_the_session_limit_not_saved() -> None:
    """A result under the one-result limit that no session could hold is not saved either."""
    store, ctx = ResultStore(max_session_bytes=500), context()
    assert refusal(store, ctx, store.save(ctx, whole(1))) == HANDLE_NOT_SAVED


def test_not_saved_markers_bounded() -> None:
    store, ctx = ResultStore(max_result_bytes=100), context()
    handles = [store.save(ctx, whole(i)) for i in range(300)]
    assert store.session_results(ctx) == 256
    assert store.session_bytes(ctx) == 256 * MARKER_BYTES
    assert store.session_bytes(ctx) <= STORE_SESSION_MAX_BYTES
    assert [refusal(store, ctx, h) for h in handles[:44]] == [HANDLE_EXPIRED] * 44
    assert [refusal(store, ctx, h) for h in handles[44:]] == [HANDLE_NOT_SAVED] * 256


def test_markers_count_toward_the_byte_limit_at_their_fixed_size() -> None:
    store, ctx = ResultStore(max_result_bytes=100, max_session_bytes=MARKER_BYTES * 3), context()
    handles = [store.save(ctx, whole(i)) for i in range(5)]
    assert store.session_bytes(ctx) == MARKER_BYTES * 3
    assert [refusal(store, ctx, h) for h in handles] == [HANDLE_EXPIRED] * 2 + [HANDLE_NOT_SAVED] * 3


def test_markers_and_results_are_dropped_oldest_first_together() -> None:
    store, ctx = ResultStore(max_session_results=2, max_result_bytes=2_000), context()
    marker = store.save(ctx, whole(1, 5_000))
    saved = store.save(ctx, whole(2))
    assert refusal(store, ctx, marker) == HANDLE_NOT_SAVED
    newest = store.save(ctx, whole(3))
    assert refusal(store, ctx, marker) == HANDLE_EXPIRED
    assert returns_part(store, ctx, saved, 2)
    assert returns_part(store, ctx, newest, 3)


def test_failed_save_leaves_nothing() -> None:
    calls: list[int] = []

    def breaks_on_second(envelope: Envelope) -> bytes:
        calls.append(1)
        if len(calls) == 2:
            raise OSError("disk full")
        return envelope.model_dump_json(exclude_none=True).encode()

    store, ctx = ResultStore(serialise=breaks_on_second, max_session_results=2), context()
    kept = store.save(ctx, whole(1))
    failed = store.save(ctx, whole(2))
    assert refusal(store, ctx, failed) == HANDLE_NOT_SAVED
    assert store.session_results(ctx) == 2
    assert store.session_bytes(ctx) < 1_500 + MARKER_BYTES
    assert returns_part(store, ctx, kept, 1)
    assert store.issue_part(ctx, failed, 2) is None


def test_failed_save_costs_no_saved_result_while_there_is_room() -> None:
    def breaks(envelope: Envelope) -> bytes:
        raise MemoryError

    store, ctx = ResultStore(serialise=breaks), context()
    handle = store.save(ctx, whole(1))
    assert refusal(store, ctx, handle) == HANDLE_NOT_SAVED
    assert store.session_bytes(ctx) == MARKER_BYTES


def test_lookup_bound_to_project_and_session() -> None:
    store, ctx = ResultStore(), context()
    handle = store.save(ctx, whole(1))
    assert returns_part(store, ctx, handle, 1)
    assert refusal(store, context(project="/p/two"), handle) == HANDLE_UNKNOWN
    assert refusal(store, context(session="s2"), handle) == HANDLE_EXPIRED
    assert store.issue_part(context(project="/p/two"), handle, 2) is None
    assert store.issue_part(context(session="s2"), handle, 2) is None
    assert returns_part(store, ctx, handle, 1)


def test_dropped_handle_of_another_project_is_unknown() -> None:
    store, ctx = ResultStore(max_session_results=1), context()
    old = store.save(ctx, whole(1))
    store.save(ctx, whole(2))
    assert refusal(store, ctx, old) == HANDLE_EXPIRED
    assert refusal(store, context(project="/p/two"), old) == HANDLE_UNKNOWN
    assert refusal(store, context(session="s2"), old) == HANDLE_EXPIRED


def test_limits_are_per_session() -> None:
    store = ResultStore(max_session_results=1)
    one, two = context(session="s1"), context(session="s2")
    first, second = store.save(one, whole(1)), store.save(two, whole(2))
    assert returns_part(store, one, first, 1)
    assert returns_part(store, two, second, 2)


def test_unknown_handle_is_refused() -> None:
    assert refusal(ResultStore(), context(), "0" * 32) == HANDLE_UNKNOWN


def test_handles_opaque() -> None:
    store, ctx = ResultStore(), context(project="/p/secret-project", session="session-token")
    first = store.save(ctx, whole(1))
    parts = [store.issue_part(ctx, first, n) for n in range(2, 12)]
    handles = [first, *[p for p in parts if p is not None]]
    assert len(handles) == 11
    assert len(set(handles)) == 11
    for handle in handles:
        assert len(handle) == 32
        assert handle == handle.lower()
        assert set(handle) <= set("0123456789abcdef")
        assert "secret" not in handle
    assert len({h[:4] for h in handles}) > 1
    assert len({h[-4:] for h in handles}) > 1


def test_dropped_handles_remembered_are_bounded() -> None:
    store, ctx = ResultStore(max_session_results=1, max_result_bytes=10), context()
    handles = [store.save(ctx, whole(i)) for i in range(DROPPED_HANDLES_MAX + 3)]
    assert refusal(store, ctx, handles[0]) == HANDLE_UNKNOWN
    assert refusal(store, ctx, handles[1]) == HANDLE_UNKNOWN
    assert refusal(store, ctx, handles[2]) == HANDLE_EXPIRED
    assert refusal(store, ctx, handles[-1]) == HANDLE_NOT_SAVED


def test_memory_stays_within_session_limit_plus_one_result() -> None:
    """A run of 300 results of about 100 KB against a 1 MiB session limit."""
    limit, size = 1_048_576, 100_000
    store, ctx = ResultStore(max_session_bytes=limit), context()
    envelopes = [whole(i, size) for i in range(300)]
    one_result = len(envelopes[0].model_dump_json(exclude_none=True))
    tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        for envelope in envelopes:
            store.save(ctx, envelope)
            assert store.session_bytes(ctx) <= limit
        grown = tracemalloc.get_traced_memory()[0] - before
    finally:
        tracemalloc.stop()
    assert store.session_results(ctx) == 10
    assert grown <= limit + one_result + 200_000
