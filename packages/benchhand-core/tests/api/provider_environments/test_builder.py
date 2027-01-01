# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The build lifecycle (bead bhn-mol-psm3.2): real `uv`, offline, over wheels of synthetic packages."""

from __future__ import annotations

import fcntl
import json
import logging
import os
import resource
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import benchhand_core.providers.environments.builder as builder_module
import benchhand_core.providers.environments.runner as runner_module
import pytest
from benchhand_contracts.models.provider.warm_state_schema import WarmState, WarmUpValue
from benchhand_core.providers import (
    ManagedProvider,
    failure_finding,
)
from benchhand_core.providers.environments.builder import (
    PYTHON_INSTALL_LOCK,
    BuildRequest,
    EnvironmentBuilder,
    EnvironmentBuildFailure,
)
from benchhand_core.providers.environments.key import (
    EnvironmentKey,
)
from benchhand_core.providers.environments.runner import Bounds, ToolStopped, run_tool
from benchhand_core.providers.environments.store import (
    environments_folder,
    locate_environment,
)
from job_support import wait_until

from ..wheel_support import FIXTURES, FakeUv, lock_for, make_wheel, simple_index, wheel_sha
from .support import (
    WAIT_SECONDS,
    alive,
    answer,
    assert_command_process_gone,
    assert_no_build_process,
    builder_in,
    freeze_clock,
    limit_passing_once_run,
    load,
    partial_folders,
    request,
    solve,
    starter_building,
    starter_in,
)

BUILD_IN_PROCESS = FIXTURES / "build_in_process.py"


NOISE = "START-MARKER\n" + "z" * 10000 + "\n" + "LONG-" + "y" * 1000 + "\nEND-MARKER\n"
"""What the stand-in for `uv` writes to standard error: 11 KB, so the tail of 4 KiB cuts the start away."""


OUTPUT_LABEL = "the build output ended with:\n"


HOLDER = (
    "import fcntl, os, sys\n"
    "fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT)\n"
    "fcntl.flock(fd, fcntl.LOCK_EX)\n"
    "print('locked', flush=True)\n"
    "sys.stdin.read()\n"
)
"""Holds the flock of a build lock until its standard input ends: another server building the key."""


def build_output_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """The host log's records of a build's output, each with its byte count as a field of its own."""
    return [record for record in caplog.records if "build_output_bytes" in record.__dict__]


def test_build_two_providers_with_conflicting_pins_answer_in_one_session_with_their_own_versions(
    tmp_path: Path, wheels: Path
) -> None:
    make_wheel(wheels, "synthpkg", "2.0")
    simple_index(wheels, tmp_path / "index")  # the index lists it too
    builder = builder_in(tmp_path)
    first = builder.build(request("synthpkg==1.0"))
    second = builder.build(request("synthpkg==2.0"))
    assert first.key != second.key
    managed = []
    try:
        for name, built in (("first", first), ("second", second)):
            declared = load(tmp_path, name)
            managed.append(ManagedProvider(declared, starter_in(built.path, declared, tmp_path)))
        leases = [provider.lease() for provider in managed]
        outputs = []
        for lease in leases:
            outcome = solve(lease, tmp_path)
            assert outcome.result is not None
            outputs.append(outcome.result["output"])
    finally:
        for provider in managed:
            provider.close()
    assert [output["version"] for output in outputs] == ["1.0", "2.0"]
    assert [Path(output["prefix"]).resolve() for output in outputs] == [
        first.path.resolve(),
        second.path.resolve(),
    ]


def test_build_two_providers_with_equal_keys_cause_exactly_one_build(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    fake_uv.set(FAKE_UV_SLOW="venv", FAKE_UV_SLOW_SECONDS="1")
    builder = builder_in(tmp_path, fake_uv.path)
    declarations = [request("synthpkg==1.0", provider="one"), request("synthpkg>=1.0", provider="two")]
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(builder.build, declarations))
    assert results[0].key == results[1].key
    assert sorted(result.built for result in results) == [False, True]
    assert results[0].path == results[1].path == environments_folder(builder.cache) / results[0].key.digest
    assert fake_uv.commands().count("venv") == 1
    assert fake_uv.commands().count("pip sync") == 1


def build_process(
    tmp_path: Path, uv: Path, number: int, wanted: BuildRequest, go: Path
) -> subprocess.Popen[str]:
    config = {
        "uv": str(uv),
        "cache": str(tmp_path / "cache"),
        "request": {
            "provider": wanted.provider,
            "requires_python": wanted.requires_python,
            "dependencies": list(wanted.dependencies),
            "lock": wanted.lock,
        },
        "ready": str(tmp_path / f"ready-{number}"),
        "go": str(go),
    }
    return subprocess.Popen(
        [sys.executable, str(BUILD_IN_PROCESS), json.dumps(config)],
        stdout=subprocess.PIPE,
        text=True,
    )


