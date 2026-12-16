# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""When jsonschema-rs judges and when the engine before it does (PR #554 review r1).

jsonschema-rs judges an instance only when it provably reads it as Python holds it (built-in types only, integers
of 64 bits, no negative zero) and a registry only when its copy resolves references as the registry does. Every
other case is judged by ``jsonschema`` with ECMAScript patterns, as before, and its verdict is the one asserted
here. The validators of a registry are compiled once, and the first error of an object's extra members doesn't
depend on the hash seed.
"""

from __future__ import annotations

import copy
import gc
import json
import subprocess
import sys
import threading
import time
import weakref
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import benchhand_contracts
import jsonschema_rs
import pytest
from benchhand_contracts import validation, violations
from benchhand_contracts.validation import ContractValidator
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

MANIFEST_SCHEMA = Path(benchhand_contracts.__file__).parent / "schemas/provider/manifest.schema.json"
MANIFEST_ID = "https://benchhand.github.io/benchhand/contracts/provider/manifest.schema.json"


class AlwaysEqualDict(dict[Any, Any]):
    """A dict that says it equals anything, as a crafted instance would."""

    def __eq__(self, other: object) -> bool:
        return True

    __hash__ = None  # type: ignore[assignment]


def _manifest(timeouts: Any) -> dict[str, Any]:
    (example,) = (
        example
        for example in json.loads(MANIFEST_SCHEMA.read_text())["examples"]
        if example["name"] == "solver-calculix"
    )
    manifest = copy.deepcopy(example)
    manifest["timeouts"] = timeouts
    return manifest


def _old_engine_messages(schema_id: str, instance: Any) -> set[str]:
    """The messages of ``jsonschema``, which judged every instance before jsonschema-rs."""
    engine = Draft202012Validator({"$ref": schema_id}, registry=validation._registry())
    return {error.message for error in engine.iter_errors(instance)}


class _Refuses:
    """Stands for the jsonschema-rs engine of a validator, which must not be asked."""

    def is_valid(self, instance: Any) -> bool:
        raise AssertionError("jsonschema-rs judged an instance it may read differently")

    iter_errors = is_valid


UNCHANGED_BY_THE_BRIDGE = {
    "the largest unsigned 64 bit integer": {"solve": 2**64 - 1},
    "the smallest signed 64 bit integer": {"solve": -(2**63)},
    "a float": {"solve": 1.5},
    "a plain object": {"solve": 60},
}
READ_DIFFERENTLY = {
    "an integer beyond 64 bits": {"solve": 2**128},
    "an integer below 64 bits": {"solve": -(2**63) - 1},
    "a negative zero": {"solve": -0.0},
    "a dict subclass": AlwaysEqualDict({"solve": 60}),
    "a dict subclass that is invalid": AlwaysEqualDict({"solve": 0}),
}


@pytest.mark.parametrize("timeouts", UNCHANGED_BY_THE_BRIDGE.values(), ids=UNCHANGED_BY_THE_BRIDGE.keys())
def test_an_instance_of_built_in_types_within_64_bits_is_read_by_jsonschema_rs(timeouts: Any) -> None:
    assert validation._survives_the_bridge(_manifest(timeouts)) is True


@pytest.mark.parametrize("timeouts", READ_DIFFERENTLY.values(), ids=READ_DIFFERENTLY.keys())
def test_an_instance_the_bridge_may_change_is_judged_as_the_engine_before_jsonschema_rs_judged_it(
    timeouts: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest = _manifest(timeouts)
    assert validation._survives_the_bridge(manifest) is False
    monkeypatch.setattr(validation._validator(MANIFEST_ID), "_engine", _Refuses())
    found = {violation.message for violation in violations(MANIFEST_ID, manifest)}
    assert found == _old_engine_messages(MANIFEST_ID, manifest)


def test_an_instance_nested_past_the_depth_jsonschema_rs_reports_is_judged_by_the_engine_before_it() -> None:
    """jsonschema-rs raises "Recursion limit reached" when it reports an error on a value nested about 300 deep,
    which ``json`` and the engine before it judge (the F02 fuzz cell ``interfaces`` found it). The engine before
    jsonschema-rs then judges it, so the error is the one it gave."""
    schema = {"type": "object", "properties": {"id": {"type": "string"}}}
    deep: Any = "x"
    for _ in range(400):
        deep = [deep]
    expected = [error.message for error in Draft202012Validator(schema).iter_errors({"id": deep})]
    assert len(expected) == 1
    assert [error.message for error in ContractValidator(schema).iter_errors({"id": deep})] == expected
    assert ContractValidator(schema).is_valid({"id": deep}) is False


def test_a_dict_subclass_that_equals_anything_does_not_hide_a_key_that_is_not_a_string() -> None:
    """JSON text reads ``{1: "x"}`` back as ``{"1": "x"}``, which an always-true ``__eq__`` calls equal."""
    (refused,) = violations(MANIFEST_ID, _manifest(AlwaysEqualDict({1: "x"})))
    assert (refused.pointer, refused.message) == ("/timeouts", validation.I_JSON_RULE)


def _registry_retrieving_an_integer_schema() -> Registry:
    def retrieve(uri: str) -> Resource[Any]:
        assert uri == "urn:benchhand:test:integer"
        return DRAFT202012.create_resource({"type": "integer"})

    main = {"$id": "urn:benchhand:test:main", "$ref": "urn:benchhand:test:integer"}
    return Registry(retrieve=retrieve).with_resource(main["$id"], DRAFT202012.create_resource(main))


def test_a_reference_the_registry_retrieves_resolves_as_the_registry_does() -> None:
    registry = _registry_retrieving_an_integer_schema()
    assert violations("urn:benchhand:test:main", 5, registry=registry) == []
    (refused,) = violations("urn:benchhand:test:main", "x", registry=registry)
    assert refused.message == "'x' is not of type 'integer'"


def test_a_resource_the_rust_copy_can_not_import_is_judged_as_the_registry_holds_it() -> None:
    """jsonschema-rs refuses a set in a schema; ``jsonschema`` keeps it as an unknown keyword's value."""
    odd = {"$id": "urn:benchhand:test:odd", "type": "integer", "x-note": {1, 2}}
    registry = Registry().with_resource(odd["$id"], DRAFT202012.create_resource(odd))
    with pytest.raises(ValueError, match="Unsupported type"):
        jsonschema_rs.Registry([(odd["$id"], odd)], draft=jsonschema_rs.Draft202012)
    assert violations(odd["$id"], 5, registry=registry) == []
    assert [found.message for found in violations(odd["$id"], "x", registry=registry)] == [
        "'x' is not of type 'integer'"
    ]


