# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``record.read`` tool through the shipped registry, wiring and chain (bead bhn-1co8s; spec 014, FR-033 and
FR-052). It returns one file of the ``design/`` record by its path, and reads nothing outside ``design/``."""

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
from benchhand_core.tools import record_read, wiring
from recheck_support import FLAGS_FILE

PRODUCT = "schema_version: 3\r\ntitle: Desk lamp\n# kept as written\n"
PART = "pn: LMP-0001\ntitle: Arm\n"
SECRET = "token: not-for-the-record\n"
PATH_OUTSIDE = "record.path_outside"
LINKED = "design/ is a link, not the record's folder, so nothing is read through it"
CONTRACT_BASE = "https://benchhand.github.io/benchhand/contracts/record/read.schema.json"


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


def call(
    root: Path | None, arguments: Any, *, yaml_max_bytes: int | None = None, state: Path | None = None
) -> Envelope:
    """``record.read`` through the shipped registry, wiring and chain on the ``mcp`` surface."""
    _registry, chain = build_chain(
        _RunInputs(root, yaml_max_bytes=yaml_max_bytes),
        defined_flags=defined_flags(FLAGS_FILE),
        enabled_flags=(),
    )
    context = CallContext(
        project_root=root,
        session_id="session",
        call_id="call",
        benchhand_version="0.0.0",
        surface=Surface.mcp,
        state_dir=state,
    )
    return chain.call("record.read", json.dumps(arguments).encode(), context)


def opened(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The name of every path `os.open` is called with from now on; each call still runs."""
    names: list[str] = []
    real = os.open

    def recording(path: Any, *args: Any, **kwargs: Any) -> int:
        names.append(Path(os.fsdecode(path)).name)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "open", recording)
    return names


def shown(envelope: Envelope) -> dict[str, Any]:
    return envelope.model_dump(mode="json", exclude_none=True)


