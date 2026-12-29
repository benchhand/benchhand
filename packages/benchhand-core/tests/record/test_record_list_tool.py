# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``record.list`` tool through the shipped registry, wiring and chain (bead bhn-gwdn1, from bhn-ph5oq F7): the
files of the open project's record, each with the sha256 of its bytes, so a host with only MCP tools learns what
``record.read`` can read."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.config.limits import ResolvedLimits, resolve_limits
from benchhand_core.config.load import ConfigRead
from benchhand_core.middleware import (
    CallContext,
    CallState,
    Envelope,
    JobServicePort,
    NoJobService,
    OneShotSession,
    ProjectSession,
    Surface,
    build_chain,
)
from benchhand_core.middleware.chain import PlaceholderBody
from benchhand_core.middleware.descriptors import defined_flags
from benchhand_core.tools import record_list, wiring
from recheck_support import FLAGS_FILE

PROJECT = '[project]\r\ntitle = "Desk lamp"\n# kept as written\n'
PART = 'pn = "LMP-0001"\ntitle = "Arm"\n'
CONTRACT_BASE = "https://benchhand.dev/contracts/record/list.schema.json"


@dataclass(frozen=True)
class _RunInputs:
    """A run's inputs as the shipped wiring sees them, with no configuration file."""

    project_root: Path | None
    config_files: tuple[ConfigRead, ...] = ()
    yaml_max_bytes: int | None = None
    home: Path | None = None
    session: ProjectSession = field(default_factory=lambda: OneShotSession(None))
    jobs: JobServicePort = field(default_factory=NoJobService)
    config_findings: tuple[Finding, ...] = ()
    environ: Mapping[str, str] = field(default_factory=dict)

    @property
    def limits(self) -> ResolvedLimits:
        return resolve_limits(())

    def config(self) -> BenchhandConfig:
        return BenchhandConfig()

    def report_config(self, call: CallState) -> None:
        return None


def call(root: Path | None, arguments: Any, tool: str = "record.list") -> Envelope:
    """``tool`` through the shipped registry, wiring and chain on the ``mcp`` surface."""
    _registry, chain = build_chain(
        _RunInputs(root), defined_flags=defined_flags(FLAGS_FILE), enabled_flags=()
    )
    context = CallContext(
        project_root=root,
        session_id="session",
        call_id="call",
        benchhand_version="0.0.0",
        surface=Surface.mcp,
        state_dir=None,
    )
    return chain.call(tool, json.dumps(arguments).encode(), context)


def sha(data: str | bytes) -> str:
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()


def shown(envelope: Envelope) -> dict[str, Any]:
    return envelope.model_dump(mode="json", exclude_none=True)