def test_the_validator_of_a_registry_is_compiled_once(monkeypatch: pytest.MonkeyPatch) -> None:
    registry = Registry().with_resource(
        "urn:benchhand:test:compiled",
        DRAFT202012.create_resource({"$id": "urn:benchhand:test:compiled", "type": "integer"}),
    )
    built: list[object] = []
    engine = validation._engine
    monkeypatch.setattr(
        validation, "_engine", lambda *args, **kwargs: built.append(args) or engine(*args, **kwargs)
    )
    for instance in (1, "x", 2, "y", 3):
        violations("urn:benchhand:test:compiled", instance, registry=registry)
    assert len(built) == 1
    assert isinstance(ContractValidator({"type": "integer"}, registry=registry), ContractValidator)


@pytest.mark.usefixtures("small_cache")
def test_registries_with_the_same_contents_share_one_compiled_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    """Core makes a fresh registry of each tool's output schema for each project, so a long-lived worker that
    serves many projects compiles each schema once, not once per project (F8 fuzz run, PR #554 fix round 4)."""
    compiles = _SlowCompiles(monkeypatch)
    first, second = _integer_registry("same"), _integer_registry("same")
    assert first is not second
    assert _verdicts([first, second]) == [([], INTEGER_REFUSAL)] * 2
    assert validation._compiled_for(first) is validation._compiled_for(second)
    assert sum(compiles.calls.values()) == 1
    assert len(validation._compiled) == 1


