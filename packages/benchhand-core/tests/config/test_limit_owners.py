# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The registry loads its owners' declared limits on its first read and publishes them all at once (ADR-0024;
spec 009, FR-071 and FR-077). A fresh process that imports only the config API sees spec 009's limits; an owner
that fails, or a name two owners declare, publishes nothing and the next read starts clean; concurrent first
reads see every entry or an exception; an owner that reads the registry during its own import doesn't deadlock.

The owners here are the test's own modules, written under ``tmp_path`` and run as real imports."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import threading
import types
from collections.abc import Iterator
from pathlib import Path

import pytest
from benchhand_core.config import REGISTRY, DuplicateLimitError, LimitRegistry, limit_owners, resolve_limits

RETIRED_TABLES = {"doctor", "setup", "rules"}
"""Spec 009's tables: their bounds are fixed constants, so no entry has one of these as its table (security cut S24)."""

FRESH = """\
import json, sys
from benchhand_core.config import resolve_limits
before = "benchhand_core.env" in sys.modules
resolved = resolve_limits(())
print(json.dumps({"env_before": before, "names": sorted(resolved.values)}))
"""


def test_a_fresh_process_resolves_the_owners_limits_without_importing_them(tmp_path: Path) -> None:
    env = {
        **os.environ,
        "HOME": str(tmp_path / "home"),
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
        "PYTHONPYCACHEPREFIX": str(tmp_path / "pycache"),
    }
    done = subprocess.run(
        [sys.executable, "-c", FRESH],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )

    out = json.loads(done.stdout)
    assert out["env_before"] is False, "the config API alone must not import the owner"
    assert [name for name in out["names"] if name.split(".")[0] in RETIRED_TABLES] == []


def test_the_module_registry_loads_the_listed_owners() -> None:
    assert limit_owners.LIMIT_OWNERS[0] == "benchhand_core.flow.limits"
    assert len(limit_owners.LIMIT_OWNERS) == 6
    assert {entry.owner for entry in REGISTRY.entries()} == {
        "001",
        "004",
        "006",
        "007",
        "008",
        "010",
        "011",
    }
    assert not {entry.name for entry in REGISTRY.entries() if entry.name.split(".")[0] in RETIRED_TABLES}


def test_an_owner_that_fails_to_import_fails_every_read() -> None:
    registry = LimitRegistry(("benchhand_core.no_such_limit_owner",))

    for read in (registry.entries, registry.key_paths, lambda: resolve_limits((), registry=registry)):
        with pytest.raises(ModuleNotFoundError, match="no_such_limit_owner"):
            read()


HOOK = (
    'LimitEntry("providers.hook_timeout_s", "010", BenchhandProviderSettingsProvisional, LimitUnit.seconds)'
)
LONG_HOOK = 'LimitEntry("providers.long_hook_timeout_s", "010", BenchhandProviderSettingsProvisional, LimitUnit.seconds)'
OWNER_HEADER = """\
import sys
from benchhand_contracts.models.provider.settings_schema import BenchhandProviderSettingsProvisional
from benchhand_core.config import LimitEntry, LimitUnit

hold = sys.modules[{holder!r}]
hold.RUNS.append(__name__)
"""


