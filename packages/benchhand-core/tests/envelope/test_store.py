# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The result store's limits, drop-oldest order and whole-or-nothing saves (spec 008, FR-048; research R12;
security review S4; task review T4)."""

from __future__ import annotations

import tracemalloc
from pathlib import Path

import pytest
from benchhand_contracts import Envelope
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.envelope.limits import (
    STORE_RESULT_MAX_BYTES,
    STORE_SESSION_MAX_BYTES,
    STORE_SESSION_MAX_RESULTS,
)
from benchhand_core.envelope.store import (
    MARKER_BYTES,
    Cursor,
    HandleRefused,
    PartFound,
    ResultStore,
    RetrieveHandle,
)
from benchhand_core.middleware.step import CallContext, Surface

# The public finding codes, written out so that a rename shows up here.
HANDLE_EXPIRED = "envelope.handle_expired"
HANDLE_UNKNOWN = "envelope.handle_unknown"
HANDLE_NOT_SAVED = "envelope.handle_not_saved"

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


def test_public_codes_are_literal() -> None:
    from benchhand_core.envelope import store

    assert store.HANDLE_EXPIRED == "envelope.handle_expired"
    assert store.HANDLE_UNKNOWN == "envelope.handle_unknown"
    assert store.HANDLE_NOT_SAVED == "envelope.handle_not_saved"


def test_dropped_handle_history_holds_4096_then_reports_expired() -> None:
    """The history keeps 4,096 handles. Once it has overflowed, a well-formed handle that is unknown in the session
    is a dropped one, so it reports expired (FR-048); another project's handle is still unknown."""
    store, ctx = ResultStore(max_session_results=1, max_result_bytes=10), context()
    handles = [
        store.save(ctx, whole(i)) for i in range(4_096 + 2)
    ]  # 4,097 handles dropped, the first aged out
    assert refusal(store, ctx, handles[0]) == HANDLE_EXPIRED
    assert refusal(store, ctx, handles[1]) == HANDLE_EXPIRED
    assert refusal(store, ctx, handles[-1]) == HANDLE_NOT_SAVED
    assert refusal(store, ctx, "0" * 32) == HANDLE_EXPIRED
    assert refusal(store, ctx, "not-a-handle") == HANDLE_UNKNOWN
    assert refusal(store, context(project="/p/two"), handles[0]) == HANDLE_UNKNOWN
    assert refusal(store, context(project="/p/two"), "0" * 32) == HANDLE_UNKNOWN


def test_history_of_exactly_4096_has_not_overflowed() -> None:
    store, ctx = ResultStore(max_session_results=1, max_result_bytes=10), context()
    handles = [store.save(ctx, whole(i)) for i in range(4_096 + 1)]  # 4,096 handles dropped, all remembered
    assert refusal(store, ctx, handles[0]) == HANDLE_EXPIRED
    assert refusal(store, ctx, "0" * 32) == HANDLE_UNKNOWN


def test_same_part_has_the_same_handle() -> None:
    store, ctx = ResultStore(), context()
    first = store.save(ctx, whole(1))
    third = store.issue_part(ctx, first, 3)
    assert third is not None
    assert store.issue_part(ctx, first, 3) == third
    assert store.issue_part(ctx, third, 3) == third
    assert store.issue_part(ctx, first, 1) == first


def test_repeated_issuance_keeps_the_handle_count_constant() -> None:
    store, ctx = ResultStore(), context()
    first = store.save(ctx, whole(1))
    for part in (2, 3, 4):
        store.issue_part(ctx, first, part)
    live = store.session_handles(ctx)
    assert live == 4
    for _ in range(500):
        for part in (1, 2, 3, 4):
            assert store.issue_part(ctx, first, part) is not None
    assert store.session_handles(ctx) == live


def test_distinct_parts_per_result_are_bounded() -> None:
    store, ctx = ResultStore(), context()
    first = store.save(ctx, whole(1))
    issued = [store.issue_part(ctx, first, part) for part in range(2, 1_000)]
    assert store.session_handles(ctx) == 256
    assert issued[:255] == [h for h in issued[:255] if h is not None]
    assert set(issued[255:]) == {None}
    assert store.issue_part(ctx, first, 0) is None
    assert store.issue_part(ctx, first, -1) is None


def test_dropped_result_frees_its_handles() -> None:
    store, ctx = ResultStore(max_session_results=1), context()
    first = store.save(ctx, whole(1))
    for part in range(2, 10):
        store.issue_part(ctx, first, part)
    store.save(ctx, whole(2))
    assert store.session_handles(ctx) == 1


def test_budget_is_per_session_across_projects() -> None:
    store = ResultStore(max_session_results=2)
    one, two = context(project="/p/one"), context(project="/p/two")
    first = store.save(one, whole(1))
    store.save(two, whole(2))
    store.save(two, whole(3))
    assert store.session_results(one) == 2
    assert refusal(store, one, first) == HANDLE_EXPIRED
    assert store.session_bytes(one) == store.session_bytes(two)


