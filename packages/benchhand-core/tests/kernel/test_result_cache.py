# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The result cache's store, lookup, conflict marking and eviction (result cache design §2 to §5; slice 3, beads
bhn-amdbz and bhn-8aikd).

Entries are stored and read in a real repository's common dir, ``<C>/result-cache/<kind>/<key>/``, from kernel
replies and solver reports shaped as the contracts' own examples. Only a passing result is stored, a key change or a
changed scene is a miss, and a damaged entry is a miss with ``cache.entry_damaged``, never credit. A kill stops a
forked store with ``SIGKILL`` at a named pause point."""

from __future__ import annotations

import copy
import errno
import hashlib
import json
import os
import signal
from collections.abc import Callable, Sequence
from importlib import resources
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.process.check_result_schema import CheckResultReusedFrom
from benchhand_contracts.models.provider.protocol_schema import KernelJointSweepOutput
from benchhand_contracts.models.solver.analysis_schema import AnalysisReport
from benchhand_contracts.models.store.result_key_schema import (
    FeaCaseKeyDocument,
    PairKeyDocument,
    ResultKeyOccurrence,
    SweepSideKeyDocument,
)
from benchhand_core.kernel import cache_folder, result_cache
from benchhand_core.kernel.result_cache import (
    ENTRY_DAMAGED,
    Evicted,
    Eviction,
    Hit,
    Miss,
    ResultCache,
    evict,
    evict_held,
    lookup_fea,
    lookup_pair,
    lookup_sweep,
    result_key,
    store_fea_case,
    store_pairs,
    store_sweep_sides,
)
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.gc import Collected, collect
from benchhand_core.project.pause import PAUSE_AT, PAUSE_DIR, signal_file
from benchhand_core.project.store import Store, find_store
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.providers.diagnostics import PROVIDER_TIMEOUT, provider_failure
from metrics_support import collected, drained, reader
from pause_support import wait_until_ready

from kernel.field_image_support import caption, field_png

ENTRY = "https://benchhand.dev/contracts/store/result-cache-entry.schema.json"
PROJECT_ID = "01JH0000000000000000000000"
PRODUCED = CheckResultReusedFrom.model_validate(
    {
        "version": "0.9.1",
        "version_commit": "3f2a9c1d8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a39",
        "job": "01JH0000000000000000000001",
    }
)
PNG = field_png(caption(2, converged=True))
"""A whole picture, as a renderer hands it over and :func:`~benchhand_core.kernel.field_image.read_png` reads it."""
CUT_PNG = PNG[: len(PNG) // 2]
"""A render cut short: the signature and the start of the file, no image data or end."""


def _examples() -> dict[str, dict[str, Any]]:
    """The contract's valid example entry of each kind, the source of every key document and payload here."""
    path = resources.files("benchhand_contracts") / "examples" / "store" / "result-cache-entry.examples.json"
    cases = json.loads(path.read_text(encoding="utf-8"))["cases"]
    (case,) = [each for each in cases if each["schema_id"] == ENTRY]
    return {each["kind"]: each for each in case["valid"]}


EXAMPLES = _examples()


def _sweep_document(**changes: Any) -> SweepSideKeyDocument:
    return SweepSideKeyDocument.model_validate({**EXAMPLES["sweep"]["key_document"], **changes})


def _pair_document(**changes: Any) -> PairKeyDocument:
    return PairKeyDocument.model_validate({**EXAMPLES["pair"]["key_document"], **changes})


def _fea_document(**changes: Any) -> FeaCaseKeyDocument:
    return FeaCaseKeyDocument.model_validate({**EXAMPLES["fea"]["key_document"], **changes})


def _subject(**changes: Any) -> dict[str, Any]:
    return {**copy.deepcopy(EXAMPLES["sweep"]["payload"]["subject"]), **changes}


def _row(**changes: Any) -> dict[str, Any]:
    return {**copy.deepcopy(EXAMPLES["pair"]["payload"]["pair"]), **changes}


def _report(**changes: Any) -> AnalysisReport:
    return AnalysisReport.model_validate({**EXAMPLES["fea"]["payload"]["report"], **changes})


def _reply(output: dict[str, Any], coverage: str = "pass") -> HookOutcome:
    return HookOutcome(
        coverage, None if coverage == "pass" else "kernel.timeout: the sweep ran out", {"output": output}
    )