def test_build_two_concurrent_builders_of_one_key_in_two_processes_build_once(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    fake_uv.set(FAKE_UV_SLOW="venv", FAKE_UV_SLOW_SECONDS="1")
    go = tmp_path / "go"
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"))
    children = [build_process(tmp_path, fake_uv.path, number, wanted, go) for number in (1, 2)]
    try:
        assert wait_until(lambda: all((tmp_path / f"ready-{n}").exists() for n in (1, 2)), 30.0)
        go.touch()
        results = [json.loads(child.communicate(timeout=WAIT_SECONDS)[0]) for child in children]
    finally:
        for child in children:
            child.kill()
    assert results[0]["key"] == results[1]["key"]
    assert sorted(result["built"] for result in results) == [False, True]
    assert fake_uv.commands().count("venv") == 1


def held_at_pip_sync(tmp_path: Path, wheels: Path, fake_uv: FakeUv) -> tuple[BuildRequest, Path]:
    """The request of a locked `synthpkg`, and the file whose existence lets a `build_process` start; `uv pip sync` holds."""
    fake_uv.set(FAKE_UV_HOLD="pip sync")
    go = tmp_path / "go"
    go.touch()
    return request("synthpkg", lock=lock_for(wheels, "1.0")), go


def build_failing_with_output_logged(
    builder: EnvironmentBuilder, wanted: BuildRequest, caplog: pytest.LogCaptureFixture, **options: Any
) -> EnvironmentBuildFailure:
    """The failure of a build that ends in `NOISE`, with the host's warning records of its output captured."""
    with (
        caplog.at_level(logging.WARNING, logger="benchhand.providers"),
        pytest.raises(EnvironmentBuildFailure) as raised,
    ):
        builder.build(wanted, **options)
    return raised.value


def assert_noise_cut_and_logged(
    failure: EnvironmentBuildFailure, lines: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    """The tail of `NOISE` ends the message and the log, and the progress lines are cut at 512 bytes from their start."""
    assert failure.message.split(OUTPUT_LABEL, 1)[1] == NOISE[-4096:]
    assert "LONG-" + "y" * 507 in lines
    assert max(len(line.encode()) for line in lines) == 512
    records = build_output_records(caplog)
    assert [record.__dict__["build_output_bytes"] for record in records] == [4096]
    assert records[0].getMessage().endswith(NOISE[-4096:])


def test_build_a_killed_builds_partial_folder_is_removed_on_the_next_build(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    wanted, go = held_at_pip_sync(tmp_path, wheels, fake_uv)
    child = build_process(tmp_path, fake_uv.path, 1, wanted, go)
    builder = builder_in(tmp_path, fake_uv.path)
    try:
        assert wait_until(lambda: "pip sync" in fake_uv.commands(), 30.0)
        child.send_signal(signal.SIGKILL)
        child.wait(WAIT_SECONDS)
    finally:
        child.kill()
    leftovers = partial_folders(builder)
    assert len(leftovers) == 1
    assert_no_build_process(fake_uv)
    fake_uv.set(FAKE_UV_HOLD="")
    built = builder.build(wanted)
    assert built.built
    assert partial_folders(builder) == []
    assert not leftovers[0].exists()
    assert locate_environment(built.key, (), cache=builder.cache).found is not None


def test_build_a_deleted_locked_environment_rebuilds_to_the_same_resolved_set_and_the_same_answer(
    tmp_path: Path, wheels: Path
) -> None:
    builder = builder_in(tmp_path)
    locked = request("synthpkg", lock=lock_for(wheels, "1.0"))
    first = builder.build(locked)
    before = answer(first, tmp_path, "before")
    shutil.rmtree(first.path)
    make_wheel(wheels, "synthpkg", "2.0")  # a newer wheel is there, and the lock still says 1.0
    second = builder.build(locked)
    assert second.built
    assert (second.key, second.path) == (first.key, first.path)
    assert second.changed_from is None
    assert answer(second, tmp_path, "after") == before
    assert before["version"] == "1.0"


def test_resolve_the_interpreter_probe_runs_no_site_hook_of_the_interpreter_it_probes(
    tmp_path: Path, wheels: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An ordinary virtual environment whose site-packages holds a .pth startup hook: a probe that ran site would run
    # the hook, which here writes a file outside the cache (FR-039; bead bhn-oc3v9).
    venv = tmp_path / "venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True)
    python = venv / "bin" / "python"
    purelib = subprocess.run(
        [str(python), "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    ran = tmp_path / "hook-ran"
    Path(purelib, "startup-hook.pth").write_text(f"import pathlib; pathlib.Path({str(ran)!r}).touch()\n")
    subprocess.run([str(python), "-c", "pass"], check=True)
    assert ran.exists()  # the hook runs at an ordinary start of this interpreter
    ran.unlink()
    builder = builder_in(tmp_path)
    monkeypatch.setattr(builder, "_interpreter", lambda *_, **__: str(python))
    resolved = builder.resolve(request("synthpkg", lock=lock_for(wheels, "1.0")))
    assert len(resolved.key.digest) == 64  # the probe answered
    assert not ran.exists()


def test_resolve_the_interpreter_probe_runs_no_startup_import_from_pythonpath_and_writes_no_bytecode(
    tmp_path: Path, wheels: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A project-local PYTHONPATH with an ordinary sitecustomize: a probe that imported it would run it and give it a
    # __pycache__ outside the cache before any later check (FR-039; bead bhn-oc3v9).
    startup = tmp_path / "project-site"
    startup.mkdir()
    ran = tmp_path / "sitecustomize-ran"
    (startup / "sitecustomize.py").write_text(
        f"import pathlib, startup_helper\npathlib.Path({str(ran)!r}).touch()\n"
    )
    (startup / "startup_helper.py").write_text("VALUE = 1\n")
    monkeypatch.setenv("PYTHONPATH", str(startup))
    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)
    builder = builder_in(tmp_path)
    resolved = builder.resolve(request("synthpkg", lock=lock_for(wheels, "1.0")))
    assert len(resolved.key.digest) == 64  # the probe answered
    assert not ran.exists()
    assert sorted(path.name for path in startup.iterdir()) == ["sitecustomize.py", "startup_helper.py"]


def test_build_an_unlocked_provider_whose_find_links_gain_a_newer_wheel_rebuilds_to_a_new_key_the_host_reports(
    tmp_path: Path, wheels: Path, caplog: pytest.LogCaptureFixture
) -> None:
    builder = builder_in(tmp_path)
    unlocked = request("synthpkg")
    first = builder.build(unlocked)
    assert answer(first, tmp_path, "before")["version"] == "1.0"
    make_wheel(wheels, "synthpkg", "2.0")
    simple_index(wheels, tmp_path / "index")  # the index lists it too
    with caplog.at_level(logging.WARNING, logger="benchhand.providers"):
        second = builder.build(unlocked)
    assert second.key != first.key
    assert second.built
    assert second.changed_from == first.key
    assert f"changed from {first.key} to {second.key}" in caplog.text
    assert answer(second, tmp_path, "after")["version"] == "2.0"
    assert first.path.is_dir()


def test_build_an_unlocked_provider_that_resolves_the_same_set_keeps_its_key_and_builds_nothing(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    builder = builder_in(tmp_path, fake_uv.path)
    first = builder.build(request("synthpkg"))
    second = builder.build(request("synthpkg"))
    assert (second.key, second.built, second.changed_from) == (first.key, False, None)
    assert fake_uv.commands().count("venv") == 1


def test_build_a_locked_pin_on_no_index_installs_from_the_wheelhouse_and_fails_without_it(
    tmp_path: Path, wheels: Path
) -> None:
    """An installed candidate's lock pins its own wheels, which no index has; the wheelhouse, the downloaded
    folder, is where the sync finds them by their sha256 (``BENCHHAND_WHEELHOUSE``)."""
    house = tmp_path / "bh-rc1"
    house.mkdir()
    make_wheel(house, "synthpkg", "3.0")
    lock = f"--index-url https://index.test/simple\nsynthpkg==3.0 \\\n    --hash=sha256:{wheel_sha(house, '3.0')}\n"
    without = builder_in(tmp_path)
    with pytest.raises(EnvironmentBuildFailure, match="uv pip ended with status"):
        without.build(request("synthpkg", lock=lock))
    built = builder_in(tmp_path, wheelhouse=house).build(request("synthpkg", lock=lock))
    key = without.resolve(request("synthpkg", lock=lock)).key
    assert built.key == key  # the folder isn't part of the key
    assert answer(built, tmp_path, "from-house")["version"] == "3.0"


def test_build_without_an_installed_matching_python_installs_it_with_uv_then_finds_it(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    """``uv python find`` never downloads, so with no matching CPython the builder runs ``uv python install`` with
    the spec, under the Python install lock and with no ``python3.x`` put in the user's ``bin``, then finds again."""
    mark = tmp_path / "managed-python"
    fake_uv.set(FAKE_UV_PYTHON_MARK=str(mark))
    builder = builder_in(tmp_path, fake_uv.path)
    resolved = builder.resolve(request("synthpkg", lock=lock_for(wheels, "1.0")), install_python=True)
    assert fake_uv.commands() == ["python find", "python find", "python install", "python find"]
    assert Path(resolved.interpreter).is_file()
    assert mark.exists()
    installs = [
        each["arguments"] for each in fake_uv.arguments() if each["arguments"][:2] == ["python", "install"]
    ]
    assert installs == [["python", "install", "--no-bin", ">=3.12,<3.15"]]
    assert (environments_folder(builder.cache) / PYTHON_INSTALL_LOCK).is_file()


@pytest.mark.parametrize(
    ("settings", "said"),
    [
        ({"UV_PYTHON_DOWNLOADS": "never"}, "Python downloads are not allowed"),
        ({"UV_PYTHON_DOWNLOADS": "automatic", "UV_OFFLINE": "1"}, "Network connectivity is disabled"),
    ],
    ids=["downloads never", "offline"],
)
def test_build_whose_uv_may_not_download_python_fails_naming_the_install_command_with_uvs_reason(
    tmp_path: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch, settings: dict[str, str], said: str
) -> None:
    """Real uv, with only its managed Pythons and none installed: the install keeps uv's own download settings, so
    it is refused, and the build fails with the finding that names ``uv python install`` and ends with uv's
    reason. It runs no other tool and leaves no folder."""
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)  # `uv run` sets it, and uv would find its Python
    monkeypatch.setenv("UV_PYTHON_PREFERENCE", "only-managed")
    monkeypatch.setenv("UV_PYTHON_INSTALL_DIR", str(tmp_path / "no-pythons"))
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    builder = builder_in(tmp_path, fake_uv.path)
    with pytest.raises(EnvironmentBuildFailure) as failed:
        builder.build(request("synthpkg"))
    assert (failed.value.diagnostic, failed.value.code, failed.value.state) == (
        "provider-environment-failed",
        "infra.provider.environment_failed",
        "finished",
    )
    message, output = failed.value.message.split(f"\n{OUTPUT_LABEL}", 1)
    assert message == (
        "no supported CPython (3.12 to 3.14) satisfies '>=3.12,<3.15' and uv couldn't install one: "
        "run `uv python install '>=3.12,<3.15'`, "
        "then start the provider again"
    )
    assert said in output
    assert fake_uv.commands() == ["python find", "python find", "python install"]
    assert partial_folders(builder) == []


def test_build_that_waits_for_another_python_install_finds_its_python_and_installs_none(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    """Another server holds the Python install lock and installs the CPython meanwhile: the build waits for the
    lock, finds the CPython once it has it, and runs no install of its own."""
    mark = tmp_path / "managed-python"
    fake_uv.set(FAKE_UV_PYTHON_MARK=str(mark))
    builder = builder_in(tmp_path, fake_uv.path)
    envs = environments_folder(builder.cache)
    envs.mkdir(parents=True)
    holder = subprocess.Popen(
        [sys.executable, "-c", HOLDER, str(envs / PYTHON_INSTALL_LOCK)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None
        assert holder.stdout.readline().strip() == "locked"
        with ThreadPoolExecutor(1) as pool:
            resolving = pool.submit(
                builder.resolve, request("synthpkg", lock=lock_for(wheels, "1.0")), install_python=True
            )
            # the first find has missed (the fake logs a find before it checks the mark), so the build goes on to
            # wait for the lock; only now does the other server's install finish
            assert wait_until(lambda: mark.with_name(mark.name + ".missed").exists(), WAIT_SECONDS)
            mark.write_text("installed\n", encoding="utf-8")
            assert holder.stdin is not None
            holder.stdin.close()
            resolved = resolving.result(WAIT_SECONDS)
    finally:
        if holder.stdin is not None and not holder.stdin.closed:
            holder.stdin.close()
        holder.wait(WAIT_SECONDS)
    assert fake_uv.commands() == ["python find", "python find"]
    assert Path(resolved.interpreter).is_file()


@dataclass
class ScriptedTools:
    """A fake monotonic clock and the build tools it times: each tool, in order, takes its seconds on the clock and
    ends with its status and output, or is stopped as the runner stops it when the deadline passes during it. A
    sleep (a lock wait's poll) moves the clock too, and ``release`` runs once the waits reach ``release_after``."""

    uv: str
    steps: list[tuple[str, float, int, bytes]]
    now: float = 1000.0
    ran: list[str] = field(default_factory=list)
    slept: float = 0.0
    release_after: float | None = None
    release: Callable[[], None] | None = None

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        self.slept += seconds
        if self.release is not None and self.release_after is not None and self.slept >= self.release_after:
            self.release()
            self.release = None

    def run_tool(self, command: list[str], *, bounds: Bounds, **_options: Any) -> tuple[int, bytes]:
        name = " ".join(command[1:3]) if command[0] == self.uv else "probe"
        if (
            name == "python list"
        ):  # the supported-range check's version list: none, so uv decides; it takes no time
            return 0, b"[]"
        self.ran.append(name)
        assert self.steps, f"ran {name} after the resolution's tools"
        expected, seconds, code, output = self.steps.pop(0)
        assert name == expected, f"ran {name}, expected {expected}"
        self.now += seconds
        if self.now >= bounds.due:
            raise ToolStopped("the build passed its time limit", b"")
        return code, output


def scripted(
    monkeypatch: pytest.MonkeyPatch, builder: EnvironmentBuilder, find: float, install: float
) -> ScriptedTools:
    """The tools of a resolution on a host with no matching CPython: a ``find`` of ``find`` seconds that finds none,
    one under the install lock that finds none at once, an install of ``install`` seconds, a ``find`` that finds
    this interpreter and its probe."""
    tools = ScriptedTools(
        builder.uv,
        [
            ("python find", find, 2, b""),
            ("python find", 0.0, 2, b""),
            ("python install", install, 0, b""),
            ("python find", 0.0, 0, f"{sys.executable}\n".encode()),
            ("probe", 0.0, 0, b"3.12.1 linux-x86_64\n"),
        ],
    )
    monkeypatch.setattr(builder_module, "time", tools)
    monkeypatch.setattr(runner_module, "time", tools)  # the deadline checks between tools read the same clock
    monkeypatch.setattr(builder_module, "run_tool", tools.run_tool)
    return tools


SCRIPTED_LOCK = f"synthpkg==1.0 \\\n    --hash=sha256:{'1' * 64}\n"


def test_build_whose_find_and_install_together_pass_the_time_limit_stops_and_publishes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The find, the install and the second find share one deadline when the install lock is free at once: a find of
    8 s and an install of 4 s under a limit of 10 s stop the build, though each alone is within it."""
    builder = builder_in(tmp_path, "/scripted/uv", build_timeout_s=10.0, lock_wait_s=30.0)
    tools = scripted(monkeypatch, builder, find=8.0, install=4.0)
    with pytest.raises(EnvironmentBuildFailure) as failed:
        builder.build(request("synthpkg", lock=SCRIPTED_LOCK))
    assert (failed.value.code, failed.value.state) == ("infra.provider.environment_failed", "stopped")
    assert failed.value.message.startswith("the build passed its time limit while `uv python install")
    assert tools.ran == ["python find", "python find", "python install"]
    assert [path.name for path in environments_folder(builder.cache).iterdir() if path.is_dir()] == []


def test_build_whose_only_extra_time_is_the_wait_for_the_install_lock_resolves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The wait for the install lock is left out of the time limit: a find of 5 s, a wait of 4 s and an install of
    3 s under a limit of 10 s resolve, though 12 s pass on the clock."""
    builder = builder_in(tmp_path, "/scripted/uv", build_timeout_s=10.0, lock_wait_s=30.0)
    envs = environments_folder(builder.cache)
    envs.mkdir(parents=True)
    holder = os.open(envs / PYTHON_INSTALL_LOCK, os.O_RDWR | os.O_CREAT)
    fcntl.flock(holder, fcntl.LOCK_EX)  # another open file description: the builder's own flock waits for it
    tools = scripted(monkeypatch, builder, find=5.0, install=3.0)
    tools.release_after, tools.release = 4.0, lambda: os.close(holder)
    try:
        resolved = builder.resolve(request("synthpkg", lock=SCRIPTED_LOCK), install_python=True)
    finally:
        if tools.release is not None:
            os.close(holder)
    assert tools.slept >= 4.0
    assert tools.ran == ["python find", "python find", "python install", "python find", "probe"]
    assert resolved.interpreter == sys.executable


def test_build_whose_python_install_passes_the_time_limit_names_the_install_and_stops(
    tmp_path: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An install the time limit stops is a stopped build whose message names ``uv python install``, with the end of
    uv's output cut at the tail's limit; it leaves no process. The limit passes on the clock once the install has
    written its last line, so the listings and finds before it, which take as long as a loaded host makes them,
    can't be the step it stops."""
    fake_uv.set(
        FAKE_UV_PYTHON_MARK=str(tmp_path / "managed-python"),
        FAKE_UV_NOISE="python install",
        FAKE_UV_HOLD="python install",
    )
    builder = builder_in(tmp_path, fake_uv.path)
    clock = freeze_clock(monkeypatch)  # the builder's deadline and the runner's check read this one clock

    def written(line: str) -> None:
        if line == "END-MARKER":  # the tail holds the line before the callback gets it
            clock.pass_limit(builder.build_timeout_s)

    with pytest.raises(EnvironmentBuildFailure) as failed:
        builder.build(request("synthpkg"), progress=written)
    message, output = failed.value.message.split(f"\n{OUTPUT_LABEL}", 1)
    assert (failed.value.code, failed.value.state) == ("infra.provider.environment_failed", "stopped")
    assert message == "the build passed its time limit while `uv python install --no-bin '>=3.12,<3.15'` ran"
    assert output.rstrip("\n").endswith("END-MARKER")
    assert "START-MARKER" not in output
    assert len(output.encode()) <= builder.tail_bytes
    assert fake_uv.commands() == ["python find", "python find", "python install"]
    assert_no_build_process(fake_uv)


@pytest.mark.usefixtures("process_allowed")
def test_build_whose_uv_is_gone_fails_naming_how_to_get_uv(tmp_path: Path) -> None:
    """The uv found at the server's start was removed since: the build fails with a finding that says so and whose
    fix names how to get uv, never a bare can't-run."""
    gone = tmp_path / "bin" / "uv"
    builder = builder_in(tmp_path, gone)
    with pytest.raises(EnvironmentBuildFailure) as failed:
        builder.build(request("synthpkg"))
    assert (failed.value.code, failed.value.state, failed.value.message, failed.value.fix) == (
        "infra.provider.environment_failed",
        "finished",
        f"this host's uv at {gone} can't be run (No such file or directory), so the build can't start",
        "Install uv with its official installer or your system's package manager, then start the provider again.",
    )


def test_build_a_failing_build_gives_environment_failed_with_a_short_tail_unknown_hooks_and_leaves_others_alone(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    make_wheel(wheels, "synthpkg", "2.0")
    simple_index(wheels, tmp_path / "index")  # the index lists it too
    builder = builder_in(tmp_path, fake_uv.path)
    root = tmp_path / "project"
    root.mkdir()
    healthy, failing = (
        request("synthpkg==2.0", provider="healthy"),
        request("synthpkg==1.0", provider="failing"),
    )
    managed = []
    try:
        for wanted in (healthy, failing):
            declared = load(tmp_path, wanted.provider)
            managed.append(ManagedProvider(declared, starter_building(builder, wanted, declared, root)))
        assert solve(managed[0].lease(), root).coverage == "pass"  # its environment is built
        fake_uv.set(FAKE_UV_FAIL="pip sync")
        failed = solve(managed[1].lease(), root)
        again = solve(managed[0].lease(), root)
    finally:
        for provider in managed:
            provider.close()
    assert failed.coverage == "unknown"
    assert failed.reason
    assert failed.failure is not None
    assert (failed.failure.diagnostic, failed.failure.code) == (
        "provider-environment-failed",
        "infra.provider.environment_failed",
    )
    message = failure_finding(failed.failure, "failing", "solver", "solve").message
    tail = message.split(OUTPUT_LABEL, 1)[1]
    assert tail == NOISE[-4096:]
    assert len(tail.encode()) == 4096
    assert "START-MARKER" not in message
    assert partial_folders(builder) == []
    assert again.coverage == "pass"
    assert again.result is not None
    assert again.result["output"]["version"] == "2.0"


def test_build_a_build_held_past_its_time_limit_fails_leaves_no_partial_folder_or_process_and_stops(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The limit passes on the clock once the sync has published its pid, so only the sync can be the tool it stops.
    The fake holds the sync for a minute and it never ends by itself: the runner stopped that very pid, not the
    publication check after the tool."""
    fake_uv.set(FAKE_UV_HOLD="pip sync")
    builder = builder_in(tmp_path, fake_uv.path)
    clock = freeze_clock(monkeypatch)
    with (
        limit_passing_once_run(clock, fake_uv, "pip sync", builder.build_timeout_s),
        pytest.raises(EnvironmentBuildFailure) as raised,
    ):
        builder.build(request("synthpkg", lock=lock_for(wheels, "1.0")))
    failure = raised.value
    assert (failure.diagnostic, failure.state) == ("provider-environment-failed", "stopped")
    assert "time limit" in failure.message
    assert partial_folders(builder) == []
    assert [path.name for path in environments_folder(builder.cache).iterdir() if path.is_dir()] == []
    assert_command_process_gone(fake_uv, "pip sync")
    assert_no_build_process(fake_uv)


def test_build_the_time_limit_passes_only_once_the_held_tool_has_published_its_pid(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sync has its name in the log but is gated before its pid and readiness: the clock stands and the build
    runs on. Released, the sync publishes, the limit passes, and the build stops that pid."""
    release = tmp_path / "release"
    fake_uv.set(FAKE_UV_HOLD="pip sync", FAKE_UV_GATE="pip sync", FAKE_UV_RELEASE=str(release))
    builder = builder_in(tmp_path, fake_uv.path)
    clock = freeze_clock(monkeypatch)
    start = clock.now
    outcome: list[BaseException | None] = []

    def build() -> None:
        try:
            builder.build(request("synthpkg", lock=lock_for(wheels, "1.0")))
        except EnvironmentBuildFailure as failure:
            outcome.append(failure)

    worker = threading.Thread(target=build, daemon=True, name="gated-build")
    with limit_passing_once_run(clock, fake_uv, "pip sync", builder.build_timeout_s):
        worker.start()
        assert wait_until(lambda: "pip sync" in fake_uv.commands(), WAIT_SECONDS)
        # the old trigger, the name in the log, moved the clock within a few polls of this point
        assert not wait_until(lambda: clock.now != start, 0.5)
        assert (worker.is_alive(), fake_uv.ready_pids("pip sync"), outcome) == (True, [], [])
        release.write_text("go\n", encoding="utf-8")
        worker.join(WAIT_SECONDS)
    assert not worker.is_alive()
    assert len(outcome) == 1
    assert isinstance(outcome[0], EnvironmentBuildFailure)
    assert (outcome[0].state, "time limit" in outcome[0].message) == ("stopped", True)
    assert clock.now > start
    assert_command_process_gone(fake_uv, "pip sync")
    assert partial_folders(builder) == []


def test_build_a_lock_held_by_another_process_past_the_wait_limit_fails_builds_nothing_and_stops(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    builder = builder_in(tmp_path, fake_uv.path, lock_wait_s=1.0)
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"))
    built = builder.build(wanted)
    shutil.rmtree(built.path)
    commands = fake_uv.commands()
    holder = subprocess.Popen(
        [sys.executable, "-c", HOLDER, str(environments_folder(builder.cache) / f"{built.key}.lock")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None
        assert holder.stdout.readline().strip() == "locked"
        with pytest.raises(EnvironmentBuildFailure) as raised:
            builder.build(wanted)
        assert (raised.value.diagnostic, raised.value.state) == ("provider-environment-failed", "stopped")
        assert "held its lock" in raised.value.message
        assert partial_folders(builder) == []
        assert fake_uv.commands()[len(commands) :].count("venv") == 0
        assert not built.path.exists()
    finally:
        assert holder.stdin is not None
        holder.stdin.close()
        holder.wait(WAIT_SECONDS)
    assert builder.build(wanted).built  # the key is free again


def test_build_failure_output_reaches_the_finding_the_progress_line_and_the_host_log_as_written_and_cut(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, caplog: pytest.LogCaptureFixture
) -> None:
    fake_uv.set(FAKE_UV_FAIL="venv")
    lines: list[str] = []
    builder = builder_in(tmp_path, fake_uv.path)
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"))
    failure = build_failing_with_output_logged(builder, wanted, caplog, progress=lines.append)
    assert failure.state == "finished"
    assert "END-MARKER" in lines
    assert "z" * 512 in lines
    assert_noise_cut_and_logged(failure, lines, caplog)


def test_build_cancellation_stops_the_build_and_its_output_reaches_each_sink_as_written_and_cut(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, caplog: pytest.LogCaptureFixture
) -> None:
    fake_uv.set(FAKE_UV_NOISE="venv", FAKE_UV_HOLD="venv")
    cancel = threading.Event()
    lines: list[str] = []

    def watch(line: str) -> None:
        lines.append(line)
        if line == "END-MARKER":
            cancel.set()

    builder = builder_in(tmp_path, fake_uv.path)
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"))
    failure = build_failing_with_output_logged(builder, wanted, caplog, progress=watch, cancel=cancel)
    assert failure.state == "stopped"
    assert "cancelled" in failure.message
    assert_noise_cut_and_logged(failure, lines, caplog)
    assert partial_folders(builder) == []
    assert_no_build_process(fake_uv)


def supervisor_of(pid: int) -> int:
    """The supervisor (`jobs/supervisor.py`) that runs the process `pid`: its parent."""
    parent = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True, check=True)
    return int(parent.stdout)


def test_build_a_queued_waiter_does_not_sweep_a_partial_while_the_killed_builders_uv_still_runs(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    wanted, go = held_at_pip_sync(tmp_path, wheels, fake_uv)
    builder = builder_in(tmp_path, fake_uv.path)
    children: list[subprocess.Popen[str]] = [build_process(tmp_path, fake_uv.path, 1, wanted, go)]
    supervisor = None
    try:
        assert wait_until(lambda: "pip sync" in fake_uv.commands(), 30.0)
        fake_uv.set(FAKE_UV_HOLD="")  # the waiter's own build runs to its end
        children.append(build_process(tmp_path, fake_uv.path, 2, wanted, go))
        assert wait_until(lambda: fake_uv.commands().count("python find") == 2, 30.0)
        # the waiter polls the lock: its polls leave no trace to wait for, so a few of them are given time
        time.sleep(0.5)
        syncing = fake_uv.processes()[2]  # python find, venv, pip sync
        supervisor = supervisor_of(syncing)
        os.kill(supervisor, signal.SIGSTOP)  # its owner dies while the supervisor hasn't yet ended the group
        children[0].send_signal(signal.SIGKILL)
        children[0].wait(WAIT_SECONDS)
        time.sleep(1.5)  # a quiet period: a waiter that wrongly sweeps the partial folder would have by now
        assert alive(syncing)
        assert len(partial_folders(builder)) == 1
        assert fake_uv.commands().count("venv") == 1
        assert children[1].poll() is None
        os.kill(supervisor, signal.SIGCONT)
        result = json.loads(children[1].communicate(timeout=WAIT_SECONDS)[0])
    finally:
        if supervisor is not None:
            with suppress(ProcessLookupError):
                os.kill(supervisor, signal.SIGCONT)
        for child in children:
            child.kill()
    assert result["built"] is True
    assert partial_folders(builder) == []
    assert not alive(syncing)


def test_build_a_reader_that_fails_to_start_ends_the_tools_group_and_removes_the_partial_folder(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_uv.set(FAKE_UV_HOLD="venv")
    start = threading.Thread.start
    started: list[threading.Thread] = []

    def failing_start(thread: threading.Thread) -> None:
        if thread.name == "build-output":
            started.append(thread)
            if (
                len(started) == 9
            ):  # the two lists, python find and the probe have two readers each: the venv's first
                assert wait_until(lambda: len(fake_uv.processes()) >= 2, 30.0)
                raise RuntimeError("can't start new thread")
        start(thread)

    monkeypatch.setattr(threading.Thread, "start", failing_start)
    builder = builder_in(tmp_path, fake_uv.path)
    with pytest.raises(EnvironmentBuildFailure) as raised:
        builder.build(request("synthpkg", lock=lock_for(wheels, "1.0")))
    assert raised.value.state == "finished"
    assert "reader" in raised.value.message
    assert partial_folders(builder) == []
    assert_no_build_process(fake_uv)


def test_build_a_console_script_of_the_environment_runs_from_its_published_folder(
    tmp_path: Path, wheels: Path
) -> None:
    built = builder_in(tmp_path).build(request("synthpkg"))
    ran = subprocess.run(
        [str(built.path / "bin" / "synth-tool")],
        capture_output=True,
        text=True,
        timeout=WAIT_SECONDS,
        check=False,
    )
    assert (ran.returncode, ran.stdout.strip()) == (0, "synthpkg 1.0"), ran.stderr


def test_build_a_cancel_that_arrives_after_the_resolution_never_returns_a_finished_folder(
    tmp_path: Path, wheels: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    builder = builder_in(tmp_path)
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"))
    assert builder.build(wanted).built
    cancel = threading.Event()
    resolve = EnvironmentBuilder._resolve

    def resolve_then_cancel(*arguments: Any, **options: Any) -> Any:
        plan = resolve(*arguments, **options)
        cancel.set()
        return plan

    monkeypatch.setattr(EnvironmentBuilder, "_resolve", resolve_then_cancel)
    with pytest.raises(EnvironmentBuildFailure) as raised:
        builder.build(wanted, cancel=cancel)
    assert raised.value.state == "stopped"
    assert "cancelled" in raised.value.message


@pytest.mark.parametrize("bound", ["cancel", "time limit"])
def test_build_a_sync_that_ends_after_a_bound_passed_does_not_publish(
    tmp_path: Path, wheels: Path, monkeypatch: pytest.MonkeyPatch, bound: str
) -> None:
    cancel = threading.Event()
    builder = builder_in(tmp_path)
    clock = freeze_clock(monkeypatch)
    write_marker_of_the_build = builder_module.write_marker

    def late_marker(folder: Path, key: EnvironmentKey) -> None:
        if bound == "cancel":
            cancel.set()
        else:
            clock.pass_limit(builder.build_timeout_s)
        write_marker_of_the_build(folder, key)

    monkeypatch.setattr(builder_module, "write_marker", late_marker)
    with pytest.raises(EnvironmentBuildFailure) as raised:
        builder.build(request("synthpkg", lock=lock_for(wheels, "1.0")), cancel=cancel)
    assert raised.value.state == "stopped"
    assert bound in raised.value.message or bound == "cancel" and "cancelled" in raised.value.message
    assert partial_folders(builder) == []
    assert [path for path in environments_folder(builder.cache).iterdir() if path.is_dir()] == []


def test_build_a_tail_longer_than_4_kib_is_cut_to_4_kib(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    fake_uv.set(FAKE_UV_FAIL="venv")
    builder = builder_in(tmp_path, fake_uv.path, tail_bytes=1_000_000)
    with pytest.raises(EnvironmentBuildFailure) as raised:
        builder.build(request("synthpkg", lock=lock_for(wheels, "1.0")))
    assert raised.value.message.split(OUTPUT_LABEL, 1)[1] == NOISE[-4096:]
    assert (
        len(EnvironmentBuildFailure("x", state="finished", output=NOISE.encode(), tail_bytes=10**6).message)
        < 4400
    )


@pytest.mark.usefixtures("wheels")  # lets the test start a process
def test_build_tool_a_stopped_tools_output_is_taken_after_its_readers_have_drained_it(tmp_path: Path) -> None:
    script = (
        "import sys, time\n"
        "sys.stderr.write('first\\n'); sys.stderr.flush()\n"
        "time.sleep(0.3)\n"
        "sys.stderr.write('second\\n'); sys.stderr.flush()\n"
        "time.sleep(60)\n"
    )

    def stall(line: str) -> None:
        if line == "first":
            # a deliberate stall: the time limit passes and the group is killed while `second` waits unread
            time.sleep(3.0)

    bounds = Bounds(time.monotonic() + 2.0, threading.Event())
    with pytest.raises(ToolStopped) as stopped:
        run_tool([sys.executable, "-c", script], cwd=tmp_path, bounds=bounds, tail_bytes=4096, progress=stall)
    assert stopped.value.output == b"first\nsecond\n"


# Holds the tool's output from a session of its own, so the kill of the tool's group leaves it running, and ends once
# the supervisor has been reaped, when the kill has returned: argv is the supervisor's pid, the file it creates once
# it runs, and the file it creates just before it ends.
OUTPUT_HOLDER = """
import os, sys, time
open(sys.argv[2] + ".tmp", "w").close()
os.replace(sys.argv[2] + ".tmp", sys.argv[2])
while True:
    try:
        os.kill(int(sys.argv[1]), 0)
    except ProcessLookupError:
        break
    time.sleep(0.01)
open(sys.argv[3], "w").close()
"""


def _run_tool_whose_reader_fails_to_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Run a tool whose output a killed process may still hold, with its readers unable to start: the file that
    process creates once it has let go of the output."""
    running_file, ended = tmp_path / "holder-runs", tmp_path / "holder-ended"
    tool = (
        "import os, subprocess, sys, time\n"
        "subprocess.Popen([sys.executable, '-c', sys.argv[1], str(os.getppid()), *sys.argv[2:]], "
        "start_new_session=True)\n"
        "time.sleep(600)\n"
    )
    start = threading.Thread.start

    def failing_start(thread: threading.Thread) -> None:
        if thread.name == "build-output":
            assert wait_until(running_file.exists, 30.0)
            raise RuntimeError("can't start new thread")
        start(thread)

    monkeypatch.setattr(threading.Thread, "start", failing_start)
    bounds = Bounds(time.monotonic() + WAIT_SECONDS, threading.Event())
    command = [sys.executable, "-c", tool, OUTPUT_HOLDER, str(running_file), str(ended)]
    with pytest.raises(OSError, match="can't start a reader of the tool's output"):
        run_tool(command, cwd=tmp_path, bounds=bounds, tail_bytes=4096)
    return ended


@pytest.mark.usefixtures("wheels")  # lets the test start a process
def test_build_tool_whose_reader_fails_to_start_returns_only_once_its_output_has_ended(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The kill returns before every holder of the output is gone: a killed process may still finish its last write.
    The end of the output is the end of them all, so the tool's run waits for it, here on the thread that runs it."""
    ended = _run_tool_whose_reader_fails_to_start(tmp_path, monkeypatch)
    assert ended.exists(), "the run returned while a process still held the tool's output"


@pytest.fixture
def descriptors_past_select_limit() -> Iterator[None]:
    """Hold every descriptor below ``FD_SETSIZE`` (1024) open, so the pipes made next are numbered above it, where
    ``select.select`` raises ``ValueError``."""
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    needed = 1024 + 256  # the pipes of the run and its supervisor
    if hard != resource.RLIM_INFINITY and hard < needed:
        pytest.skip(f"the hard descriptor limit ({hard}) is below {needed}")
    resource.setrlimit(resource.RLIMIT_NOFILE, (max(soft, needed), hard))
    held: list[int] = []
    try:
        with open(os.devnull, "rb") as null:
            while (descriptor := os.dup(null.fileno())) < 1024:
                held.append(descriptor)
            held.append(descriptor)
        yield
    finally:
        for descriptor in held:
            os.close(descriptor)
        resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))


@pytest.mark.usefixtures("wheels", "descriptors_past_select_limit")
def test_build_tool_output_numbered_past_the_select_limit_is_still_read_to_its_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A descriptor at or above ``FD_SETSIZE`` isn't taken for a closed pipe: the run still waits for its end."""
    ended = _run_tool_whose_reader_fails_to_start(tmp_path, monkeypatch)
    assert ended.exists(), "the run returned while a process still held the tool's output"


def run_for_progress(tmp_path: Path, script: str) -> tuple[list[str], bytes]:
    """The progress lines and the output of `run_tool` over a Python script that exits 0 and writes to standard error."""
    lines: list[str] = []
    bounds = Bounds(time.monotonic() + WAIT_SECONDS, threading.Event())
    code, output = run_tool(
        [sys.executable, "-c", script], cwd=tmp_path, bounds=bounds, tail_bytes=4096, progress=lines.append
    )
    assert code == 0
    return lines, output


@pytest.mark.usefixtures("wheels")  # lets the test start a process
def test_build_tool_progress_keeps_each_line_as_written_and_the_last_one_without_a_newline(
    tmp_path: Path,
) -> None:
    script = "import sys; sys.stderr.write('  indented  \\n\\ttabbed\\n\\nlast, unterminated')"
    lines, output = run_for_progress(tmp_path, script)
    assert lines == ["  indented  ", "\ttabbed", "last, unterminated"]
    assert output == b"  indented  \n\ttabbed\n\nlast, unterminated"


@pytest.mark.usefixtures("wheels")  # lets the test start a process
def test_build_tool_progress_splits_at_a_carriage_return_as_at_a_newline_and_the_tail_keeps_it(
    tmp_path: Path,
) -> None:
    """A tool's CRLF line ends and its redraws by ``\\r`` give lines the ``WarmState`` contract takes, none with a CR."""
    script = "import sys; sys.stderr.write('one\\r\\ntwo\\rthree\\n\\r\\nlast\\r')"
    lines, output = run_for_progress(tmp_path, script)
    assert lines == ["one", "two", "three", "last"]
    for line in lines:
        WarmState(state=WarmUpValue.running, progress=line)  # the contract refuses a CR or an LF
    assert output == b"one\r\ntwo\rthree\n\r\nlast\r"


def test_build_changed_from_names_only_the_providers_own_earlier_key(tmp_path: Path, wheels: Path) -> None:
    builder = builder_in(tmp_path)
    first = builder.build(request("synthpkg", provider="one"))
    make_wheel(wheels, "synthpkg", "2.0")
    simple_index(wheels, tmp_path / "index")  # the index lists it too
    other = builder.build(request("synthpkg", provider="two"))
    assert other.key != first.key
    assert other.changed_from is None  # provider two never had the first key
    again = builder.build(request("synthpkg", provider="one"))
    assert (again.key, again.changed_from) == (other.key, first.key)


def test_build_changed_from_never_names_the_key_of_a_build_that_failed(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    builder = builder_in(tmp_path, fake_uv.path)
    first = builder.build(request("synthpkg"))
    make_wheel(wheels, "synthpkg", "2.0")
    simple_index(wheels, tmp_path / "index")  # the index lists it too
    fake_uv.set(FAKE_UV_FAIL="pip sync")
    with pytest.raises(EnvironmentBuildFailure):
        builder.build(request("synthpkg"))
    fake_uv.set(FAKE_UV_FAIL="")
    third = builder.build(request("synthpkg"))
    assert third.key != first.key
    assert third.changed_from == first.key


def test_build_gives_each_uv_pip_call_its_one_index_and_no_other_source_of_the_servers_environment(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1581 review, P0: uv took sources from its environment that the key didn't name. The builder's own
    environment names one index; the server's names others, as a stale shell might, and they reach no uv call.
    The compile and the sync of a lock with no index get that index as ``UV_DEFAULT_INDEX``, never on the command
    line, and the sync of a lock that names its own gets none, so uv keeps the lock's; each gets ``--no-config``."""
    index = os.environ["UV_DEFAULT_INDEX"]
    monkeypatch.setenv("UV_NO_INDEX", "1")  # would leave uv no index at all
    monkeypatch.setenv("UV_FIND_LINKS", str(tmp_path / "nothing"))
    monkeypatch.setenv("UV_DEFAULT_INDEX", (tmp_path / "nothing").as_uri())
    builder = builder_in(tmp_path, fake_uv.path, environ={"UV_DEFAULT_INDEX": index, "UV_NO_CONFIG": "1"})
    unlocked = builder.build(request("synthpkg"))
    locked = builder.build(request("synthpkg", provider="locked", lock=lock_for(wheels, "1.0")))
    assert unlocked.key != locked.key
    pip = [each for each in fake_uv.arguments() if each["arguments"][0] == "pip"]
    sources = [
        (
            each["arguments"][1],
            "--no-config" in each["arguments"],
            any(index in argument for argument in each["arguments"]),
            {name: value for name, value in each["uv"].items() if "INDEX" in name or "LINKS" in name},
        )
        for each in pip
    ]
    assert sources == [
        ("compile", True, False, {"UV_DEFAULT_INDEX": index}),
        ("sync", True, False, {"UV_DEFAULT_INDEX": index}),
        ("sync", True, False, {}),
    ]