def codes(envelope: Envelope) -> list[str]:
    return [finding.code for finding in envelope.findings]


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A project with a product record, a part record, and a file outside the record beside them."""
    project = tmp_path / "project"
    (project / "design/parts/LMP-0001").mkdir(parents=True)
    (project / "design/product.yaml").write_bytes(PRODUCT.encode())
    (project / "design/parts/LMP-0001/part.yaml").write_bytes(PART.encode())
    (project / "secret.txt").write_bytes(SECRET.encode())
    return project.resolve()


# The contract and the registered body


def test_record_read_has_its_contract_and_a_built_body_in_the_mcp_view() -> None:
    registry, _chain = build_chain(
        _RunInputs(None), defined_flags=defined_flags(FLAGS_FILE), enabled_flags=()
    )
    schemas = registry.schemas("record.read")
    assert (schemas.input.id, schemas.payload.id) == (
        CONTRACT_BASE,
        f"{CONTRACT_BASE}#/$defs/RecordReadPayload",
    )
    assert "record.read" in registry.view(Surface.mcp)
    body = wiring.BODIES["record.read"](_RunInputs(None))
    assert not isinstance(body, PlaceholderBody)


# A record member by its path


def test_record_read_returns_the_text_of_a_record_file_as_written(root: Path) -> None:
    result = call(root, {"path": "design/product.yaml"})

    assert (result.status, result.findings) == (EnvelopeStatus.ok, [])
    assert shown(result)["payload"] == {"path": "design/product.yaml", "text": PRODUCT}


def test_record_read_returns_a_file_in_a_record_subfolder(root: Path) -> None:
    result = call(root, {"path": "design/parts/LMP-0001/part.yaml"})

    assert shown(result)["payload"] == {"path": "design/parts/LMP-0001/part.yaml", "text": PART}


def test_the_stamp_names_the_file_read_with_the_digest_of_its_bytes(root: Path) -> None:
    result = call(root, {"path": "design/product.yaml"})

    inputs = shown(result)["provenance"]["inputs"]
    assert [(item["path"], item["sha256"]) for item in inputs] == [
        ("design/product.yaml", hashlib.sha256(PRODUCT.encode()).hexdigest())
    ]


def test_record_read_changes_no_file_of_the_project(root: Path) -> None:
    before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}

    result = call(root, {"path": "design/product.yaml"})

    assert result.status == EnvelopeStatus.ok, "the read must run for the tree to prove anything"
    logs = root / ".benchhand/logs"
    after = {
        path: path.read_bytes() for path in root.rglob("*") if path.is_file() and logs not in path.parents
    }
    assert after == before


# Inside the record only


@pytest.mark.parametrize(
    "path",
    [
        "secret.txt",
        "design/../secret.txt",
        "design/./product.yaml",
        "/etc/hostname",
        "hw/product.yaml",
        "design",
    ],
)
def test_a_path_outside_design_is_refused_before_any_read(root: Path, path: str) -> None:
    result = call(root, {"path": path})

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["chain.validation.argument_invalid"])
    assert "payload" not in shown(result)
    assert "not-for-the-record" not in json.dumps(shown(result))


def test_a_link_that_leads_out_of_design_is_an_error_and_is_never_read(root: Path) -> None:
    (root / "design/escape.yaml").symlink_to("../secret.txt")

    result = call(root, {"path": "design/escape.yaml"})

    assert result.status == EnvelopeStatus.error
    assert [(f.code, f.path, f.message) for f in result.findings] == [
        ("record.path_outside", "design/escape.yaml", "leads out of design/ through a link, so it isn't read")
    ]
    assert "payload" not in shown(result)
    assert "not-for-the-record" not in json.dumps(shown(result))


def test_a_design_folder_that_is_a_link_out_of_the_project_is_never_read(tmp_path: Path) -> None:
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "product.yaml").write_bytes(SECRET.encode())
    project = tmp_path / "project"
    project.mkdir()
    (project / "design").symlink_to(outside, target_is_directory=True)

    result = call(project.resolve(), {"path": "design/product.yaml"})

    assert [(f.code, f.message) for f in result.findings] == [(PATH_OUTSIDE, LINKED)]
    assert "not-for-the-record" not in json.dumps(shown(result))


def test_a_design_folder_that_links_back_to_the_project_is_never_read(tmp_path: Path) -> None:
    """A design/ link to the project root would put every project file inside the record; it is refused."""
    project = tmp_path / "project"
    project.mkdir()
    (project / "secret.txt").write_bytes(SECRET.encode())
    (project / "design").symlink_to(".", target_is_directory=True)

    result = call(project.resolve(), {"path": "design/secret.txt"})

    assert result.status == EnvelopeStatus.error
    assert [(f.code, f.path, f.message) for f in result.findings] == [
        (PATH_OUTSIDE, "design/secret.txt", LINKED)
    ]
    assert "not-for-the-record" not in json.dumps(shown(result))


def test_a_folder_swapped_for_a_link_after_resolution_is_refused_and_never_followed(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The swap runs between the path's resolution and its open, so the open meets the link deterministically."""
    outside = tmp_path / "elsewhere/LMP-0001"
    outside.mkdir(parents=True)
    (outside / "part.yaml").write_bytes(SECRET.encode())
    real_inside = record_read.inside

    def swapping(top: Path, relative: str | Path) -> Path:
        resolved = real_inside(top, relative)
        (root / "design/parts").rename(root / "parts.old")
        (root / "design/parts").symlink_to(outside.parent, target_is_directory=True)
        return resolved

    monkeypatch.setattr(record_read, "inside", swapping)
    names = opened(monkeypatch)

    result = call(root, {"path": "design/parts/LMP-0001/part.yaml"})

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["record.unreadable"])
    assert "not-for-the-record" not in json.dumps(shown(result))
    assert "LMP-0001" not in names and "part.yaml" not in names