@pytest.mark.usefixtures("small_cache")
def test_registries_with_different_contents_do_not_share_a_compiled_entry() -> None:
    integer = _integer_registry("differs")
    uri = _uri(integer)
    string = Registry().with_resource(uri, DRAFT202012.create_resource({"$id": uri, "type": "string"}))
    assert validation._compiled_for(integer) is not validation._compiled_for(string)
    assert [violation.message for violation in violations(uri, "x", registry=integer)] == INTEGER_REFUSAL
    assert violations(uri, "x", registry=string) == []


@pytest.mark.usefixtures("small_cache")
def test_a_registry_that_shares_an_entry_is_not_kept_alive_by_it() -> None:
    validation._compiled_for(_integer_registry("kept"))
    later = _integer_registry("kept")
    assert violations(_uri(later), 5, registry=later) == []
    gone = weakref.ref(later)
    del later
    gc.collect()
    assert gone() is None


SEED_SCRIPT = """
import json, sys
from benchhand_contracts import violations
from benchhand_contracts.validation import _validator

manifest = json.loads(sys.argv[1])
raised = None
try:
    _validator(sys.argv[2]).validate(manifest)
except Exception as error:
    raised = error.message
print(json.dumps([raised, [found.message for found in violations(sys.argv[2], manifest)]]))
"""
FIRST_ONE = "0 is less than the minimum of 1"
EVERY_ONE = [FIRST_ONE, "'x' is not of type 'integer'", "-1 is less than the minimum of 1"]


@pytest.mark.parametrize("beyond_64_bits", [False, True], ids=["by jsonschema-rs", "by the engine before it"])
@pytest.mark.parametrize("seed", ["0", "1", "7"])
def test_the_first_error_among_the_extra_members_of_an_object_is_the_same_under_every_hash_seed(
    seed: str, beyond_64_bits: bool, tmp_path: Path
) -> None:
    """``jsonschema`` loops over a set of the extra members, so its own first error changes with the hash seed;
    both engines here report them in the order of the instance."""
    timeouts: dict[str, Any] = {"zeta": 0, "alpha": "x", "mid": -1}
    if beyond_64_bits:
        timeouts["valid but past the bridge"] = 2**128
    done = subprocess.run(  # noqa: S603 -- the interpreter running this test
        [sys.executable, "-c", SEED_SCRIPT, json.dumps(_manifest(timeouts)), MANIFEST_ID],
        env={"PYTHONHASHSEED": seed, "PATH": ""},
        capture_output=True,
        text=True,
        check=True,
        cwd=tmp_path,
    )
    assert json.loads(done.stdout) == [FIRST_ONE, EVERY_ONE]


def _integer_registry(name: str) -> Registry:
    uri = f"urn:benchhand:test:{name}"
    return Registry().with_resource(uri, DRAFT202012.create_resource({"$id": uri, "type": "integer"}))


