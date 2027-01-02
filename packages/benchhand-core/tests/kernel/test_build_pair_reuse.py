# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build reuses each interference pair from the result cache only under its exact key, asks the kernel for the
others, and judges every pair again with the current record (result cache design §2 ``pair/1``, §4 Pairs, §5; slice
5, bead bhn-apggz). Real builds of the lamp fixture over the fake kernel of ``kernel.test_build_reuse``, whose
accessor here also gives each provider a launch digest, as the host does: a pair is keyed by its provider's launch."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.project.assembly_schema import ProjectJoint, ProjectRole
from benchhand_contracts.models.provider.protocol_schema import (
    KernelBuildPartsInput,
    KernelInterferenceInput,
    KernelName,
)
from benchhand_core.checks import interference as interfering
from benchhand_core.kernel import pair_cache
from benchhand_core.kernel.build_job import BuildCall, BuildDone, KernelParts, build_version
from benchhand_core.kernel.interference_stage import KernelInterference
from benchhand_core.kernel.result_cache import RESULT_CACHE_DIR, result_key
from benchhand_core.kernel.scene import Instance
from benchhand_core.kernel.stage_times import StageClock
from benchhand_core.project.store import Store, find_store, project_store_dir
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers.environments.key import LaunchedEnvironment
from project.save_support import World

from kernel.test_build_job import LAMP_PAIRS, interference_hook, interference_reply
from kernel.test_build_lock import launched
from kernel.test_build_reuse import KEYS, Accessor, Kernel, _edit, _lamp, _receipt, _save

LAUNCHES = {"kernel-cadquery": "c" * 64, "kernel-build123d": "b" * 64}
HEAD_PAIRS = {pair for pair in LAMP_PAIRS if "head" in pair.split("+")}
"""The pairs with the head, LMP-0004, in them."""
MOVED_PAIRS = {pair for pair in LAMP_PAIRS if {"head", "head-bushing", "head-insert"} & set(pair.split("+"))}
"""The pairs with an occurrence that rides on j-003: the head, and its bushing and insert on the head's fixed joints."""


@dataclass
class Launching(Accessor):
    """The fake accessor with each provider's launch digest, as ``ProviderHost.launch_digests`` serves them."""

    def launch_digests(self) -> dict[str, str]:
        return dict(LAUNCHES)


def _run(
    project: World,
    version: str,
    *,
    keys: Accessor | None = None,
    fresh: bool = False,
    kernel: Kernel | None = None,
) -> tuple[BuildDone, Kernel, StageClock]:
    kernel = kernel or Kernel()
    clock = StageClock()
    call = BuildCall(version, new_ulid(), stages=clock, fresh=fresh)
    done = build_version(project.open(), kernel, call, keys or Launching())
    assert isinstance(done, BuildDone), done
    assert not done.failed, done.errors
    return done, kernel, clock


def _asked(kernel: Kernel) -> set[str]:
    """Every lamp pair the kernel was asked about, over each interference request it got, by its subject: the request
    names a pair's occurrences sorted, the subject in scene order."""
    sent = {
        frozenset((pair.a, pair.b)) for _, _, request in kernel.interferences for pair in request.pairs or []
    }
    return {subject for subject in LAMP_PAIRS if frozenset(subject.split("+")) in sent}


def _checks(done: BuildDone) -> dict[str, dict[str, Any]]:
    checks = json.loads((done.job.folder / "checks.json").read_bytes())
    return {each["subject"]: each for each in checks["checks"] if each["check"] == "no_interference"}


