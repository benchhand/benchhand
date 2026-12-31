# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ports a tool body may need from its edge, carried on ``RunInputs`` through ``build_chain`` (spec 014, B1;
research R3 and R4; data-model.md, ``ToolPorts``): the one-shot session of a run of one command, the job port of a
run with no job thread, and the seam that hands both to every body factory."""

from __future__ import annotations

import ast
import dataclasses
from pathlib import Path
from types import MappingProxyType

import pytest
from benchhand_core import middleware
from benchhand_core.jobs.service import JobService
from benchhand_core.middleware import (
    BindRefused,
    CallContext,
    JobServiceUnavailable,
    NoJobService,
    OneShotSession,
    ProjectBinding,
    RunInputs,
    ToolBody,
    build_chain,
)
from benchhand_core.tools import ports, wiring

from .conftest import tool_descriptor, write_registry
from .test_build import Inputs, _body


def test_a_session_bound_at_start_reports_its_binding_and_accepts_only_its_own_folder(tmp_path: Path) -> None:
    project, other = tmp_path / "lamp", tmp_path / "other"
    project.mkdir()
    other.mkdir()
    start = ProjectBinding(project.resolve(), "option")
    session = OneShotSession(start)

    assert session.binding() == ProjectBinding(project.resolve(), "option")
    assert session.bind(project) is start
    with pytest.raises(BindRefused) as refused:
        session.bind(other)
    assert refused.value.binding is start
    assert str(refused.value) == "the session keeps its project"
    assert session.binding() is start


def test_a_session_bound_at_start_takes_its_folder_through_a_link_as_its_own(tmp_path: Path) -> None:
    project = tmp_path / "lamp"
    project.mkdir()
    (tmp_path / "link").symlink_to(project)
    session = OneShotSession(ProjectBinding(project.resolve(), "working_directory"))

    assert session.bind(tmp_path / "link") == ProjectBinding(project.resolve(), "working_directory")


def test_a_session_unbound_at_start_refuses_every_folder_and_stays_unbound(tmp_path: Path) -> None:
    """FR-019: a run of one command binds nothing after start, so a project.open with a folder changes nothing."""
    project = tmp_path / "lamp"
    (project / "design").mkdir(parents=True)
    session = OneShotSession(None)

    with pytest.raises(BindRefused) as refused:
        session.bind(project)
    assert refused.value.binding is None
    assert session.binding() is None


def test_the_job_port_of_a_run_with_no_job_thread_refuses_before_the_operation_runs() -> None:
    ran: list[JobService] = []

    def operation(service: JobService) -> int:
        ran.append(service)
        return 1

    with pytest.raises(JobServiceUnavailable, match="^this run starts no job service$"):
        NoJobService().run(operation)
    assert ran == []


def test_build_chain_hands_every_factory_the_run_s_session_and_job_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ports ride on ``RunInputs``, so a body factory binds them like the run's configuration."""
    folder = write_registry(tmp_path / "tools", tool_descriptor("policy.get"))
    session = OneShotSession(ProjectBinding(tmp_path, "option"))
    jobs = NoJobService()
    given: list[RunInputs] = []

    def factory(inputs: RunInputs) -> ToolBody:
        given.append(inputs)
        return _body

    monkeypatch.setattr(wiring, "BODIES", MappingProxyType({"policy.get": factory}))
    build_chain(Inputs(session=session, jobs=jobs), defined_flags=(), enabled_flags=(), folder=folder)

    [inputs] = given
    assert inputs.session is session
    assert inputs.jobs is jobs


def test_run_inputs_declares_the_two_ports() -> None:
    assert {"session", "jobs"} <= set(dir(RunInputs))
    assert {name: getattr(middleware, name) for name in ("ProjectSession", "JobServicePort")} == {
        "ProjectSession": ports.ProjectSession,
        "JobServicePort": ports.JobServicePort,
    }


def test_call_context_keeps_the_fields_spec_011_fixes() -> None:
    """Research R3: the ports keep the edge's state out of the call's context."""
    assert [field.name for field in dataclasses.fields(CallContext)] == [
        "project_root",
        "session_id",
        "call_id",
        "benchhand_version",
        "surface",
        "user_config_root",
        "package_roots",
        "provider_roots",
        "state_dir",
        "provisional_root",
    ]


def test_the_ports_import_no_contract_model() -> None:
    """Task review T7: the ports use none of the server contracts, so they don't wait on them."""
    tree = ast.parse(Path(ports.__file__).read_text(encoding="utf-8"))
    imported = {
        alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names
    } | {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}

    assert not [name for name in imported if name.startswith("benchhand_contracts")], sorted(imported)


def test_a_root_offer_that_lost_the_bind_holds_no_snapshot(tmp_path: Path) -> None:
    """Bead bhn-04j49: the snapshot an offer read is held with the binding it wins; a later answer that superseded
    the offer while it read leaves nothing held and nothing bound."""
    root = tmp_path / "lamp"
    root.mkdir()
    session = ports.ServerSession()
    held: list[Path] = []

    def settle(folder: Path) -> ports.Settled:
        session.withdraw()  # the discovery answers again while this read runs
        return (), lambda: held.append(folder)

    session.settle_with(settle)
    session.offer(root, lambda _root: None, "root")

    assert (session.binding(), held) == (None, [])


def test_a_root_offer_holds_its_snapshot_as_it_binds(tmp_path: Path) -> None:
    root = tmp_path / "lamp"
    root.mkdir()
    session = ports.ServerSession()
    held: list[Path] = []
    session.settle_with(lambda folder: ((), lambda: held.append(folder)))

    session.offer(root, lambda _root: None, "root")

    binding = session.binding()
    assert binding is not None
    assert held == [binding.root]


def test_a_refused_root_offer_is_kept_until_a_later_answer_or_a_binding_supersedes_it(tmp_path: Path) -> None:
    root = tmp_path / "lamp"
    root.mkdir()
    session = ports.ServerSession()
    refusing = True
    session.settle_with(lambda _folder: (("refused",), None) if refusing else ((), None))

    session.offer(root, lambda _root: None, "root")
    kept = (session.binding(), session.refusal())
    session.withdraw()
    withdrawn = session.refusal()
    session.offer(root, lambda _root: None, "root")
    refusing = False
    session.offer(root, lambda _root: None, "root")

    assert kept == (None, ("refused",))
    assert withdrawn == ()
    assert session.binding() is not None
    assert session.refusal() == ()