def test_entries_keep_their_project_inside_a_shared_session() -> None:
    store = ResultStore()
    one, two = context(project="/p/one"), context(project="/p/two")
    first, second = store.save(one, whole(1)), store.save(two, whole(2))
    assert refusal(store, two, first) == HANDLE_UNKNOWN
    assert refusal(store, one, second) == HANDLE_UNKNOWN
    assert store.issue_part(two, first, 2) is None
    assert returns_part(store, one, first, 1)
    assert returns_part(store, two, second, 2)


def test_usage_queries_create_no_session() -> None:
    store = ResultStore()
    ghost = context(session="never-saved")
    assert store.session_bytes(ghost) == 0
    assert store.session_results(ghost) == 0
    assert store.session_handles(ghost) == 0
    assert store.lookup(ghost, "0" * 32) == HandleRefused(
        code=HANDLE_UNKNOWN, reason="The handle names no saved result."
    )
    assert store.issue_part(ghost, RetrieveHandle("0" * 32), 2) is None
    assert store.open_sessions() == 0
    store.save(context(), whole(1))
    assert store.open_sessions() == 1


def test_marker_count_is_capped_at_256_whatever_the_result_limit() -> None:
    store, ctx = ResultStore(max_result_bytes=100, max_session_results=4_096), context()
    handles = [store.save(ctx, whole(i)) for i in range(300)]
    assert store.session_results(ctx) == 256
    assert [refusal(store, ctx, h) for h in handles[:44]] == [HANDLE_EXPIRED] * 44
    assert [refusal(store, ctx, h) for h in handles[44:]] == [HANDLE_NOT_SAVED] * 256


def test_marker_cap_leaves_saved_results_alone() -> None:
    store, ctx = ResultStore(max_result_bytes=2_000, max_session_results=4_096), context()
    kept = [store.save(ctx, whole(i)) for i in range(3)]
    markers = [store.save(ctx, whole(i, 5_000)) for i in range(300)]
    assert [returns_part(store, ctx, h, i) for i, h in enumerate(kept)] == [True] * 3
    assert store.session_results(ctx) == 3 + 256
    assert refusal(store, ctx, markers[0]) == HANDLE_EXPIRED
    assert refusal(store, ctx, markers[-1]) == HANDLE_NOT_SAVED


def test_session_budget_below_one_marker_is_refused() -> None:
    with pytest.raises(ValueError, match="marker"):
        ResultStore(max_session_bytes=MARKER_BYTES - 1)
    assert MARKER_BYTES == 256
    ResultStore(max_session_bytes=MARKER_BYTES)


def test_marker_that_cannot_fit_reports_expired() -> None:
    store, ctx = ResultStore(max_session_results=0), context()
    saved, marker = store.save(ctx, whole(1)), store.save(ctx, whole(2, STORE_RESULT_MAX_BYTES + 1))
    assert store.session_results(ctx) == 0
    assert store.session_bytes(ctx) == 0
    assert [refusal(store, ctx, saved), refusal(store, ctx, marker)] == [HANDLE_EXPIRED] * 2
    assert store.issue_part(ctx, saved, 2) is None


def test_marker_budget_of_exactly_one_marker() -> None:
    store, ctx = ResultStore(max_session_bytes=MARKER_BYTES), context()
    first = store.save(ctx, whole(1))
    second = store.save(ctx, whole(2))
    assert [refusal(store, ctx, first), refusal(store, ctx, second)] == [HANDLE_EXPIRED, HANDLE_NOT_SAVED]
    assert store.session_bytes(ctx) == MARKER_BYTES


def test_memory_stays_within_session_limit_plus_one_result() -> None:
    """A run of 300 results of about 100 KB against a 1 MiB session limit, with part handles issued again and
    again. The retained memory stays under the session limit; the peak adds at most one result in flight."""
    limit, size = 1_048_576, 100_000
    store, ctx = ResultStore(max_session_bytes=limit), context()
    envelopes = [whole(i, size) for i in range(300)]
    one_result = len(envelopes[0].model_dump_json(exclude_none=True))
    ResultStore().save(ctx, envelopes[0])  # warm the serialiser's caches before measuring
    tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        tracemalloc.reset_peak()
        for envelope in envelopes:
            handle = store.save(ctx, envelope)
            for _ in range(20):
                for part in (2, 3, 4):
                    store.issue_part(ctx, handle, part)
            assert store.session_bytes(ctx) <= limit
        now, high = tracemalloc.get_traced_memory()
        retained, peak = now - before, high - before
    finally:
        tracemalloc.stop()
    assert store.session_results(ctx) == 10
    assert store.session_handles(ctx) == 40
    assert retained <= limit + 300_000  # the session limit, and the bookkeeping of about 300 handles
    assert peak - retained <= one_result + 20_000  # the one result in flight, and no second copy of it


def test_a_part_at_another_cursor_has_its_own_handle() -> None:
    store, ctx = ResultStore(), context()
    first = store.save(ctx, whole(1))
    near, far = Cursor(position=3), Cursor(position=9)

    third = store.issue_part(ctx, first, 3, near)

    assert third is not None
    assert store.issue_part(ctx, first, 3, near) == third
    other = store.issue_part(ctx, first, 3, far)
    assert other not in {None, third}
    found = store.lookup(ctx, str(other))
    assert isinstance(found, PartFound)
    assert found.cursor == far