def test_a_link_to_a_device_is_never_opened(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (root / "design/zero.yaml").symlink_to("/dev/zero")
    names = opened(monkeypatch)

    result = call(root, {"path": "design/zero.yaml"})

    assert (result.status, codes(result)) == (EnvelopeStatus.error, [PATH_OUTSIDE])
    assert "zero" not in names and "zero.yaml" not in names


def test_a_fifo_in_the_record_is_unreadable_and_never_opened(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    os.mkfifo(root / "design/pipe.yaml")
    (root / "design/pipe-link.yaml").symlink_to("pipe.yaml")
    names = opened(monkeypatch)

    results = [call(root, {"path": path}) for path in ("design/pipe.yaml", "design/pipe-link.yaml")]

    assert [(r.status, codes(r)) for r in results] == [(EnvelopeStatus.error, ["record.unreadable"])] * 2
    assert "pipe.yaml" not in names and "pipe-link.yaml" not in names


def test_a_link_inside_design_is_followed_and_stamped_as_its_target(root: Path) -> None:
    (root / "design/alias.yaml").symlink_to("product.yaml")

    result = call(root, {"path": "design/alias.yaml"})

    assert shown(result)["payload"] == {"path": "design/alias.yaml", "text": PRODUCT}
    assert [item["path"] for item in shown(result)["provenance"]["inputs"]] == ["design/product.yaml"]


# Files that can't be returned


def test_a_missing_record_file_is_an_error_with_no_payload(root: Path) -> None:
    result = call(root, {"path": "design/trials.yaml"})

    assert result.status == EnvelopeStatus.error
    assert [(f.code, f.path, f.message) for f in result.findings] == [
        ("record.missing", "design/trials.yaml", "no file of the record has this path")
    ]
    assert "payload" not in shown(result)


def test_a_folder_is_unreadable(root: Path) -> None:
    result = call(root, {"path": "design/parts"})

    assert [(f.code, f.message) for f in result.findings] == [
        ("record.unreadable", "cannot be read: it is not a regular file")
    ]
    assert "payload" not in shown(result)


def test_a_file_that_isnt_utf8_text_is_unreadable(root: Path) -> None:
    (root / "design/sources").mkdir()
    (root / "design/sources/arm.step").write_bytes(b"\xff\xfe\x00binary")

    result = call(root, {"path": "design/sources/arm.step"})

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["record.unreadable"])
    assert "payload" not in shown(result)


def test_a_link_loop_is_unreadable(root: Path) -> None:
    os.symlink("loop.yaml", root / "design/loop.yaml")

    result = call(root, {"path": "design/loop.yaml"})

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["record.unreadable"])


def test_a_record_yaml_file_past_the_bound_in_force_is_too_large_and_unread(root: Path) -> None:
    result = call(root, {"path": "design/product.yaml"}, yaml_max_bytes=16)

    assert result.status == EnvelopeStatus.error
    assert [(f.code, f.path) for f in result.findings] == [("record.too_large", "design/product.yaml")]
    assert "payload" not in shown(result)


def test_a_link_to_a_record_yaml_file_keeps_that_files_bound(root: Path) -> None:
    """A link named outside the parsed YAML files leads to product.yaml, so product.yaml's lower bound applies."""
    (root / "design/alias.yaml").symlink_to("product.yaml")

    direct = call(root, {"path": "design/product.yaml"}, yaml_max_bytes=16)
    aliased = call(root, {"path": "design/alias.yaml"}, yaml_max_bytes=16)

    assert [(f.code, f.subject) for f in direct.findings] == [("record.too_large", "record.yaml_max_bytes")]
    assert [(f.code, f.path, f.subject) for f in aliased.findings] == [
        ("record.too_large", "design/alias.yaml", "record.yaml_max_bytes")
    ]
    assert "payload" not in shown(aliased)


def test_a_call_with_no_project_is_an_error(tmp_path: Path) -> None:
    result = call(None, {"path": "design/product.yaml"}, state=tmp_path / "state")

    assert result.status == EnvelopeStatus.error
    assert [(f.code, f.message) for f in result.findings] == [
        ("flow.migration.no_project", "the call names no project, so there is no record to read")
    ]
