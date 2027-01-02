# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A v8 project and the decision tools through the shipped registry, wiring and chain of ``benchhand mcp``
(design-v8.7 §5 Decisions; bead bhn-gp6tx.13). The chain is built once per module, and each test gets a fresh
server session, bound by ``project.open`` to its own project."""

from __future__ import annotations

import hashlib
import json
import tomllib
from collections.abc import Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig, UserSettings
from benchhand_core.config.limits import ResolvedLimits, resolve_limits
from benchhand_core.config.load import ConfigRead
from benchhand_core.middleware import (
    BoundProject,
    CallContext,
    CallState,
    Chain,
    JobServicePort,
    NoJobService,
    ProjectBinding,
    ProjectSession,
    ServerSession,
    Surface,
    build_chain,
)
from benchhand_core.middleware.descriptors import defined_flags
from benchhand_core.project.load import FRONT_MATTER
from benchhand_core.project.ulid import new_ulid
from git_support import repository, snapshot
from repo_support import PACKAGES

FLAGS = defined_flags(PACKAGES / "benchhand" / "src" / "benchhand" / "flags.json")
WRITE = "record.write_decision"
APPROVE = "record.approve_decision"
READ = "record.read"


class SessionSlot:
    """The session of the module's chain, swapped for each test, so the registry and chain are built once."""

    def __init__(self) -> None:
        self.current: ProjectSession = ServerSession()

    def binding(self) -> ProjectBinding | None:
        return self.current.binding()

    def bind(self, folder: Path, project: BoundProject | None = None) -> ProjectBinding:
        return self.current.bind(folder, project)

    def accepts(self, folder: Path) -> bool:
        return self.current.accepts(folder)

    def reserved(self, folder: Path) -> AbstractContextManager[None]:
        return self.current.reserved(folder)

    @property
    def v8_layout(self) -> bool:
        return True


@dataclass
class Inputs:
    """A server run's inputs with no configuration file, or with ``name`` as the user's ``[user] name``."""

    session: SessionSlot = field(default_factory=SessionSlot)
    home: Path | None = None
    project_root: Path | None = None
    config_files: tuple[ConfigRead, ...] = ()
    jobs: JobServicePort = field(default_factory=NoJobService)
    config_findings: tuple[Finding, ...] = ()
    environ: Mapping[str, str] = field(default_factory=dict)
    name: str | None = None

    @property
    def limits(self) -> ResolvedLimits:
        return resolve_limits(())

    def config(self) -> BenchhandConfig:
        return BenchhandConfig(user=None if self.name is None else UserSettings(name=self.name))

    def report_config(self, call: CallState) -> None:
        return None


def server(name: str | None = None) -> tuple[Inputs, Chain]:
    """The registry and chain of ``benchhand mcp``: only the tools of the v8 layout. ``name`` is the user's
    configured ``[user] name``, if any."""
    inputs = Inputs(name=name)
    _registry, chain = build_chain(inputs, defined_flags=FLAGS, enabled_flags=FLAGS)
    return inputs, chain


@dataclass
class Project:
    """A project opened through the chain, and calls to its tools."""

    chain: Chain
    session: SessionSlot
    folder: Path

    def call(self, tool: str, arguments: Mapping[str, Any], surface: Surface = Surface.mcp) -> dict[str, Any]:
        binding = self.session.binding()
        context = CallContext(
            project_root=None if binding is None else binding.root,
            session_id="s",
            call_id="c",
            benchhand_version="0.0.0",
            surface=surface,
        )
        result = self.chain.call(tool, json.dumps(dict(arguments)).encode(), context)
        return result.model_dump(mode="json", exclude_none=True)

    def write(self, op_id: str | None = None, **arguments: Any) -> dict[str, Any]:
        """``record.write_decision`` with ``arguments`` and a new ``op_id`` unless one is given. A decision it wrote
        is then read through ``record.read``, as the user reads it before an approval: over MCP an approval takes only
        a digest that a read delivered (bead bhn-dkzc5)."""
        written = self.call(WRITE, {"op_id": op_id or new_ulid(), **arguments})
        if written["status"] == "ok":
            self.call(READ, {"path": written["payload"]["path"]})
        return written

    def create(self, title: str, **arguments: Any) -> dict[str, Any]:
        """Create a decision and give its payload; the call must succeed."""
        written = self.write(title=title, **arguments)
        assert written["status"] == "ok", written
        return written["payload"]

    def read(self, path: str) -> dict[str, Any]:
        read = self.call(READ, {"path": path})
        assert read["status"] == "ok", read
        return read["payload"]

    def approve(
        self, decision: str, digest: str, op_id: str | None = None, **arguments: Any
    ) -> dict[str, Any]:
        approval = {"by": "Sjors", "channel": "chat", "quote": "Yes, go with it", "status": "accepted"}
        approval |= arguments
        approval = {key: value for key, value in approval.items() if value is not None}  # by=None omits it
        return self.call(
            APPROVE, {"op_id": op_id or new_ulid(), "id": decision, "decision_sha256": digest, **approval}
        )

    def decisions(self) -> list[str]:
        folder = self.folder / "decisions"
        return sorted(path.name for path in folder.iterdir()) if folder.is_dir() else []

    def front(self, path: str) -> dict[str, Any]:
        """The front matter of the decision file ``path``."""
        match = FRONT_MATTER.match((self.folder / path).read_text(encoding="utf-8"))
        assert match is not None
        return tomllib.loads(match["front"])


def open_project(inputs: Inputs, chain: Chain, root: Path) -> Project:
    """A new git repository at ``root/project``, opened as a v8 project through ``project.open``."""
    folder = repository(root / "project")
    inputs.session.current = ServerSession()
    project = Project(chain, inputs.session, folder)
    opened = project.call("project.open", {"folder": str(folder), "init": True})
    assert opened["status"] == "ok", opened
    return project


def codes(result: Mapping[str, Any]) -> list[str]:
    return [finding["code"] for finding in result.get("findings", [])]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def unchanged(folder: Path) -> dict[str, str]:
    """:func:`~git_support.snapshot` of ``folder`` less the audit log, which every call appends to."""
    return {path: entry for path, entry in snapshot(folder).items() if not path.startswith(".benchhand/logs")}


def files_of(folder: Path) -> dict[str, str]:
    """:func:`unchanged` of ``folder`` less its git dir too: the project's files, which a refusal after a draft
    leaves as they were, though the draft's refs moved."""
    return {
        path: entry
        for path, entry in unchanged(folder).items()
        if path != ".git" and not path.startswith(".git/")
    }