class _Owners:
    """Owner modules of the test's own under ``tmp_path``, and a holder module they reach for the test's
    events and counters. Every module is dropped from ``sys.modules`` at the end."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root, self.prefix = tmp_path, f"limit_owner_{tmp_path.name}"
        self.holder = types.SimpleNamespace(RUNS=[], STARTED=threading.Event(), RELEASE=threading.Event())
        self._monkeypatch = monkeypatch
        monkeypatch.setitem(sys.modules, f"{self.prefix}_holder", self.holder)
        monkeypatch.syspath_prepend(str(tmp_path))

    def write(self, suffix: str, body: str) -> str:
        name = f"{self.prefix}_{suffix}"
        header = OWNER_HEADER.format(holder=f"{self.prefix}_holder")
        (self.root / f"{name}.py").write_text(header + textwrap.dedent(body), encoding="utf-8")
        self._monkeypatch.delitem(sys.modules, name, raising=False)
        return name


@pytest.fixture
def owners(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Owners]:
    made = _Owners(tmp_path, monkeypatch)
    yield made
    for name in [name for name in sys.modules if name.startswith(made.prefix)]:
        del sys.modules[name]


def _names(registry: LimitRegistry) -> list[str]:
    return [entry.name for entry in registry.entries()]


def test_an_owner_that_raises_publishes_nothing_and_a_retry_starts_clean(owners: _Owners) -> None:
    good = owners.write("good", f"LIMITS = ({LONG_HOOK},)\n")
    flaky = owners.write(
        "flaky",
        f"""\
        LIMITS = ({HOOK},)
        if hold.RUNS.count(__name__) == 1:
            raise RuntimeError("the owner's first import fails")
        """,
    )
    registry = LimitRegistry((good, flaky))

    with pytest.raises(RuntimeError, match="first import fails"):
        registry.entries()
    assert registry._entries is None, "the good owner's entries are not published alone"

    assert _names(registry) == ["providers.hook_timeout_s", "providers.long_hook_timeout_s"]
    assert owners.holder.RUNS.count(flaky) == 2, "the retry ran the owner again, from a clean state"


def test_a_name_two_owners_declare_is_refused_and_nothing_is_published(owners: _Owners) -> None:
    first = owners.write("first", f"LIMITS = ({HOOK}, {LONG_HOOK})\n")
    second = owners.write("second", f"LIMITS = ({HOOK},)\n")
    registry = LimitRegistry((first, second))

    for read in (registry.entries, registry.key_paths, lambda: resolve_limits((), registry=registry)):
        with pytest.raises(DuplicateLimitError, match=r"providers\.hook_timeout_s"):
            read()
    assert registry._entries is None, "a refused read publishes no entry"


def test_one_owner_declaring_a_name_twice_is_refused(owners: _Owners) -> None:
    owner = owners.write("twice", f"LIMITS = ({HOOK}, {HOOK})\n")

    with pytest.raises(DuplicateLimitError, match=r"providers\.hook_timeout_s"):
        LimitRegistry((owner,)).entries()


@pytest.mark.parametrize(
    "body",
    [
        "NOT_LIMITS = ()\n",
        f"LIMITS = [{HOOK}]\n",
        "LIMITS = ('providers.hook_timeout_s',)\n",
        "LIMITS = ()\n",
    ],
    ids=["missing", "a list", "not entries", "empty"],
)
def test_an_owner_without_a_tuple_of_entries_fails_the_read(owners: _Owners, body: str) -> None:
    good = owners.write("good", f"LIMITS = ({LONG_HOOK},)\n")
    bad = owners.write("bad", body)
    registry = LimitRegistry((good, bad))

    with pytest.raises(TypeError, match=f"{bad} doesn't export LIMITS"):
        registry.entries()
    assert registry._entries is None, "the good owner's entries are not published alone"


def test_concurrent_first_reads_see_every_entry_or_an_exception(owners: _Owners) -> None:
    fast = owners.write("fast", f"LIMITS = ({LONG_HOOK},)\n")
    slow = owners.write(
        "slow",
        f"""\
        hold.STARTED.set()
        assert hold.RELEASE.wait(30), "the test never released the owner's import"
        if hold.RUNS.count(__name__) == 1:
            raise RuntimeError("the owner's first import fails")
        LIMITS = ({HOOK},)
        """,
    )
    registry = LimitRegistry((fast, slow))
    readers = 6
    start = threading.Barrier(readers)
    seen: list[list[str] | BaseException] = []

    def read() -> None:
        start.wait()
        try:
            seen.append(_names(registry))
        except Exception as error:  # noqa: BLE001 - each reader's outcome is the result
            seen.append(error)

    threads = [threading.Thread(target=read, daemon=True) for _ in range(readers)]
    for thread in threads:
        thread.start()
    assert owners.holder.STARTED.wait(30)
    owners.holder.RELEASE.set()
    for thread in threads:
        thread.join(timeout=30)

    assert not any(thread.is_alive() for thread in threads), "a reader deadlocked"
    errors = [outcome for outcome in seen if isinstance(outcome, BaseException)]
    full = [
        outcome
        for outcome in seen
        if outcome == ["providers.hook_timeout_s", "providers.long_hook_timeout_s"]
    ]
    assert len(errors) == 1 and isinstance(errors[0], RuntimeError), seen
    assert len(full) == readers - 1, f"a reader saw a partial or empty set: {seen}"


def test_an_owner_reading_during_its_own_import_gets_a_typed_error_and_does_not_deadlock(
    owners: _Owners,
) -> None:
    owner = owners.write(
        "reader",
        f"""\
        from benchhand_core.config import LimitRegistryError
        LIMITS = ({HOOK},)
        try:
            SEEN_DURING_IMPORT = [entry.name for entry in hold.REGISTRY.entries()]
        except LimitRegistryError as error:
            SEEN_DURING_IMPORT = str(error)
        """,
    )
    registry = LimitRegistry((owner,))
    owners.holder.REGISTRY = registry
    names: list[str] = []

    reader = threading.Thread(target=lambda: names.extend(_names(registry)), daemon=True)
    reader.start()
    reader.join(timeout=30)

    assert not reader.is_alive(), "the read deadlocked on the owner's import"
    assert "read while its owners were being imported" in sys.modules[owner].SEEN_DURING_IMPORT
    assert names == ["providers.hook_timeout_s"]


def test_an_owner_that_reads_then_raises_leaves_nothing_published_and_a_retry_starts_clean(
    owners: _Owners,
) -> None:
    owner = owners.write(
        "readraise",
        f"""\
        from benchhand_core.config import LimitRegistryError
        LIMITS = ({HOOK},)
        try:
            hold.REGISTRY.entries()
        except LimitRegistryError:
            hold.NESTED_REFUSED = True
        if hold.RUNS.count(__name__) == 1:
            raise RuntimeError("the owner's first import fails")
        """,
    )
    registry = LimitRegistry((owner,))
    owners.holder.REGISTRY = registry
    owners.holder.NESTED_REFUSED = False

    with pytest.raises(RuntimeError, match="first import fails"):
        registry.entries()
    assert owners.holder.NESTED_REFUSED, "the nested read got the typed error"
    assert registry._entries is None, "the nested read published the owner's unfinished entries"

    assert _names(registry) == ["providers.hook_timeout_s"]
    assert owners.holder.RUNS.count(owner) == 2, "the retry ran the owner again"
