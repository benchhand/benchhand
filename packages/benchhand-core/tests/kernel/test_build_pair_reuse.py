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
from types import SimpleNamespace
from typing import Any

from benchhand_contracts.models.project.assembly_schema import ProjectJoint
from benchhand_contracts.models.provider.protocol_schema import (
    KernelBuildPartsInput,
    KernelInterferenceInput,
    KernelName,
)
from benchhand_core.kernel import pair_cache
from benchhand_core.kernel.build_job import BuildCall, BuildDone, KernelParts, build_version
from benchhand_core.kernel.interference_stage import KernelInterference
from benchhand_core.kernel.result_cache import RESULT_CACHE_DIR, result_key
from benchhand_core.kernel.stage_times import StageClock
from benchhand_core.project.store import Store, find_store, project_store_dir
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers.environments.key import LaunchedEnvironment
from benchhand_core.release import view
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
    """Every pair the kernel was asked about, over each interference request it got."""
    return {f"{pair.a}+{pair.b}" for _, _, request in kernel.interferences for pair in request.pairs or []}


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


def test_a_fresh_build_asks_for_every_pair_and_stores_what_it_finds(tmp_path: Path) -> None:
    """PR-justified: design §5.3, a fresh build looks up nothing but stores its results."""
    project = _lamp(tmp_path)
    version = _save(project, "0.1.0")
    _run(project, version)
    done, kernel, _ = _run(project, version, fresh=True)
    assert _asked(kernel) == set(LAMP_PAIRS)
    assert all("source" not in each for each in _checks(done).values())
    assert "reused_results" not in _receipt(done)
    _, kernel, _ = _run(project, version)
    assert kernel.interferences == []


def test_a_provider_with_no_launch_digest_keys_no_pair(tmp_path: Path) -> None:
    """PR-justified: design §2, every key holds the provider's launch digest, so without one nothing is reused."""
    project = _lamp(tmp_path)
    version = _save(project, "0.1.0")
    _run(project, version, keys=Accessor())
    _, kernel, _ = _run(project, version, keys=Accessor())
    assert _asked(kernel) == set(LAMP_PAIRS)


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


def test_a_release_takes_no_build_that_reused_a_result() -> None:
    """PR-justified: design §5.3, a release takes only a build that ran every result itself; slice 7 gives it its
    own code."""
    pinned = SimpleNamespace(
        build=SimpleNamespace(receipt={"parts": [], "reused_results": [{"kind": "pair"}]})
    )
    why = view._reuse(None, None, pinned)  # type: ignore[arg-type]  # the receipt is all it reads of a reused build
    assert why is not None and "fresh" in why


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
    return result_key(found[("base", "arm")])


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