def warned(envelope: Envelope) -> list[tuple[str, str, str]]:
    """Each finding as (code, severity, path)."""
    return [(finding.code, finding.severity.value, finding.path or "") for finding in envelope.findings]


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A v8 project with its files, and what the record never holds: git's and benchhand's own state, a release zip,
    editor junk and a file no save keeps."""
    project = tmp_path / "project"
    (project / "parts/LMP-0001").mkdir(parents=True)
    (project / "decisions").mkdir()
    (project / "benchhand.toml").write_bytes(PROJECT.encode())
    (project / "requirements.toml").write_bytes(b"")
    (project / "spec.md").write_bytes(b"# Lamp\n")
    (project / "parts/LMP-0001/part.toml").write_bytes(PART.encode())
    (project / "decisions/DR-0001.md").write_bytes(b"---\n---\nwhy\n")
    (project / ".git").mkdir()
    (project / ".git/config").write_bytes(b"secret\n")
    (project / ".benchhand").mkdir()
    (project / ".benchhand/state.json").write_bytes(b"{}\n")
    (project / "exports").mkdir()
    (project / "exports/lamp.zip").write_bytes(b"PK")
    (project / "parts/LMP-0001/.DS_Store").write_bytes(b"junk")
    (project / "notes.txt").write_bytes(b"scratch\n")
    return project.resolve()


def test_record_list_has_its_contract_and_a_built_body_in_the_mcp_view() -> None:
    registry, _chain = build_chain(
        _RunInputs(None), defined_flags=defined_flags(FLAGS_FILE), enabled_flags=()
    )
    schemas = registry.schemas("record.list")
    assert (schemas.input.id, schemas.payload.id) == (
        CONTRACT_BASE,
        f"{CONTRACT_BASE}#/$defs/RecordListPayload",
    )
    assert "record.list" in registry.view(Surface.mcp)
    assert not isinstance(wiring.BODIES["record.list"](_RunInputs(None)), PlaceholderBody)


def test_record_list_names_every_file_of_the_record_in_path_order_with_its_sha256(root: Path) -> None:
    result = call(root, {})

    assert (result.status, result.findings) == (EnvelopeStatus.ok, [])
    assert shown(result)["payload"] == {
        "files": [
            {"path": "benchhand.toml", "sha256": sha(PROJECT)},
            {"path": "decisions/DR-0001.md", "sha256": sha("---\n---\nwhy\n")},
            {"path": "parts/LMP-0001/part.toml", "sha256": sha(PART)},
            {"path": "requirements.toml", "sha256": sha(b"")},
            {"path": "spec.md", "sha256": sha("# Lamp\n")},
        ]
    }


def test_record_list_leaves_out_git_benchhand_exports_junk_and_files_no_save_keeps(root: Path) -> None:
    paths = [entry["path"] for entry in shown(call(root, {}))["payload"]["files"]]

    assert paths == [
        "benchhand.toml",
        "decisions/DR-0001.md",
        "parts/LMP-0001/part.toml",
        "requirements.toml",
        "spec.md",
    ]


def test_every_listed_path_reads_with_record_read_to_the_listed_sha256(root: Path) -> None:
    for entry in shown(call(root, {}))["payload"]["files"]:
        read = shown(call(root, {"path": entry["path"]}, "record.read"))

        assert read["status"] == "ok"
        assert read["payload"]["sha256"] == entry["sha256"]


def test_record_list_follows_the_source_rules_of_the_projects_config(root: Path) -> None:
    (root / "benchhand.toml").write_bytes(b'[source]\nextra = ["notes.txt"]\n')

    paths = [entry["path"] for entry in shown(call(root, {}))["payload"]["files"]]

    assert "notes.txt" in paths


def test_a_binary_file_of_the_record_is_listed_with_the_digest_of_its_bytes(root: Path) -> None:
    (root / "parts/LMP-0001/model.py").write_bytes(b"\xff\xfe not text")

    files = shown(call(root, {}))["payload"]["files"]

    assert {"path": "parts/LMP-0001/model.py", "sha256": sha(b"\xff\xfe not text")} in files


def test_a_file_that_cannot_be_digested_is_named_by_a_warning_and_left_out(root: Path) -> None:
    (root / "spec.md").unlink()
    (root / "spec.md").symlink_to("requirements.toml")
    with (root / "assembly.toml").open("wb") as huge:
        huge.truncate(100 * 1024 * 1024 + 1)

    result = call(root, {})

    assert result.status == EnvelopeStatus.ok
    assert [entry["path"] for entry in shown(result)["payload"]["files"]] == [
        "benchhand.toml",
        "decisions/DR-0001.md",
        "parts/LMP-0001/part.toml",
        "requirements.toml",
    ]
    assert warned(result) == [
        ("record.too_large", "warning", "assembly.toml"),
        ("record.path_refused", "warning", "spec.md"),
    ]


def test_a_file_that_is_not_a_regular_file_is_named_by_a_warning_and_left_out(root: Path) -> None:
    (root / "spec.md").unlink()
    os.mkfifo(root / "spec.md")

    result = call(root, {})

    assert "spec.md" not in [entry["path"] for entry in shown(result)["payload"]["files"]]
    assert warned(result) == [("record.path_refused", "warning", "spec.md")]


def test_a_project_past_the_byte_bound_lists_the_files_it_hashed_and_says_so(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(record_list, "MOST_BYTES", len(PROJECT) + len("---\n---\nwhy\n"))

    result = call(root, {})

    assert [entry["path"] for entry in shown(result)["payload"]["files"]] == [
        "benchhand.toml",
        "decisions/DR-0001.md",
    ]
    assert warned(result) == [("record.list_capped", "warning", ".")]
    assert "bytes together" in result.findings[0].message


def test_a_folder_that_is_a_link_is_never_entered(root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "part.toml").write_bytes(b"pn = 'X'\n")
    (root / "parts/LMP-0002").symlink_to(outside)

    result = call(root, {})

    assert "parts/LMP-0002/part.toml" not in [entry["path"] for entry in shown(result)["payload"]["files"]]


def test_a_project_past_the_file_bound_lists_the_first_files_and_says_so(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(record_list, "MOST_FILES", 2)

    result = call(root, {})

    assert [entry["path"] for entry in shown(result)["payload"]["files"]] == [
        "benchhand.toml",
        "decisions/DR-0001.md",
    ]
    assert warned(result) == [("record.list_capped", "warning", ".")]
    assert "3 were left out" in result.findings[0].message


def test_a_walk_past_the_entry_bound_says_so(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(record_list, "MOST_ENTRIES", 3)

    result = call(root, {})

    assert warned(result) == [("record.list_capped", "warning", ".")]
    assert "more files may be left out" in result.findings[0].message


def test_the_stamp_names_each_listed_file_with_the_digest_of_its_bytes(root: Path) -> None:
    inputs = shown(call(root, {}))["provenance"]["inputs"]

    assert [(item["path"], item["sha256"]) for item in inputs] == [
        ("benchhand.toml", sha(PROJECT)),
        ("decisions/DR-0001.md", sha("---\n---\nwhy\n")),
        ("parts/LMP-0001/part.toml", sha(PART)),
        ("requirements.toml", sha(b"")),
        ("spec.md", sha("# Lamp\n")),
    ]


def test_a_call_with_no_project_is_an_error_with_no_payload() -> None:
    result = call(None, {})

    assert result.status == EnvelopeStatus.error
    assert result.findings[0].code == "flow.migration.no_project"
    assert "payload" not in shown(result)


def test_an_argument_is_refused_because_the_tool_takes_none(root: Path) -> None:
    result = call(root, {"path": "benchhand.toml"})

    assert result.status == EnvelopeStatus.error
    assert [finding.code for finding in result.findings] == ["chain.validation.argument_invalid"]
