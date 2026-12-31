# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Fixtures of the chain wiring test (spec 011, FR-056): three synthetic tools in a registry folder, recording
steps that log every act on a call, and a log of the cut."""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.tool.descriptor_schema import (
    Access,
    ExecutionMode,
    StageGateClass,
    ToolAnnotations,
    ToolDescriptor,
)
from benchhand_core.middleware import (
    CallContext,
    CallState,
    Chain,
    Envelope,
    Surface,
    ToolRegistry,
)
from benchhand_core.middleware.chain import ChainSteps
from benchhand_core.middleware.step import NO_PROVIDER_RAN
from middleware.conftest import write_registry
from middleware.recording import Log, spy_on_cut

from .wheel_support import FIXTURES, FakeUv, make_wheel, simple_index

READ, WRITE, JOB = "synthetic.read", "synthetic.write", "synthetic.job"
TOOLS = (READ, WRITE, JOB)


def descriptor(name: str, access: Access, mode: ExecutionMode) -> ToolDescriptor:
    read = access is Access.read
    return ToolDescriptor(
        name=name,
        title=name,
        description=f"The synthetic tool {name}.",
        access=access,
        stage_gate_class=StageGateClass.none,
        execution_mode=mode,
        phase=2,
        annotations=ToolAnnotations(read_only=read, destructive=False, idempotent=True, open_world=False),
    )


def synthetic_descriptors() -> tuple[ToolDescriptor, ...]:
    return (
        descriptor(READ, Access.read, ExecutionMode.sync),
        descriptor(WRITE, Access.write, ExecutionMode.sync),
        descriptor(JOB, Access.write, ExecutionMode.sync_or_job),
    )


def ok_envelope() -> Envelope:
    return Envelope(
        status=EnvelopeStatus.ok, warm=True, warm_reason=NO_PROVIDER_RAN, findings=[], next_actions=[]
    )


def context(surface: Surface = Surface.mcp) -> CallContext:
    return CallContext(
        project_root=None, session_id="session", call_id="call", benchhand_version="0.0.0", surface=surface
    )


@pytest.fixture
def log() -> Log:
    return Log()


@pytest.fixture
def cut_log(log: Log, monkeypatch: pytest.MonkeyPatch) -> Log:
    """The log, which also records each call of the cut."""
    return spy_on_cut(log, monkeypatch)


def body_logging(log: Log, name: str) -> Callable[[CallState], Envelope]:
    def body(call: CallState) -> Envelope:
        log.events.append(f"body:{name}")
        return ok_envelope()

    return body


@pytest.fixture
def registry(tmp_path: Path, log: Log) -> ToolRegistry:
    """The real registry loaded from a folder of the three synthetic tools, whose bodies log their run."""
    folder = write_registry(tmp_path / "tools", *synthetic_descriptors())
    bodies = {name: body_logging(log, name) for name in TOOLS}
    return ToolRegistry.load(bodies, defined_flags=set(), enabled_flags=set(), folder=folder)


def recording_chain(registry: ToolRegistry, steps: ChainSteps) -> Chain:
    """The real chain and dispatch over the registry's tools, with recording steps in the six places."""
    return Chain._with_steps(registry._tools_for_chain(), steps)  # noqa: SLF001 (the chain's test-only constructor)


@pytest.fixture
def wheels(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A folder with the wheel of `synthpkg` 1.0, which a simple index of its own is `uv`'s only source of: offline,
    no other index, no config. A test that adds a wheel calls `simple_index` again."""
    folder = tmp_path / "wheels"
    folder.mkdir()
    make_wheel(folder, "synthpkg", "1.0")
    for name in [name for name in os.environ if name.startswith("UV_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("UV_OFFLINE", "1")
    monkeypatch.setenv("UV_DEFAULT_INDEX", simple_index(folder, tmp_path / "index"))
    monkeypatch.setenv("UV_NO_CONFIG", "1")
    monkeypatch.setenv("UV_CACHE_DIR", str(tmp_path / "uv-cache"))
    monkeypatch.setenv("UV_PYTHON_DOWNLOADS", "never")
    return folder


@pytest.fixture
def fake_uv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wheels: Path) -> FakeUv:
    real = shutil.which("uv")
    assert real is not None, "the build tests need uv"
    script = tmp_path / "fake-uv"
    script.write_text(f"#!{sys.executable}\n" + (FIXTURES / "fake_uv.py").read_text())
    script.chmod(0o755)
    log, pids = tmp_path / "uv-commands.log", tmp_path / "uv-pids.log"
    monkeypatch.setenv("FAKE_UV_REAL", real)
    monkeypatch.setenv("FAKE_UV_LOG", str(log))
    monkeypatch.setenv("FAKE_UV_PIDS", str(pids))
    monkeypatch.setenv("FAKE_UV_READY", str(ready := tmp_path / "uv-ready.log"))
    monkeypatch.setenv("FAKE_UV_ARGV", str(argv := tmp_path / "uv-arguments.log"))

    def setter(**variables: str) -> None:
        for name, value in variables.items():
            monkeypatch.setenv(name, value)

    return FakeUv(script, log, pids, setter, argv, ready)