def _sweep_reply(*subjects: dict[str, Any], coverage: str = "pass") -> HookOutcome:
    kernel = EXAMPLES["sweep"]["payload"]["kernel"]
    output = {
        "operation": "joint_sweep",
        "kernel": kernel,
        "values": {"subjects": list(subjects or [_subject()])},
    }
    return _reply(output, coverage)


def _pair_reply(*rows: dict[str, Any], coverage: str = "pass") -> HookOutcome:
    kernel = EXAMPLES["pair"]["payload"]["kernel"]
    return _reply(
        {"operation": "interference", "kernel": kernel, "values": {"pairs": list(rows or [_row()])}}, coverage
    )


def _sides(document: SweepSideKeyDocument | None = None) -> dict[tuple[str, str], SweepSideKeyDocument]:
    found = document or _sweep_document()
    return {(found.joint.joint, found.side.value): found}


def _pairs(document: PairKeyDocument | None = None) -> dict[tuple[str, str], PairKeyDocument]:
    found = document or _pair_document()
    return {(found.a.occurrence, found.b.occurrence): found}


def _near(
    document: SweepSideKeyDocument | None = None,
) -> Callable[[Sequence[Any]], list[ResultKeyOccurrence]]:
    """A scene whose static occurrences meeting any envelope are exactly ``document``'s near."""
    near = list((document or _sweep_document()).near)
    return lambda _envelope: near


def _placed(occurrence: dict[str, Any], z: float) -> dict[str, Any]:
    placement = list(occurrence["placement"])
    placement[11] = z
    return {**occurrence, "placement": placement}


@pytest.fixture
def store(tmp_path: Path) -> Store:
    pygit2.init_repository(str(tmp_path / "repo"))
    found = find_store(tmp_path / "repo")
    assert isinstance(found, Store)
    return found