def test_ending_a_session_expires_its_handles() -> None:
    store, ctx = ResultStore(), context()
    handle = store.save(ctx, whole(1))
    part = store.issue_part(ctx, handle, 2)
    other = store.save(context(session="s2"), whole(2))

    store.end_session("s1")
    store.end_session("never-opened")

    assert refusal(store, ctx, handle) == HANDLE_EXPIRED
    assert refusal(store, ctx, str(part)) == HANDLE_EXPIRED
    assert refusal(store, context(project="/p/two"), handle) == HANDLE_UNKNOWN
    assert store.session_bytes(ctx) == 0
    assert returns_part(store, context(session="s2"), other, 2)


def test_a_live_foreign_handle_reads_as_an_absent_one_once_history_overflowed() -> None:
    store = ResultStore(max_session_results=1, max_result_bytes=10)
    two = context(project="/p/two")
    for i in range(4_096 + 2):
        store.save(two, whole(i))
    live = store.save(context(), whole(0))  # project one's, live in the same session

    assert refusal(store, two, live) == refusal(store, two, "0" * 32) == HANDLE_EXPIRED


# --- replace_whole: what outbound validation withheld leaves the saved result under the same handles -------------


def _replaced(store: ResultStore, ctx: CallContext, handle: str, index: int) -> None:
    store.replace_whole(ctx, RetrieveHandle(handle), whole(index, 10))


def test_a_replaced_whole_is_returned_under_the_same_handles_and_the_session_counts_its_size() -> None:
    store, ctx = ResultStore(), context()
    first = store.save(ctx, whole(1))
    second = store.issue_part(ctx, first, 2)
    assert second is not None
    other = store.save(ctx, whole(2))
    before = store.session_bytes(ctx)

    _replaced(store, ctx, first, 3)

    assert returns_part(store, ctx, first, 1) is False
    found = store.lookup(ctx, second)
    assert isinstance(found, PartFound) and (found.whole, found.part) == (whole(3, 10), 2)
    kept = store.lookup(ctx, first)
    assert isinstance(kept, PartFound) and kept.whole == whole(3, 10)
    assert returns_part(store, ctx, other, 2)
    small = len(whole(3, 10).model_dump_json(by_alias=True, exclude_unset=True))
    assert (
        store.session_bytes(ctx)
        == before - len(whole(1).model_dump_json(by_alias=True, exclude_unset=True)) + small
    )
    assert store.session_results(ctx) == 2


def test_a_replacement_the_store_can_t_keep_leaves_a_marker_so_its_handles_are_refused_as_not_saved() -> None:
    def refuses_the_small_one(envelope: Envelope) -> bytes:
        if envelope == whole(3, 10):
            raise OSError("the disk is full")
        return envelope.model_dump_json(by_alias=True, exclude_unset=True).encode()

    store, ctx = ResultStore(serialise=refuses_the_small_one), context()
    first = store.save(ctx, whole(1))
    second = store.issue_part(ctx, first, 2)
    assert second is not None

    _replaced(store, ctx, first, 3)

    assert (refusal(store, ctx, first), refusal(store, ctx, second)) == (HANDLE_NOT_SAVED, HANDLE_NOT_SAVED)
    assert store.session_bytes(ctx) == MARKER_BYTES
    assert store.session_results(ctx) == 1


def test_a_replacement_over_the_one_result_limit_leaves_a_marker() -> None:
    store, ctx = ResultStore(max_result_bytes=3_000), context()
    first = store.save(ctx, whole(1, 100))

    store.replace_whole(ctx, RetrieveHandle(first), whole(3, 5_000))

    assert refusal(store, ctx, first) == HANDLE_NOT_SAVED
    assert store.session_bytes(ctx) == MARKER_BYTES


@pytest.mark.parametrize("owner", ["another-project", "another-session"])
def test_a_result_the_call_doesn_t_own_is_left_as_it_is(owner: str) -> None:
    store, mine = ResultStore(), context()
    theirs = context(project="/p/two") if owner == "another-project" else context(session="s2")
    handle = store.save(mine, whole(1))
    before = store.session_bytes(mine)

    _replaced(store, theirs, handle, 3)

    assert returns_part(store, mine, handle, 1)
    assert store.session_bytes(mine) == before


def test_a_handle_of_no_saved_result_is_left_alone_and_makes_no_session() -> None:
    store, ctx = ResultStore(), context()

    _replaced(store, ctx, "0" * 32, 3)

    assert (store.open_sessions(), store.session_bytes(ctx)) == (0, 0)


def test_a_marker_is_not_replaced_by_a_whole() -> None:
    def refuses(envelope: Envelope) -> bytes:
        raise OSError("the disk is full")

    store, ctx = ResultStore(serialise=refuses), context()
    handle = store.save(ctx, whole(1))

    _replaced(store, ctx, handle, 3)

    assert refusal(store, ctx, handle) == HANDLE_NOT_SAVED
    assert store.session_bytes(ctx) == MARKER_BYTES