def _unmarked(results: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {
        subject: {k: v for k, v in each.items() if k not in ("source", "reused_from")}
        for subject, each in results.items()
    }


def _pair_cache(project: World) -> Path:
    store = find_store(project.folder)
    assert isinstance(store, Store)
    return project_store_dir(store, project.open().project_id) / RESULT_CACHE_DIR / "pair"


def test_a_rebuild_reuses_every_pair_judges_it_again_and_marks_it(tmp_path: Path) -> None:
    """PR-justified: design §5.1 and §5.4, a hit equals a fresh run but for its marks, which the receipt lists."""
    project = _lamp(tmp_path)
    version = _save(project, "0.1.0")
    first, kernel, _ = _run(project, version)
    assert _asked(kernel) == set(LAMP_PAIRS)
    assert all("source" not in each for each in _checks(first).values())
    assert "reused_results" not in _receipt(first)

    again, kernel, clock = _run(project, version)
    assert kernel.interferences == []  # every pair came from the cache: no request at all
    found = _checks(again)
    assert _unmarked(found) == _unmarked(_checks(first))
    origin = {"version": "0.1.0", "version_commit": str(first.job.version_commit), "job": first.job_id}
    assert {subject: (each["source"], each["reused_from"]) for subject, each in found.items()} == {
        subject: ("reused", origin) for subject in LAMP_PAIRS
    }
    listed = _receipt(again)["reused_results"]  # schema-valid: _receipt checks it
    assert [row["kind"] for row in listed] == ["pair"] * len(LAMP_PAIRS)
    assert {row["entry"] for row in listed} == {f"result-cache/pair/{row['key']}" for row in listed}
    assert all(row["reused_from"] == origin for row in listed)
    (row,) = [each.to_wire() for each in clock.times() if each.stage == "interference"]
    assert (row["seconds"], row["source"], row["reused_from"]) == (0.0, "reused", origin)


OVERLAP = [{"volume_mm3": 2.0, "bbox": {"min": [0.0, 0.0, 0.0], "max": [1.0, 1.0, 1.0]}}]
"""One overlap component, inside IF-006's region once it states one."""
SAVED_END = 'a = { occ = "upper-link", feature = "head_clevis" }'
REGION_END = 'a = { occ = "upper-link", feature = "head_clevis", region = { min = [-500, -500, -500], max = [500, 500, 500] } }'
"""IF-006's end on the upper link as saved, and with a region around the whole link: a judge-only edit, since IF-006
states no limits, so it is no press fit the request carries."""


def _overlapping(request: KernelInterferenceInput) -> KernelInterference:
    """The reply that gives ``upper-link+head`` the one component :data:`OVERLAP`, and every other pair none."""
    return interference_hook(
        "kernel-cadquery", interference_reply(request, {("head", "upper-link"): OVERLAP})
    )


def test_a_judge_only_edit_changes_a_reused_pair_s_verdict_without_asking_the_kernel(tmp_path: Path) -> None:
    """PR-justified: design §4 Pairs, a reused row is judged with the current record: a region the request doesn't
    carry turns an unlocalized overlap into an intended one with no interference request at all."""
    project = _lamp(tmp_path)
    first, _, _ = _run(project, _save(project, "0.1.0"), kernel=Kernel(interfered=_overlapping))
    assert (_checks(first)["upper-link+head"]["status"], "source" in _checks(first)["upper-link+head"]) == (
        "unknown",
        False,
    )
    _edit(project.folder / "interfaces.toml", SAVED_END, REGION_END)
    done, kernel, _ = _run(project, _save(project, "0.2.0"))
    assert kernel.interferences == []
    found = _checks(done)["upper-link+head"]
    assert (found["status"], found["source"]) == ("pass", "reused")


def test_a_changed_part_asks_the_kernel_only_for_its_pairs(tmp_path: Path) -> None:
    """PR-justified: design §4 Pairs, a pair reruns when either part's STEP changes and for nothing else."""
    project = _lamp(tmp_path)
    first, _, _ = _run(project, _save(project, "0.1.0"))
    _edit(project.folder / "parts/LMP-0004/part.toml", "cap_wall = 3.0", "cap_wall = 3.2")
    done, kernel, clock = _run(project, _save(project, "0.2.0"))
    assert _asked(kernel) == HEAD_PAIRS
    found = _checks(done)
    assert set(found) == set(LAMP_PAIRS)
    assert {subject for subject, each in found.items() if each.get("source") == "reused"} == (
        set(LAMP_PAIRS) - HEAD_PAIRS
    )
    assert {each["reused_from"]["job"] for each in found.values() if "reused_from" in each} == {first.job_id}
    stages = [each.to_wire() for each in clock.times() if each.stage == "interference"]
    assert sorted("source" in each for each in stages) == [False, True]  # the fresh batch and the reused one


def test_an_upstream_joint_origin_reruns_the_pairs_it_moves_and_a_range_edit_reruns_none(
    tmp_path: Path,
) -> None:
    """PR-justified: design §2 ``pair/1`` keys the joints on each occurrence's path to the world, without range."""
    project = _lamp(tmp_path)
    _run(project, _save(project, "0.1.0"))
    _edit(project.folder / "assembly.toml", "range = [-45, 45]", "range = [-40, 40]")
    _, kernel, _ = _run(project, _save(project, "0.2.0"))
    assert kernel.interferences == []
    _edit(project.folder / "assembly.toml", "origin = [360, 0, 40]", "origin = [361, 0, 40]")  # j-003's
    _, kernel, _ = _run(project, _save(project, "0.3.0"))
    assert _asked(kernel) == MOVED_PAIRS


def test_a_reply_whose_coverage_is_not_pass_stores_none_of_its_rows(tmp_path: Path) -> None:
    """PR-justified: design §5.2, a pair is stored only from a reply whose coverage is pass (bhn-8aikd)."""
    project = _lamp(tmp_path)
    version = _save(project, "0.1.0")

    def unknown(request: KernelInterferenceInput) -> KernelInterference:
        return interference_hook("kernel-cadquery", interference_reply(request), coverage="unknown")

    done, _, _ = _run(project, version, kernel=Kernel(interfered=unknown))
    assert {each["reason"] for each in _checks(done).values()} == {"interference.not_run"}
    assert not _pair_cache(project).exists() or not any(_pair_cache(project).iterdir())
    _, kernel, _ = _run(project, version)
    assert _asked(kernel) == set(LAMP_PAIRS)
    _, kernel, _ = _run(project, version)
    assert kernel.interferences == []  # the positive control: the passing reply's rows were stored


@pytest.mark.parametrize("second", ["equal", "other"])
def test_a_passing_reply_with_two_rows_for_a_pair_stores_neither_and_the_pair_runs_again(
    tmp_path: Path, second: str
) -> None:
    """PR #1909 review r1 (P1): the judge credits no pair a reply holds two rows of, so the store keeps none of them,
    and a later build asks the kernel again and fails an overlap it finds (at 1d3cdb9 the first row was stored and a
    rebuild passed the pair from it)."""
    project = _lamp(tmp_path)
    version = _save(project, "0.1.0")

    def twice(request: KernelInterferenceInput) -> KernelInterference:
        reply = interference_reply(request)
        (row,) = [each for each in reply.values.pairs if {each.a, each.b} == {"base", "head"}]
        overlapped = interference_reply(request, {("base", "head"): OVERLAP}).values.pairs
        (other,) = [each for each in overlapped if {each.a, each.b} == {"base", "head"}]
        reply.values.pairs.append(row.model_copy() if second == "equal" else other)
        return interference_hook("kernel-cadquery", reply)

    done, _, _ = _run(project, version, kernel=Kernel(interfered=twice))
    assert (_checks(done)["base+head"]["status"], _checks(done)["base+head"]["reason"]) == (
        "unknown",
        "interference.not_run",
    )

    def colliding(request: KernelInterferenceInput) -> KernelInterference:
        return interference_hook("kernel-cadquery", interference_reply(request, {("base", "head"): OVERLAP}))

    again, kernel, _ = _run(project, version, kernel=Kernel(interfered=colliding))
    assert _asked(kernel) == {"base+head"}
    found = _checks(again)["base+head"]
    assert (found["status"], "source" in found) == ("fail", False)
    assert "cache.store_conflict" not in {each.code for each in again.findings}


def test_a_fresh_build_on_a_warm_cache_asks_for_every_pair(tmp_path: Path) -> None:
    """PR-justified: design §5.3, a fresh build looks up nothing."""
    project = _lamp(tmp_path)
    version = _save(project, "0.1.0")
    _run(project, version)
    _, kernel, _ = _run(project, version)
    assert kernel.interferences == []  # the positive control: the cache is warm
    done, kernel, _ = _run(project, version, fresh=True)
    assert _asked(kernel) == set(LAMP_PAIRS)
    assert all("source" not in each for each in _checks(done).values())
    assert "reused_results" not in _receipt(done)


def test_a_fresh_build_on_a_cold_cache_stores_what_it_finds(tmp_path: Path) -> None:
    """PR-justified: design §5.3, a fresh build stores its results, so the next build reuses them."""
    project = _lamp(tmp_path)
    version = _save(project, "0.1.0")
    _run(project, version, fresh=True)
    assert len(list(_pair_cache(project).iterdir())) == len(LAMP_PAIRS)
    _, kernel, _ = _run(project, version)
    assert kernel.interferences == []


def test_a_provider_with_no_launch_digest_keys_no_pair(tmp_path: Path) -> None:
    """PR-justified: design §2, every key holds the provider's launch digest, so without one nothing is reused."""
    project = _lamp(tmp_path)
    version = _save(project, "0.1.0")
    _run(project, version)
    _, kernel, _ = _run(project, version, keys=Accessor())
    assert _asked(kernel) == set(LAMP_PAIRS)  # every pair's entry is there, and none is keyed
    _, kernel, _ = _run(project, version)
    assert kernel.interferences == []  # the positive control: with the digest, each is a hit


@dataclass
class Launched(Kernel):
    """The fake kernel with the host's launch record: each provider it built parts on, launched in the environment
    ``keys`` gives it."""

    keys: dict[str, str] = field(default_factory=lambda: dict(KEYS))
    dispatched: set[str] = field(default_factory=set)

    def build_parts(self, kernel: KernelName, out_dir: Path, stage: KernelBuildPartsInput) -> KernelParts:
        self.dispatched.add(f"kernel-{kernel.value}")
        return super().build_parts(kernel, out_dir, stage)

    def launched(self) -> dict[str, tuple[LaunchedEnvironment | None, ...]]:
        return {name: (launched(self.keys[name]),) for name in sorted(self.dispatched)}


def test_a_pair_is_reused_before_its_provider_launches_and_stored_only_from_its_key_s_launch(
    tmp_path: Path,
) -> None:
    """PR-justified: design §2, a pair's key names its provider's environment, so only a reply from that launch is
    stored; a build whose parts are all reused hasn't launched the provider when it looks its pairs up."""
    project = _lamp(tmp_path)
    version = _save(project, "0.1.0")
    _run(project, version, kernel=Launched(keys={**KEYS, "kernel-cadquery": "9" * 64}))
    _, kernel, _ = _run(project, version, kernel=Launched())
    assert _asked(kernel) == set(LAMP_PAIRS)  # the other launch stored nothing
    again = Launched()
    _, kernel, _ = _run(project, version, kernel=again)
    assert again.dispatched == set()  # every part reused: the assembling kernel never launched
    assert kernel.interferences == []


def test_a_damaged_entry_is_a_miss_that_the_kernel_answers_again(tmp_path: Path) -> None:
    """PR-justified: design §3, a damaged entry is a miss with cache.entry_damaged, never credit."""
    project = _lamp(tmp_path)
    version = _save(project, "0.1.0")
    _run(project, version)
    entries = sorted(_pair_cache(project).iterdir())
    assert len(entries) == len(LAMP_PAIRS)
    damaged = entries[0] / "entry.json"
    value = json.loads(damaged.read_bytes())
    value["payload"]["pair"]["overlap_mm3"] = 1.0
    damaged.write_text(json.dumps(value))
    done, kernel, _ = _run(project, version)
    (pair,) = _asked(kernel)
    assert value["payload"]["pair"]["a"] in pair and value["payload"]["pair"]["b"] in pair
    assert "cache.entry_damaged" in {each.code for each in done.findings}
    assert "source" not in _checks(done)[pair]


def test_a_warm_build_reuses_only_the_pairs_whose_receipt_rows_fit_its_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1909 review r1 (P2): each receipt row repeats its pair's key document, so a warm build takes a hit only
    while its row fits the receipt's budget for them and measures the rest, listing a row for each pair it reused
    (at 1d3cdb9 every hit was taken, whatever its rows came to)."""
    project = _lamp(tmp_path)
    version = _save(project, "0.1.0")
    _run(project, version)
    warm, _, _ = _run(project, version)
    rows = _receipt(warm)["reused_results"]
    assert len(rows) == len(LAMP_PAIRS)
    monkeypatch.setattr(pair_cache, "REUSED_RECEIPT_MAX_BYTES", pair_cache.receipt_bytes(rows[:3]))
    done, kernel, _ = _run(project, version)
    listed = _receipt(done)["reused_results"]
    reused = {subject for subject, each in _checks(done).items() if each.get("source") == "reused"}
    assert (len(listed), len(reused)) == (3, 3)
    assert _asked(kernel) == set(LAMP_PAIRS) - reused
    assert pair_cache.receipt_bytes(listed) <= pair_cache.REUSED_RECEIPT_MAX_BYTES


def test_a_reordered_assembly_asks_each_pair_the_same_way_round_and_stores_no_conflict(
    tmp_path: Path,
) -> None:
    """PR #1909 review r1 (P2): the request names each pair's occurrences sorted, so an assembly that declares two
    occurrences the other way round sends the kernel the same pair and a fresh build's row is the one stored (at
    1d3cdb9 the reversed request's echoed row marked the entry not reusable)."""
    project = _lamp(tmp_path)
    _run(project, _save(project, "0.1.0"))
    upper = '[occurrence.upper-link]\npn = "LMP-0003"\nparent = "arm_sub"\n\n'
    head = '[occurrence.head]\npn = "LMP-0004"\nparent = "arm_sub"\n\n'
    _edit(project.folder / "assembly.toml", upper + head, head + upper)
    version = _save(project, "0.2.0")
    done, kernel, _ = _run(project, version, fresh=True)
    assert "head+upper-link" in _checks(done)  # the scene now orders the head first
    assert all(pair.a < pair.b for _, _, request in kernel.interferences for pair in request.pairs or [])
    assert "cache.store_conflict" not in {each.code for each in done.findings}
    _, kernel, _ = _run(project, version)
    assert kernel.interferences == []


# the key, projected from the request


JOINTS = {
    "j-arm": ProjectJoint.model_validate(
        {
            "type": "revolute",
            "parent": "base",
            "child": "arm",
            "axis": [0.0, 1.0, 0.0],
            "origin": [0.0, 0.0, 40.0],
            "nominal": 0.0,
            "range": [-45.0, 45.0],
        }
    )
}
IDENTITY = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


def _request() -> dict[str, Any]:
    return {
        "operation": "interference",
        "geometry": [
            {"pn": pn, "step": {"path": f"/s/{pn}.step", "sha256": digit * 64}}
            for pn, digit in (("LMP-0001", "1"), ("LMP-0003", "3"))
        ],
        "occurrences": [
            {"occurrence": "base", "pn": "LMP-0001", "placement": list(IDENTITY)},
            {"occurrence": "arm", "pn": "LMP-0003", "placement": list(IDENTITY)},
        ],
        "pairs": [
            {
                "a": "base",
                "b": "arm",
                "fits": [{"id": "IF-001", "hole": "base", "hole_feature": "seat", "shaft_feature": "knurl"}],
            }
        ],
    }


def _key(
    request: dict[str, Any],
    joints: dict[str, ProjectJoint] = JOINTS,
    entries: dict[str, Any] | None = None,
    provider: dict[str, str] | None = None,
    version: str = "0.10.0",
) -> str:
    chains = pair_cache.chains(joints, [each["occurrence"] for each in request["occurrences"]])
    found = pair_cache.pair_documents(
        request,
        chains,
        {"LMP-0001": {"features": {"seat": {"kind": "bore"}}}} if entries is None else entries,
        provider or {"name": "kernel-cadquery", "runtime_key": "a" * 64, "launch": "b" * 64},
        version,
    )
    return result_key(found[("arm", "base")])


def test_every_input_of_a_pair_s_request_changes_its_key_and_its_range_does_not() -> None:
    """PR-justified: design §5.5, each field the kernel reads of a pair changes its key."""
    base = _key(_request())
    changes: list[Any] = []

    def changed(edit: Any) -> dict[str, Any]:
        request = _request()
        edit(request)
        return request

    changes.append(
        changed(lambda r: r["occurrences"][1].update(placement=[*IDENTITY[:3], 1.0, *IDENTITY[4:]]))
    )
    changes.append(changed(lambda r: r["occurrences"][1].update(pn="LMP-0001")))
    changes.append(changed(lambda r: r["geometry"][1]["step"].update(sha256="4" * 64)))
    changes.append(changed(lambda r: r["pairs"][0]["fits"][0].update(hole_feature="bore")))
    changes.append(
        changed(lambda r: r["pairs"][0]["fits"][0].update(hole_diameter_mm={"min": 3.9, "max": 4.1}))
    )
    changes.append(changed(lambda r: r["pairs"][0].pop("fits")))
    keys = {_key(each) for each in changes}
    moved = JOINTS["j-arm"].model_copy(update={"origin": [0.0, 0.0, 41.0]})
    keys.add(_key(_request(), {"j-arm": moved}))
    keys.add(_key(_request(), {"j-arm": JOINTS["j-arm"].model_copy(update={"nominal": 5.0})}))
    keys.add(_key(_request(), {}))
    keys.add(_key(_request(), entries={"LMP-0001": {"features": {"seat": {"kind": "slot"}}}}))
    keys.add(_key(_request(), entries={}))
    keys.add(
        _key(_request(), provider={"name": "kernel-cadquery", "runtime_key": "c" * 64, "launch": "b" * 64})
    )
    keys.add(
        _key(_request(), provider={"name": "kernel-cadquery", "runtime_key": "a" * 64, "launch": "d" * 64})
    )
    keys.add(_key(_request(), version="0.10.1"))
    assert base not in keys and len(keys) == 14
    ranged = JOINTS["j-arm"].model_copy(update={"range": [-10.0, 10.0]})
    assert _key(_request(), {"j-arm": ranged}) == base
    swapped = _request()
    swapped["pairs"][0].update(a="arm", b="base")
    found = pair_cache.pair_documents(
        swapped,
        pair_cache.chains(JOINTS, ["base", "arm"]),
        {"LMP-0001": {"features": {"seat": {"kind": "bore"}}}},
        {"name": "kernel-cadquery", "runtime_key": "a" * 64, "launch": "b" * 64},
        "0.10.0",
    )
    assert result_key(found[("arm", "base")]) == base  # a before b by path, whichever way it is asked


def test_the_request_names_a_pair_the_same_way_round_whichever_way_the_scene_orders_it() -> None:
    """PR #1909 review r1 (P2): the kernel echoes a pair's operands in its row, so the request sorts them, and a pair
    asked either way round is the same request, its fits kept (at 1d3cdb9 it sent them as the scene ordered them)."""
    placement = tuple(IDENTITY)
    instances = [
        Instance("base", "LMP-0001", ProjectRole.product, placement),
        Instance("arm", "LMP-0003", ProjectRole.product, placement),
    ]
    fit = {"id": "IF-001", "hole": "base", "hole_feature": "seat", "shaft_feature": "knurl"}
    one = interfering.interference_input(instances, [], [("base", "arm")], {("base", "arm"): [fit]})
    other = interfering.interference_input(instances, [], [("arm", "base")], {("arm", "base"): [fit]})
    assert one["pairs"] == other["pairs"] == [{"a": "arm", "b": "base", "fits": [fit]}]