@pytest.fixture
def cache(store: Store) -> ResultCache:
    return ResultCache.of(store, PROJECT_ID)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each store's ``produced.at`` one second after the last, so eviction's order is the order of the stores."""
    ticks = iter(range(1, 10_000))
    monkeypatch.setattr(result_cache, "_now", lambda: _at(next(ticks)))


def _at(second: int) -> str:
    return f"2027-01-02T10:{second // 60:02d}:{second % 60:02d}.000Z"


def _rewritten(folder: Path, change: Callable[[dict[str, Any]], object]) -> None:
    """Change an entry's ``entry.json`` and record its payload's sha256 again, so only what ``change`` did differs."""
    entry = json.loads((folder / "entry.json").read_bytes())
    change(entry)
    entry["payload_sha256"] = result_cache._payload_sha256(entry["payload"])
    (folder / "entry.json").write_text(json.dumps(entry))


def _entries(cache: ResultCache, kind: str) -> list[str]:
    folder = cache.folder / kind
    return sorted(os.listdir(folder)) if folder.exists() else []


# sweep sides


def test_a_stored_sweep_side_is_reused_only_while_the_scene_puts_the_same_occurrences_near(
    cache: ResultCache,
) -> None:
    (stored,) = store_sweep_sides(cache, _sweep_reply(), _sides(), PRODUCED)

    assert stored.outcome == "stored"
    assert stored.key == result_key(_sweep_document())
    entry = json.loads((cache.folder / "sweep" / stored.key / "entry.json").read_bytes())
    assert violations(ENTRY, entry) == []
    assert cache.folder == cache.common_dir / "benchhand" / PROJECT_ID / "result-cache"
    found = lookup_sweep(cache, _sweep_document(), _near())
    assert isinstance(found, Hit)
    assert found.payload.model_dump(mode="json", exclude_none=True)["subject"] == _subject()
    assert found.entry.produced.job == PRODUCED.job

    fixed = _sweep_document().near[0].model_dump(mode="json", by_alias=True)
    taller = ResultKeyOccurrence.model_validate({**fixed, "step_sha256": "0" * 64})
    shelf = ResultKeyOccurrence.model_validate({**fixed, "occurrence": "shelf"})
    assert lookup_sweep(cache, _sweep_document(), lambda _: [taller]) == Miss()  # a near part changed
    assert (
        lookup_sweep(cache, _sweep_document(), lambda _: [*_sweep_document().near, shelf]) == Miss()
    )  # moved in
    assert lookup_sweep(cache, _sweep_document(), lambda _: []) == Miss()  # the near part moved away
    assert lookup_sweep(cache, _sweep_document(), lambda _: None) == Miss()  # an occurrence with no bounds


def test_the_name_of_a_sweep_side_leaves_near_out_and_a_lookup_never_reads_the_callers_near(
    cache: ResultCache,
) -> None:
    store_sweep_sides(cache, _sweep_reply(), _sides(), PRODUCED)

    asked = _sweep_document(near=[])

    assert result_key(asked) == result_key(_sweep_document())
    assert isinstance(lookup_sweep(cache, asked, _near()), Hit)


def test_a_stored_near_that_was_changed_is_damaged_though_the_scene_gives_the_new_one(
    cache: ResultCache,
) -> None:
    (stored,) = store_sweep_sides(cache, _sweep_reply(), _sides(), PRODUCED)
    moved = _placed(EXAMPLES["sweep"]["key_document"]["near"][0], -1.0)
    _rewritten(cache.folder / "sweep" / stored.key, lambda e: e["key_document"].update(near=[moved]))

    found = lookup_sweep(cache, _sweep_document(), lambda _: [ResultKeyOccurrence.model_validate(moved)])

    assert isinstance(found, Miss)
    assert found.finding is not None
    assert found.finding.code == ENTRY_DAMAGED


def test_a_near_is_compared_typed_so_a_negative_zero_in_a_placement_misses(cache: ResultCache) -> None:
    store_sweep_sides(cache, _sweep_reply(), _sides(), PRODUCED)
    fixed = _sweep_document().near[0].model_dump(mode="python", by_alias=True)
    placement = fixed["placement"]
    assert placement[1] == 0.0
    signed = ResultKeyOccurrence.model_validate({**fixed, "placement": [placement[0], -0.0, *placement[2:]]})

    assert isinstance(lookup_sweep(cache, _sweep_document(), _near()), Hit)
    assert lookup_sweep(cache, _sweep_document(), lambda _: [signed]) == Miss()


def test_a_near_that_names_an_occurrence_twice_is_never_stored_or_reused(cache: ResultCache) -> None:
    (fixed,) = _sweep_document().near
    twice = _sweep_document(near=[fixed.model_dump(mode="json", by_alias=True)] * 2)

    (stored,) = store_sweep_sides(cache, _sweep_reply(), _sides(twice), PRODUCED)

    assert stored.outcome == "refused"
    assert _entries(cache, "sweep") == []
    store_sweep_sides(cache, _sweep_reply(), _sides(), PRODUCED)
    assert lookup_sweep(cache, _sweep_document(), lambda _: [fixed, fixed]) == Miss()


def test_a_reply_for_one_side_is_never_stored_under_the_other_sides_key(cache: ResultCache) -> None:
    high = _sweep_document(side="high")

    (stored,) = store_sweep_sides(cache, _sweep_reply(), {("j-001", "low"): high}, PRODUCED)

    assert stored.outcome == "refused"
    assert _entries(cache, "sweep") == []
    assert lookup_sweep(cache, high, _near(high)) == Miss()


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(
            lambda d: {"parent_frame": [*d["parent_frame"][:11], 5.0, *d["parent_frame"][12:]]}, id="parent"
        ),
        pytest.param(lambda d: {"fit_ends": [_placed(d["near"][0], -3.0)]}, id="fit-end"),
        pytest.param(lambda d: {"moving": [{**d["moving"][0], "step_sha256": "1" * 64}]}, id="moving-step"),
        pytest.param(lambda d: {"joint": {**d["joint"], "range": [-45.0, 120.0]}}, id="range"),
        pytest.param(lambda d: {"topology": "2" * 64}, id="topology"),
        pytest.param(lambda d: {"provider": {**d["provider"], "launch": "3" * 64}}, id="launch"),
        pytest.param(lambda d: {"benchhand_version": "0.10.1"}, id="version"),
    ],
)
def test_a_sweep_side_whose_key_changed_misses(
    cache: ResultCache, change: Callable[[dict[str, Any]], dict]
) -> None:
    store_sweep_sides(cache, _sweep_reply(), _sides(), PRODUCED)
    changed = _sweep_document(**change(EXAMPLES["sweep"]["key_document"]))

    assert result_key(changed) != result_key(_sweep_document())
    assert lookup_sweep(cache, changed, _near()) == Miss()


@pytest.mark.parametrize(
    "subject",
    [
        pytest.param(
            _subject(
                status="unknown",
                reason="sweep.clearance_unbounded",
                measured=None,
                unbounded=[{"a": "moving", "b": "fixed", "from": 0.0, "to": 1.0}],
            ),
            id="unknown",
        ),
        pytest.param(_subject(moving=["moving", "fixed"]), id="moving-not-the-keys"),
        pytest.param(_subject(engaged=["shelf"]), id="engaged-outside-near"),
        pytest.param({k: v for k, v in _subject().items() if k != "envelope"}, id="no-envelope"),
    ],
)
def test_a_sweep_side_that_fails_its_store_guard_stores_nothing(
    cache: ResultCache, subject: dict[str, Any]
) -> None:
    subject = {k: v for k, v in subject.items() if v is not None}
    reply = _sweep_reply(subject)
    assert reply.result is not None
    KernelJointSweepOutput.model_validate_json(
        json.dumps(reply.result["output"]), strict=True
    )  # the guard refuses it

    assert all(each.outcome == "refused" for each in store_sweep_sides(cache, reply, _sides(), PRODUCED))
    assert _entries(cache, "sweep") == []


@pytest.mark.parametrize("coverage", ["unknown", "fail"])
def test_bhn_8aikd_a_reply_whose_coverage_isnt_pass_publishes_nothing_though_its_rows_are_valid(
    cache: ResultCache, coverage: str
) -> None:
    assert store_sweep_sides(cache, _sweep_reply(coverage=coverage), _sides(), PRODUCED) == ()
    assert store_pairs(cache, _pair_reply(coverage=coverage), _pairs(), PRODUCED) == ()

    assert not cache.folder.exists()
    assert (
        store_sweep_sides(cache, _sweep_reply(), _sides(), PRODUCED)[0].outcome == "stored"
    )  # the same row, passing


def test_bhn_8aikd_a_failed_call_or_a_reply_outside_its_contract_publishes_nothing(
    cache: ResultCache,
) -> None:
    output = _sweep_reply().result
    assert output is not None
    failure = provider_failure(PROVIDER_TIMEOUT, "the call passed its deadline")
    failed = HookOutcome("pass", None, output, failure=failure)
    broken = _sweep_reply(_subject(samples=0))

    assert store_sweep_sides(cache, failed, _sides(), PRODUCED) == ()
    assert store_sweep_sides(cache, broken, _sides(), PRODUCED) == ()
    assert not cache.folder.exists()


def test_a_second_store_with_another_near_replaces_the_entry(cache: ResultCache) -> None:
    store_sweep_sides(cache, _sweep_reply(), _sides(), PRODUCED)
    moved = _sweep_document(near=[_placed(EXAMPLES["sweep"]["key_document"]["near"][0], -1.0)])

    (stored,) = store_sweep_sides(cache, _sweep_reply(), _sides(moved), PRODUCED)

    assert stored.outcome == "replaced"
    assert lookup_sweep(cache, _sweep_document(), _near()) == Miss()
    assert isinstance(lookup_sweep(cache, moved, _near(moved)), Hit)


# interference pairs


def test_a_stored_pair_is_found_by_its_sorted_occurrences_and_misses_once_either_moves(
    cache: ResultCache,
) -> None:
    row = _row(a="shelf", b="arm-upper")  # the kernel may name them in either order
    reader()
    drained()

    (stored,) = store_pairs(cache, _pair_reply(row), _pairs(), PRODUCED)
    found = lookup_pair(cache, _pair_document())

    assert stored.outcome == "stored"
    assert isinstance(found, Hit)
    assert found.payload.model_dump(mode="json", exclude_none=True)["pair"] == row
    moved = _pair_document(b=_placed(EXAMPLES["pair"]["key_document"]["b"], -21.0))
    assert lookup_pair(cache, moved) == Miss()
    # Each lookup is counted once, by its kind (ADR-0035).
    assert sorted((point.metric, point.attributes, point.amount) for point in collected()) == [
        ("benchhand.cache.hits", {"kind": "pair"}, 1),
        ("benchhand.cache.misses", {"kind": "pair"}, 1),
    ]


def test_a_pair_the_caller_didnt_key_is_never_stored(cache: ResultCache) -> None:
    assert store_pairs(cache, _pair_reply(_row(b="lamp-head")), _pairs(), PRODUCED) == ()
    assert _entries(cache, "pair") == []


def test_a_stored_pair_whose_row_names_another_pair_is_damaged(cache: ResultCache) -> None:
    (stored,) = store_pairs(cache, _pair_reply(), _pairs(), PRODUCED)
    _rewritten(cache.folder / "pair" / stored.key, lambda e: e["payload"]["pair"].update(b="lamp-head"))

    found = lookup_pair(cache, _pair_document())

    assert isinstance(found, Miss)
    assert found.finding is not None
    assert found.finding.code == ENTRY_DAMAGED


def test_a_second_store_of_a_pair_with_another_row_marks_it_not_reusable_and_an_equal_one_keeps_it(
    cache: ResultCache,
) -> None:
    store_pairs(cache, _pair_reply(), _pairs(), PRODUCED)

    (same,) = store_pairs(cache, _pair_reply(), _pairs(), PRODUCED)
    assert same.outcome == "kept"
    assert isinstance(lookup_pair(cache, _pair_document()), Hit)

    (other,) = store_pairs(cache, _pair_reply(_row(overlap_mm3=0.5)), _pairs(), PRODUCED)
    assert other.outcome == "conflict"
    assert lookup_pair(cache, _pair_document()) == Miss()
    entry = json.loads((cache.folder / "pair" / other.key / "entry.json").read_bytes())
    assert entry["reusable"] is False
    (again,) = store_pairs(cache, _pair_reply(), _pairs(), PRODUCED)
    assert again.outcome == "kept"
    assert lookup_pair(cache, _pair_document()) == Miss()


# load cases


def test_a_converged_case_is_stored_with_its_picture_and_a_hit_gives_its_verified_bytes(
    cache: ResultCache,
) -> None:
    stored = store_fea_case(cache, _fea_document(), _report(), PNG, PRODUCED)
    found = lookup_fea(cache, _fea_document())

    assert stored.outcome == "stored"
    assert sorted(os.listdir(cache.folder / "fea" / stored.key)) == ["entry.json", "image.png"]
    assert isinstance(found, Hit)
    assert found.image == PNG
    assert (
        found.payload.model_dump(mode="json", exclude_none=True)["report"]
        == EXAMPLES["fea"]["payload"]["report"]
    )


@pytest.mark.parametrize(
    ("report", "image", "images"),
    [
        pytest.param({"status": "not_converged"}, PNG, True, id="not-converged"),
        pytest.param({}, None, True, id="picture-asked-none-drawn"),
        pytest.param({}, PNG, False, id="picture-not-asked"),
        pytest.param({}, b"GIF89a", True, id="not-a-png"),
        pytest.param({}, CUT_PNG, True, id="cut-short"),
        pytest.param({"load_case": "root"}, PNG, True, id="another-cases-report"),
    ],
)
def test_a_case_that_isnt_converged_or_whose_picture_doesnt_match_the_key_is_refused(
    cache: ResultCache, report: dict[str, Any], image: bytes | None, images: bool
) -> None:
    stored = store_fea_case(cache, _fea_document(images=images), _report(**report), image, PRODUCED)

    assert stored.outcome == "refused"
    assert not cache.folder.exists()
    assert lookup_fea(cache, _fea_document(images=images)) == Miss()


def test_a_stored_picture_cut_short_is_damaged_though_its_recorded_sha256_matches(cache: ResultCache) -> None:
    key = store_fea_case(cache, _fea_document(), _report(), PNG, PRODUCED).key
    folder = cache.folder / "fea" / key
    (folder / "image.png").write_bytes(CUT_PNG)
    picture = {"path": "image.png", "sha256": hashlib.sha256(CUT_PNG).hexdigest(), "size": len(CUT_PNG)}
    _rewritten(folder, lambda e: e["payload"].update(image=picture))

    found = lookup_fea(cache, _fea_document())

    assert isinstance(found, Miss)
    assert found.finding is not None
    assert found.finding.code == ENTRY_DAMAGED


# damage and containment


@pytest.mark.parametrize(
    "damage",
    [
        pytest.param(lambda folder: (folder / "image.png").write_bytes(PNG + b"!"), id="picture-bytes"),
        pytest.param(
            lambda folder: _rewrite(folder, lambda e: e["payload"]["report"].update(displacement_mm=9.0)),
            id="payload",
        ),
        pytest.param(
            lambda folder: _rewrite(folder, lambda e: e["key_document"].update(pn="BEAM-0002")),
            id="key-document",
        ),
        pytest.param(lambda folder: (folder / "entry.json").write_bytes(b"{" * 10), id="torn"),
        pytest.param(lambda folder: _link_picture(folder), id="linked-picture"),
    ],
)
def test_a_damaged_entry_is_a_miss_with_its_finding_never_credit(
    cache: ResultCache, damage: Callable[[Path], object]
) -> None:
    key = store_fea_case(cache, _fea_document(), _report(), PNG, PRODUCED).key
    damage(cache.folder / "fea" / key)

    found = lookup_fea(cache, _fea_document())

    assert isinstance(found, Miss)
    assert found.finding is not None
    assert found.finding.code == ENTRY_DAMAGED
    assert store_fea_case(cache, _fea_document(), _report(), PNG, PRODUCED).outcome == "replaced"
    assert isinstance(lookup_fea(cache, _fea_document()), Hit)


def _rewrite(folder: Path, change: Callable[[dict[str, Any]], object]) -> None:
    entry = json.loads((folder / "entry.json").read_bytes())
    change(entry)
    (folder / "entry.json").write_text(json.dumps(entry))


def test_an_entry_over_its_kinds_byte_cap_is_damaged(
    cache: ResultCache, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = store_fea_case(cache, _fea_document(), _report(), PNG, PRODUCED).key
    size = (cache.folder / "fea" / key / "entry.json").stat().st_size
    monkeypatch.setattr(result_cache, "ENTRY_CAPS", {**result_cache.ENTRY_CAPS, "fea": size - 1})

    found = lookup_fea(cache, _fea_document())

    assert isinstance(found, Miss)
    assert found.finding is not None
    assert "over" in found.finding.message


def _link_picture(folder: Path) -> None:
    (folder / "elsewhere.png").write_bytes(PNG)
    (folder / "image.png").unlink()
    (folder / "image.png").symlink_to(folder / "elsewhere.png")


def test_a_linked_result_cache_root_is_a_miss_and_a_store_fails_without_touching_its_target(
    cache: ResultCache, tmp_path: Path
) -> None:
    target = tmp_path / "elsewhere"
    target.mkdir()
    cache.folder.parent.mkdir(parents=True)
    cache.folder.symlink_to(target)

    found = lookup_pair(cache, _pair_document())
    (stored,) = store_pairs(cache, _pair_reply(), _pairs(), PRODUCED)

    assert isinstance(found, Miss)
    assert found.finding is not None
    assert found.finding.code == ENTRY_DAMAGED
    assert stored.outcome == "failed"
    assert list(target.iterdir()) == []


# faults


def _killed(tmp_path: Path, point: str, run: Callable[[], object]) -> None:
    """Run ``run`` in a forked child and kill it with ``SIGKILL`` at the pause point ``point``."""
    pauses = tmp_path / f"pauses-{new_ulid()}"
    pauses.mkdir()
    pid = os.fork()
    if pid == 0:  # the child: run, and leave without any of pytest's cleanup
        try:
            os.environ[PAUSE_DIR] = str(pauses)
            os.environ[PAUSE_AT] = point
            run()
        finally:
            os._exit(0)
    ready = signal_file(pauses, point, "ready")
    wait_until_ready(
        ready, lambda: bool(os.waitpid(pid, os.WNOHANG)[0]), lambda: f"the store left before {point}"
    )
    os.kill(pid, signal.SIGKILL)
    os.waitpid(pid, 0)


PAIR = "arm-upper+shelf"


def test_a_store_killed_before_its_rename_leaves_no_entry_and_eviction_sweeps_its_folder(
    cache: ResultCache, tmp_path: Path
) -> None:
    _killed(
        tmp_path,
        f"result-cache.entry_written({PAIR})",
        lambda: store_pairs(cache, _pair_reply(), _pairs(), PRODUCED),
    )
    (left,) = _entries(cache, "pair")
    assert left.startswith(".store-")

    assert lookup_pair(cache, _pair_document()) == Miss()
    key = store_pairs(cache, _pair_reply(), _pairs(), PRODUCED)[0].key
    swept = evict(cache)

    assert (swept.swept, swept.count) == ((f"pair/{left}",), 0)
    assert _entries(cache, "pair") == [key]
    assert isinstance(lookup_pair(cache, _pair_document()), Hit)


def test_a_store_killed_while_it_marks_a_conflict_leaves_a_miss_that_the_next_store_finishes(
    cache: ResultCache, tmp_path: Path
) -> None:
    key = store_pairs(cache, _pair_reply(), _pairs(), PRODUCED)[0].key
    other = _pair_reply(_row(overlap_mm3=0.5))
    _killed(
        tmp_path,
        f"result-cache.conflict_pending({PAIR})",
        lambda: store_pairs(cache, other, _pairs(), PRODUCED),
    )

    assert lookup_pair(cache, _pair_document()) == Miss()
    assert store_pairs(cache, _pair_reply(), _pairs(), PRODUCED)[0].outcome == "kept"
    assert json.loads((cache.folder / "pair" / key / "entry.json").read_bytes())["reusable"] is False
    assert not (cache.folder / "pair" / key / ".conflict.json").exists()
    assert lookup_pair(cache, _pair_document()) == Miss()


def test_an_entry_marked_not_reusable_while_a_lookup_verifies_it_is_a_miss(cache: ResultCache) -> None:
    store_pairs(cache, _pair_reply(), _pairs(), PRODUCED)
    seen: list[str] = []

    def during(point: str) -> None:
        if point == f"result-cache.verifying({PAIR})":
            seen.append(store_pairs(cache, _pair_reply(_row(overlap_mm3=0.5)), _pairs(), PRODUCED)[0].outcome)

    with fault_hook(during):
        found = lookup_pair(cache, _pair_document())

    assert seen == ["conflict"]
    assert found == Miss()


def test_an_entry_evicted_while_a_lookup_reads_it_is_a_miss(cache: ResultCache) -> None:
    key = store_pairs(cache, _pair_reply(), _pairs(), PRODUCED)[0].key
    seen: list[Evicted] = []

    def during(point: str) -> None:
        if point == f"result-cache.rechecking({PAIR})":
            seen.append(evict(cache, keep=0))

    with fault_hook(during):
        found = lookup_pair(cache, _pair_document())

    assert seen == [Evicted((f"pair/{key}",))]
    assert isinstance(
        found, Miss
    )  # its files went while it read them again, so it is damaged or plain, never a hit


def test_a_conflict_on_a_full_disk_still_leaves_a_miss(
    cache: ResultCache, monkeypatch: pytest.MonkeyPatch
) -> None:
    store_pairs(cache, _pair_reply(), _pairs(), PRODUCED)

    def full(*_args: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(cache_folder, "write_new_at", full)  # a synced write fails; a rename or link doesn't
    (other,) = store_pairs(cache, _pair_reply(_row(overlap_mm3=0.5)), _pairs(), PRODUCED)

    assert other.outcome == "failed"
    assert lookup_pair(cache, _pair_document()) == Miss()


def test_a_store_whose_disk_fills_before_its_rename_fails_and_leaves_no_entry(cache: ResultCache) -> None:
    def full(point: str) -> None:
        if point == f"result-cache.entry_written({PAIR})":
            raise OSError(errno.ENOSPC, "No space left on device")

    with fault_hook(full):
        (stored,) = store_pairs(cache, _pair_reply(), _pairs(), PRODUCED)

    assert stored.outcome == "failed"
    assert _entries(cache, "pair") == []


def test_a_store_whose_sync_fails_after_it_placed_its_entry_says_so_and_the_entry_is_a_hit(
    cache: ResultCache,
) -> None:
    def full(point: str) -> None:
        if point == "result-cache.renamed(BEAM-0001/tip)":
            raise OSError(errno.EIO, "Input/output error")

    with fault_hook(full):
        stored = store_fea_case(cache, _fea_document(), _report(), PNG, PRODUCED)

    assert (stored.outcome, stored.durable) == ("stored", False)
    assert isinstance(lookup_fea(cache, _fea_document()), Hit)


# eviction


def _pair_at(cache: ResultCache, z: float, job: str) -> str:
    """Store the example pair with ``shelf`` at height ``z`` by the job ``job``: one more key of one pair."""
    document = _pair_document(b=_placed(EXAMPLES["pair"]["key_document"]["b"], z))
    produced = PRODUCED.model_copy(update={"job": job})
    return store_pairs(cache, _pair_reply(), _pairs(document), produced)[0].key


@pytest.mark.usefixtures("clock")
def test_eviction_keeps_the_five_newest_entries_of_each_pair(cache: ResultCache) -> None:
    keys = [_pair_at(cache, -float(n), f"01JH00000000000000000000{n:02d}") for n in range(7)]
    store_sweep_sides(cache, _sweep_reply(), _sides(), PRODUCED)

    evicted = evict(cache)

    assert sorted(evicted.entries) == sorted(f"pair/{key}" for key in keys[:2])
    assert _entries(cache, "pair") == sorted(keys[2:])
    assert len(_entries(cache, "sweep")) == 1


@pytest.mark.usefixtures("clock")
def test_eviction_keeps_the_newest_entries_under_the_byte_cap(cache: ResultCache) -> None:
    keys = [_pair_at(cache, -float(n), f"01JH00000000000000000000{n:02d}") for n in range(3)]
    size = (cache.folder / "pair" / keys[0] / "entry.json").stat().st_size

    evicted = evict(cache, cap=size * 2)

    assert evicted.entries == (f"pair/{keys[0]}",)
    assert _entries(cache, "pair") == sorted(keys[1:])


def test_a_damaged_entry_is_evicted_whatever_its_age(cache: ResultCache) -> None:
    key = store_pairs(cache, _pair_reply(), _pairs(), PRODUCED)[0].key
    (cache.folder / "pair" / key / "entry.json").write_bytes(b"not json")

    assert evict(cache).entries == (f"pair/{key}",)
    assert _entries(cache, "pair") == []


def test_a_kind_folder_over_its_listing_cap_is_removed_whole(
    cache: ResultCache, monkeypatch: pytest.MonkeyPatch
) -> None:
    for n in range(3):
        _pair_at(cache, -float(n), f"01JH00000000000000000000{n:02d}")
    store_sweep_sides(cache, _sweep_reply(), _sides(), PRODUCED)
    monkeypatch.setattr(result_cache, "LISTING_CAP", 2)

    evicted = evict(cache)

    assert evicted.swept == ("pair",)
    assert not (cache.folder / "pair").exists()
    assert lookup_pair(cache, _pair_document()) == Miss()
    assert isinstance(lookup_sweep(cache, _sweep_document(), _near()), Hit)


def test_a_kind_folder_over_its_listing_cap_is_removed_a_bounded_part_per_eviction(
    cache: ResultCache, monkeypatch: pytest.MonkeyPatch
) -> None:
    for n in range(3):
        _pair_at(cache, -float(n), f"01JH00000000000000000000{n:02d}")
    monkeypatch.setattr(result_cache, "LISTING_CAP", 2)
    monkeypatch.setattr(cache_folder, "REMOVE_BUDGET", 2)

    first = evict(cache)
    (left,) = [name for name in os.listdir(cache.folder) if name.startswith(".evict-")]
    evict(cache)
    evict(cache)

    assert (first.swept, first.failed) == (("pair",), ())
    assert not (cache.folder / left).exists()


def test_an_eviction_stopped_by_a_failed_sync_still_counts_the_entries_it_moved_out(
    cache: ResultCache, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = store_pairs(cache, _pair_reply(), _pairs(), PRODUCED)[0].key

    def failed(_folder: int) -> None:
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(cache_folder, "sync_fd", failed)
    progress = Eviction()
    root = cache.open(create=False)
    assert root is not None
    try:
        with pytest.raises(OSError):
            evict_held(root, progress, keep=0)
    finally:
        os.close(root)

    assert progress.entries == [f"pair/{key}"]


@pytest.mark.usefixtures("clock")
def test_gc_evicts_the_result_cache_and_counts_what_it_removed(cache: ResultCache, store: Store) -> None:
    keys = [_pair_at(cache, -float(n), f"01JH00000000000000000000{n:02d}") for n in range(6)]

    done = collect(store, PROJECT_ID)

    assert isinstance(done, Collected)
    assert done.results.entries == (f"pair/{keys[0]}",)
    assert _entries(cache, "pair") == sorted(keys[1:])
