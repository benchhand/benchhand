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
import json
import subprocess
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from functools import cache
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
    monkeypatch.setattr(validation, "_registry", cache(validation._registry.__wrapped__))
    monkeypatch.setattr(validation, "_packaged_registry", None, raising=False)
    monkeypatch.setattr(validation, "_compiled", {})


def test_an_explicit_registry_is_judged_without_the_packaged_schemas(
    unreadable_packaged_schemas: None,
) -> None:
    with pytest.raises(json.JSONDecodeError):
        validation._registry()
    registry = _integer_registry("independent")
    assert violations("urn:benchhand:test:independent", 5, registry=registry) == []
    (refused,) = violations("urn:benchhand:test:independent", "x", registry=registry)
    assert refused.message == "'x' is not of type 'integer'"
    assert isinstance(ContractValidator({"type": "integer"}, registry=registry), ContractValidator)


class _CountingCompiles:
    """``_rust_copy`` as it was, counting the calls for each registry, and optionally slowed or held."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, hold: threading.Event | None = None) -> None:
        self.calls: Counter[int] = Counter()
        self.entered = threading.Event()
        self._hold = hold
        self._real = validation._rust_copy
        monkeypatch.setattr(validation, "_rust_copy", self)

    def __call__(self, registry: Registry) -> jsonschema_rs.Registry | None:
        self.calls[id(registry)] += 1
        self.entered.set()
        if self._hold is not None:
            assert self._hold.wait(timeout=10)
        else:
            time.sleep(0.005)  # widen the window in which a second thread misses too
        return self._real(registry)


@pytest.fixture
def small_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(validation, "_compiled", {})
    monkeypatch.setattr(validation, "_building", {}, raising=False)
    monkeypatch.setattr(validation, "COMPILED_REGISTRIES", 4)


def _look_up_together(registries: list[Registry]) -> list[validation._Compiled]:
    barrier = threading.Barrier(len(registries))

    def look_up(registry: Registry) -> validation._Compiled:
        barrier.wait(timeout=10)
        return validation._compiled_for(registry)

    with ThreadPoolExecutor(max_workers=len(registries)) as pool:
        futures = [pool.submit(look_up, registry) for registry in registries]
        return [future.result(timeout=30) for future in futures]  # raises what a thread raised


def test_threads_that_miss_together_compile_each_registry_once(
    monkeypatch: pytest.MonkeyPatch, small_cache: None
) -> None:
    monkeypatch.setattr(validation, "COMPILED_REGISTRIES", 256)
    counting = _CountingCompiles(monkeypatch)
    shared = _integer_registry("shared")
    registries = [shared] * 8 + [_integer_registry(f"own-{n}") for n in range(8)]
    found = _look_up_together(registries)
    assert {id(entry) for entry in found[:8]} == {id(found[0])}
    assert counting.calls[id(shared)] == 1
    assert all(count == 1 for count in counting.calls.values())
    assert len(validation._compiled) == 9


class _SlowToInsert(dict[int, Any]):
    """A cache that is slow to take an entry, which holds open the gap between a thread's check of the bound and
    its insert, so that a thread without the lock passes the bound."""

    def __setitem__(self, key: int, value: Any) -> None:
        time.sleep(0.01)
        super().__setitem__(key, value)


def test_threads_that_miss_together_never_pass_the_bound_or_trip_on_an_eviction(
    monkeypatch: pytest.MonkeyPatch, small_cache: None
) -> None:
    monkeypatch.setattr(validation, "_compiled", _SlowToInsert())
    _CountingCompiles(monkeypatch)
    registries = [_integer_registry(f"own-{n}") for n in range(16)] + [_integer_registry("shared")] * 8
    _look_up_together(registries)
    assert len(validation._compiled) <= 4


def test_a_thread_that_misses_while_another_compiles_the_same_registry_waits_for_it(
    monkeypatch: pytest.MonkeyPatch, small_cache: None
) -> None:
    release = threading.Event()
    counting = _CountingCompiles(monkeypatch, hold=release)
    registry = _integer_registry("held")
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(validation._compiled_for, registry)
        assert counting.entered.wait(timeout=10)
        second = pool.submit(validation._compiled_for, registry)
        with pytest.raises(FutureTimeout):
            second.result(timeout=0.3)  # it waits; it doesn't compile too
        release.set()
        assert first.result(timeout=10) is second.result(timeout=10)
    assert counting.calls[id(registry)] == 1


def test_threads_that_ask_for_the_same_schema_of_a_registry_build_its_validator_once(
    monkeypatch: pytest.MonkeyPatch, small_cache: None
) -> None:
    registry = _integer_registry("per-schema")
    compiled = validation._compiled_for(registry)
    release = threading.Event()
    entered = threading.Event()
    built: list[str] = []
    real = validation._validator_in

    def held(found_registry: Registry, schema_id: str) -> ContractValidator:
        built.append(schema_id)
        entered.set()
        assert release.wait(timeout=10)
        return real(found_registry, schema_id)

    monkeypatch.setattr(validation, "_validator_in", held)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(compiled.validator, "urn:benchhand:test:per-schema")
        assert entered.wait(timeout=10)
        second = pool.submit(compiled.validator, "urn:benchhand:test:per-schema")
        with pytest.raises(FutureTimeout):
            second.result(timeout=0.3)
        release.set()
        assert first.result(timeout=10) is second.result(timeout=10)
    assert built == ["urn:benchhand:test:per-schema"]