@pytest.fixture
def unreadable_packaged_schemas(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The packaged schema loader pointed at a malformed schema, as a fresh cache that is dropped afterwards."""
    schemas = tmp_path / "schemas"
    schemas.mkdir()
    (schemas / "broken.schema.json").write_text("{ not json")
    monkeypatch.setattr(validation, "files", lambda _package: tmp_path)
    monkeypatch.setattr(validation, "_packaged_catalog", None)
    monkeypatch.setattr(validation, "_compiled", {})


@pytest.mark.usefixtures("unreadable_packaged_schemas")
def test_an_explicit_registry_is_judged_without_the_packaged_schemas() -> None:
    with pytest.raises(json.JSONDecodeError):
        validation._registry()
    registry = _integer_registry("independent")
    assert violations("urn:benchhand:test:independent", 5, registry=registry) == []
    (refused,) = violations("urn:benchhand:test:independent", "x", registry=registry)
    assert refused.message == "'x' is not of type 'integer'"
    assert isinstance(ContractValidator({"type": "integer"}, registry=registry), ContractValidator)


class _SlowCompiles:
    """``_rust_copy`` as it was, slowed to widen the window in which a second thread misses too, and optionally
    holding its first call until released."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, hold_first: threading.Event | None = None) -> None:
        self.calls: Counter[int] = Counter()
        self.entered = threading.Event()
        self._hold_first = hold_first
        self._real = validation._rust_copy
        monkeypatch.setattr(validation, "_rust_copy", self)

    def __call__(self, registry: Registry) -> jsonschema_rs.Registry | None:
        self.calls[id(registry)] += 1
        first = not self.entered.is_set()
        self.entered.set()
        if first and self._hold_first is not None:
            assert self._hold_first.wait(timeout=10)
        else:
            time.sleep(0.005)
        return self._real(registry)


@pytest.fixture
def small_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(validation, "_compiled", {})
    monkeypatch.setattr(validation, "COMPILED_REGISTRIES", 4)


def _look_up_together(registries: list[Registry]) -> list[validation._Compiled]:
    barrier = threading.Barrier(len(registries))

    def look_up(registry: Registry) -> validation._Compiled:
        barrier.wait(timeout=10)
        return validation._compiled_for(registry)

    with ThreadPoolExecutor(max_workers=len(registries)) as pool:
        futures = [pool.submit(look_up, registry) for registry in registries]
        return [future.result(timeout=30) for future in futures]  # raises what a thread raised


INTEGER_REFUSAL = ["'x' is not of type 'integer'"]


def _verdicts(registries: list[Registry]) -> list[tuple[list[str], list[str]]]:
    return [
        (
            [violation.message for violation in violations(_uri(registry), 5, registry=registry)],
            [violation.message for violation in violations(_uri(registry), "x", registry=registry)],
        )
        for registry in registries
    ]


def _uri(registry: Registry) -> str:
    (uri,) = registry
    return uri


def test_threads_that_judge_together_each_get_the_verdict_and_keep_the_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(validation, "_compiled", {})
    _SlowCompiles(monkeypatch)
    threads = 16
    shared = _integer_registry("shared")
    own = [_integer_registry(f"own-{n}") for n in range(validation.COMPILED_REGISTRIES + 44)]
    batches = [[shared, *own[index::threads]] for index in range(threads)]
    barrier = threading.Barrier(threads)

    def judge(batch: list[Registry]) -> list[tuple[list[str], list[str]]]:
        barrier.wait(timeout=10)
        return _verdicts(batch)

    with ThreadPoolExecutor(max_workers=threads) as pool:
        futures = [pool.submit(judge, batch) for batch in batches]
        found = [future.result(timeout=60) for future in futures]  # raises what a thread raised
    assert all(verdict == ([], INTEGER_REFUSAL) for verdicts in found for verdict in verdicts)
    assert sum(len(verdicts) for verdicts in found) == len(own) + threads
    assert validation.COMPILED_REGISTRIES == 256
    assert len(validation._compiled) <= validation.COMPILED_REGISTRIES


class _SlowToInsert(dict[str, Any]):
    """A cache that is slow to take an entry, which holds open the gap between a thread's check of the bound and
    its insert, so that a thread without the lock passes the bound."""

    def __setitem__(self, key: str, value: Any) -> None:
        time.sleep(0.01)
        super().__setitem__(key, value)


@pytest.mark.usefixtures("small_cache")
def test_threads_that_miss_together_never_pass_the_bound_or_trip_on_an_eviction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(validation, "_compiled", _SlowToInsert())
    _SlowCompiles(monkeypatch)
    registries = [_integer_registry(f"own-{n}") for n in range(16)] + [_integer_registry("shared")] * 8
    found = _look_up_together(registries)
    assert len(validation._compiled) <= 4
    assert all(entry.registry is registry for entry, registry in zip(found, registries, strict=True))


@pytest.mark.usefixtures("small_cache")
def test_a_thread_that_misses_while_another_compiles_the_same_registry_does_not_wait_and_both_get_one_entry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release = threading.Event()
    compiles = _SlowCompiles(monkeypatch, hold_first=release)
    registry = _integer_registry("held")
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(validation._compiled_for, registry)
        assert compiles.entered.wait(timeout=10)
        second = pool.submit(validation._compiled_for, registry).result(timeout=10)  # no lock is held for it
        release.set()
        assert first.result(timeout=10) is second  # the later build is dropped for the one kept
    assert compiles.calls[id(registry)] == 2


@pytest.mark.usefixtures("small_cache")
def test_a_thread_that_asks_for_a_schema_another_is_building_does_not_wait_and_both_get_one_validator(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = _integer_registry("per-schema")
    compiled = validation._compiled_for(registry)
    release = threading.Event()
    entered = threading.Event()
    real = validation._validator_in

    def holds_the_first(found_registry: Registry, schema_id: str) -> ContractValidator:
        if not entered.is_set():
            entered.set()
            assert release.wait(timeout=10)
        return real(found_registry, schema_id)

    monkeypatch.setattr(validation, "_validator_in", holds_the_first)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(compiled.validator, "urn:benchhand:test:per-schema")
        assert entered.wait(timeout=10)
        second = pool.submit(compiled.validator, "urn:benchhand:test:per-schema").result(timeout=10)
        release.set()
        assert first.result(timeout=10) is second


NESTED = "urn:benchhand:test:nested"


@pytest.mark.usefixtures("small_cache")
def test_a_registry_whose_retrieve_validates_against_the_same_registry_does_not_deadlock() -> None:
    """A registry with a ``retrieve`` is judged by the engine before jsonschema-rs, never by jsonschema-rs, and no
    lock is held while it resolves, so a retrieve that validates against its own registry returns."""
    nested: list[list[str]] = []

    def retrieve(uri: str) -> Resource:
        nested.append(
            [violation.message for violation in violations(f"{NESTED}:known", "x", registry=registry)]
        )
        return DRAFT202012.create_resource({"$id": uri, "type": "integer"})

    known = DRAFT202012.create_resource({"$id": f"{NESTED}:known", "type": "integer"})
    registry = Registry(retrieve=retrieve).with_resource(f"{NESTED}:known", known)
    found: list[list[str]] = []
    judge = threading.Thread(
        target=lambda: found.append(
            [violation.message for violation in violations(f"{NESTED}:fetched", "x", registry=registry)]
        ),
        daemon=True,  # a deadlocked judge can't keep the test run alive
    )
    judge.start()
    judge.join(timeout=10)
    assert not judge.is_alive(), "validation inside a registry's retrieve deadlocked"
    assert found == [INTEGER_REFUSAL]
    assert nested and all(messages == INTEGER_REFUSAL for messages in nested)
    assert validation._compiled_for(registry).engine_registry is None  # the Rust path is never reached


@pytest.fixture
def cold_packaged(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The packaged contracts not read yet, and their reader slowed so that two first calls overlap in it unless
    they are serialised."""
    monkeypatch.setattr(validation, "_packaged_catalog", None)
    monkeypatch.setattr(validation, "_compiled", {})
    validation._validator.cache_clear()
    real = validation.files
    entered = threading.Semaphore(0)
    readers = Counter[str]()

    def overlapping(package: str) -> Any:
        readers["entered"] += 1
        entered.release()
        if readers["entered"] == 1:
            entered.acquire()
            entered.acquire(timeout=0.5)  # a second reader, if one can get in alongside this one
        return real(package)

    monkeypatch.setattr(validation, "files", overlapping)
    yield
    validation._validator.cache_clear()


@pytest.mark.usefixtures("cold_packaged")
def test_two_first_calls_read_one_packaged_registry_and_report_where_a_keyword_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each thread's first ``violations`` makes its first read of the packaged contracts."""
    read: list[Registry] = []
    real = validation._registry

    def recorded() -> Registry:
        read.append(real())
        return read[-1]

    monkeypatch.setattr(validation, "_registry", recorded)
    barrier = threading.Barrier(2)

    def first_call(_: int) -> list[str]:
        barrier.wait(timeout=10)
        return [violation.schema_path for violation in violations(MANIFEST_ID, _manifest("x"))]

    with ThreadPoolExecutor(max_workers=2) as pool:
        found = list(pool.map(first_call, range(2), timeout=30))
    assert found == [[f"{MANIFEST_ID}#/properties/timeouts/type"]] * 2
    assert all(registry is read[0] for registry in read)
