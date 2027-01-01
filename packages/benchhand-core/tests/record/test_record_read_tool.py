# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``record.read`` tool through the shipped registry, wiring and chain (bead bhn-1co8s; spec 014, FR-033 and
FR-052), on the v8 project folder (design-v8.7 §1; bead bhn-yxm1r.7). It returns one file of the project folder by
its project-relative path, and reads nothing outside the folder, in ``.git/`` or in benchhand's local state."""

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
from benchhand_contracts.models.record.read_schema import RecordReadInput, RecordReadPayload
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
from benchhand_core.project.read import TOML_CAP_BYTES, read_text
from benchhand_core.tools import record_read, wiring
from recheck_support import FLAGS_FILE

PROJECT = '[project]\r\ntitle = "Desk lamp"\n# kept as written\n'
PART = 'pn = "LMP-0001"\ntitle = "Arm"\n'
SECRET = "token: not-for-the-record\n"
PATH_OUTSIDE = "record.path_outside"
OUTSIDE = "leads out of the project folder through a link, so it isn't read"
PRIVATE = "is git's or benchhand's own state, not a project file, so it isn't read"
CONTRACT_BASE = "https://benchhand.dev/contracts/record/read.schema.json"


@dataclass(frozen=True)
class _RunInputs:
    """A run's inputs as the shipped wiring sees them, with no configuration file."""

    project_root: Path | None
    config_files: tuple[ConfigRead, ...] = ()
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
    root: Path | None, arguments: Any, *, state: Path | None = None, surface: Surface = Surface.mcp
) -> Envelope:
    """``record.read`` through the shipped registry, wiring and chain, on the ``mcp`` surface unless named."""
    _registry, chain = build_chain(
        _RunInputs(root),
        defined_flags=defined_flags(FLAGS_FILE),
        enabled_flags=(),
    )
    context = CallContext(
        project_root=root,
        session_id="session",
        call_id="call",
        benchhand_version="0.0.0",
        surface=surface,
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


def sha(text: str) -> str:
    """The sha256 that record.read gives with ``text``: that of its UTF-8 bytes."""
    return hashlib.sha256(text.encode()).hexdigest()


def shown(envelope: Envelope) -> dict[str, Any]:
    return envelope.model_dump(mode="json", exclude_none=True)


def codes(envelope: Envelope) -> list[str]:
    return [finding.code for finding in envelope.findings]


def whole(text: str) -> dict[str, int]:
    """The range fields of a page that holds the whole of ``text``."""
    size = len(text.encode("utf-8"))
    return {"total_size": size, "offset": 0, "length": size}


def sha256_of(text: str) -> str:
    """The sha256 that ``record.read`` reports for ``text``, of its bytes as UTF-8."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A v8 project with its benchhand.toml and a part, a secret beside the folder, and git's and benchhand's own
    state inside it."""
    project = tmp_path / "project"
    (project / "parts/LMP-0001").mkdir(parents=True)
    (project / "benchhand.toml").write_bytes(PROJECT.encode())
    (project / "parts/LMP-0001/part.toml").write_bytes(PART.encode())
    (tmp_path / "secret.txt").write_bytes(SECRET.encode())
    (project / ".git").mkdir()
    (project / ".git/config").write_bytes(SECRET.encode())
    (project / ".benchhand/tmp").mkdir(parents=True)
    (project / ".benchhand/tmp/plan.json").write_bytes(SECRET.encode())
    (project / ".benchhand/version").mkdir()
    (project / ".benchhand/version/manifest.json").write_bytes(b"{}\n")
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


# A project file by its path


def test_record_read_returns_the_text_of_a_project_file_as_written(root: Path) -> None:
    result = call(root, {"path": "benchhand.toml"})

    assert (result.status, result.findings) == (EnvelopeStatus.ok, [])
    assert shown(result)["payload"] == {
        "path": "benchhand.toml",
        "text": PROJECT,
        "sha256": sha256_of(PROJECT),
        **whole(PROJECT),
    }


def test_record_read_returns_a_file_in_a_project_subfolder(root: Path) -> None:
    result = call(root, {"path": "parts/LMP-0001/part.toml"})

    assert shown(result)["payload"] == {
        "path": "parts/LMP-0001/part.toml",
        "text": PART,
        "sha256": sha256_of(PART),
        **whole(PART),
    }


def test_record_read_returns_a_committed_version_file(root: Path) -> None:
    result = call(root, {"path": ".benchhand/version/manifest.json"})

    assert shown(result)["payload"] == {
        "path": ".benchhand/version/manifest.json",
        "text": "{}\n",
        "sha256": sha256_of("{}\n"),
        **whole("{}\n"),
    }


def test_the_stamp_names_the_file_read_with_the_digest_of_its_bytes(root: Path) -> None:
    result = call(root, {"path": "benchhand.toml"})

    inputs = shown(result)["provenance"]["inputs"]
    assert [(item["path"], item["sha256"]) for item in inputs] == [
        ("benchhand.toml", hashlib.sha256(PROJECT.encode()).hexdigest())
    ]


def test_record_read_changes_no_file_of_the_project(root: Path) -> None:
    before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}

    result = call(root, {"path": "benchhand.toml"})

    assert result.status == EnvelopeStatus.ok, "the read must run for the tree to prove anything"
    logs = root / ".benchhand/logs"
    after = {
        path: path.read_bytes() for path in root.rglob("*") if path.is_file() and logs not in path.parents
    }
    assert after == before


# Inside the project folder only


@pytest.mark.parametrize(
    "path",
    [
        "../secret.txt",
        "parts/../benchhand.toml",
        "./benchhand.toml",
        "/etc/hostname",
        "parts\\LMP-0001\\part.toml",
        "",
    ],
)
def test_a_path_that_isnt_lexically_inside_the_project_is_refused_before_any_read(
    root: Path, path: str
) -> None:
    result = call(root, {"path": path})

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["chain.validation.argument_invalid"])
    assert "payload" not in shown(result)
    assert "not-for-the-record" not in json.dumps(shown(result))


@pytest.mark.parametrize("path", [".git/config", ".benchhand/tmp/plan.json", "parts/.git/config"])
def test_git_and_benchhand_state_is_refused_and_never_read(root: Path, path: str) -> None:
    (root / "parts/.git").mkdir()
    (root / "parts/.git/config").write_bytes(SECRET.encode())

    result = call(root, {"path": path})

    assert [(f.code, f.path, f.message) for f in result.findings] == [(PATH_OUTSIDE, path, PRIVATE)]
    assert "not-for-the-record" not in json.dumps(shown(result))


def test_a_link_into_git_state_is_refused_and_never_read(root: Path) -> None:
    (root / "remote.toml").symlink_to(".git/config")

    result = call(root, {"path": "remote.toml"})

    assert [(f.code, f.message) for f in result.findings] == [(PATH_OUTSIDE, PRIVATE)]
    assert "not-for-the-record" not in json.dumps(shown(result))


def test_a_link_that_leads_out_of_the_project_is_an_error_and_is_never_read(root: Path) -> None:
    (root / "escape.toml").symlink_to("../secret.txt")

    result = call(root, {"path": "escape.toml"})

    assert result.status == EnvelopeStatus.error
    assert [(f.code, f.path, f.message) for f in result.findings] == [(PATH_OUTSIDE, "escape.toml", OUTSIDE)]
    assert "payload" not in shown(result)
    assert "not-for-the-record" not in json.dumps(shown(result))


def test_a_folder_that_is_a_link_out_of_the_project_is_never_read(tmp_path: Path, root: Path) -> None:
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "part.toml").write_bytes(SECRET.encode())
    (root / "parts/LMP-0002").symlink_to(outside, target_is_directory=True)

    result = call(root, {"path": "parts/LMP-0002/part.toml"})

    assert [(f.code, f.message) for f in result.findings] == [(PATH_OUTSIDE, OUTSIDE)]
    assert "not-for-the-record" not in json.dumps(shown(result))


def test_a_fifo_in_the_project_is_unreadable_and_never_opened(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    os.mkfifo(root / "pipe.toml")
    (root / "pipe-link.toml").symlink_to("pipe.toml")
    names = opened(monkeypatch)

    results = [call(root, {"path": path}) for path in ("pipe.toml", "pipe-link.toml")]

    assert [(r.status, codes(r)) for r in results] == [(EnvelopeStatus.error, ["record.path_refused"])] * 2
    assert "pipe.toml" not in names and "pipe-link.toml" not in names


def test_a_link_inside_the_project_is_followed_and_stamped_as_its_target(root: Path) -> None:
    (root / "alias.toml").symlink_to("benchhand.toml")

    result = call(root, {"path": "alias.toml"})

    assert shown(result)["payload"] == {
        "path": "alias.toml",
        "text": PROJECT,
        "sha256": sha256_of(PROJECT),
        **whole(PROJECT),
    }
    assert [item["path"] for item in shown(result)["provenance"]["inputs"]] == ["benchhand.toml"]


def swapping_after_resolution(monkeypatch: pytest.MonkeyPatch, link: Path, target: str) -> list[str]:
    """Re-point `link` at `target` right after the body's resolution of its path, as a concurrent writer would
    between the steps of a read; the name of each path resolved is recorded."""
    resolved: list[str] = []
    real = record_read.inside

    def resolving(root: Path, relative: str | Path) -> Path:
        file = real(root, relative)
        resolved.append(str(relative))
        link.unlink()
        link.symlink_to(target)
        return file

    monkeypatch.setattr(record_read, "inside", resolving)
    return resolved


def test_a_link_swapped_after_its_resolution_still_reads_and_reports_the_one_target(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (root / "alias.toml").symlink_to("benchhand.toml")
    swapping_after_resolution(monkeypatch, root / "alias.toml", "parts/LMP-0001/part.toml")

    result = call(root, {"path": "alias.toml"})

    assert shown(result)["payload"] == {
        "path": "alias.toml",
        "text": PROJECT,
        "sha256": sha256_of(PROJECT),
        **whole(PROJECT),
    }
    assert [(item["path"], item["sha256"]) for item in shown(result)["provenance"]["inputs"]] == [
        ("benchhand.toml", hashlib.sha256(PROJECT.encode()).hexdigest())
    ]


def test_a_link_swapped_into_git_state_after_the_private_check_is_never_read(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (root / "alias.toml").symlink_to("benchhand.toml")
    swapping_after_resolution(monkeypatch, root / "alias.toml", ".git/config")

    result = call(root, {"path": "alias.toml"})

    assert shown(result)["payload"] == {
        "path": "alias.toml",
        "text": PROJECT,
        "sha256": sha256_of(PROJECT),
        **whole(PROJECT),
    }
    assert "not-for-the-record" not in json.dumps(shown(result))


def test_the_path_is_resolved_once_for_the_check_the_read_and_the_report(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (root / "alias.toml").symlink_to("benchhand.toml")
    resolved = swapping_after_resolution(monkeypatch, root / "alias.toml", "benchhand.toml")
    real = Path.resolve
    resolutions: list[str] = []

    def counting(self: Path, strict: bool = False) -> Path:
        if self.name == "alias.toml":
            resolutions.append(str(self))
        return real(self, strict)

    monkeypatch.setattr(Path, "resolve", counting)

    call(root, {"path": "alias.toml"})

    assert (resolved, len(resolutions)) == (["alias.toml"], 1)


# Files that can't be returned


def test_a_missing_project_file_is_an_error_with_no_payload(root: Path) -> None:
    result = call(root, {"path": "requirements.toml"})

    assert result.status == EnvelopeStatus.error
    assert [(f.code, f.path, f.message) for f in result.findings] == [
        ("record.missing", "requirements.toml", "requirements.toml doesn't exist")
    ]
    assert "payload" not in shown(result)


def test_a_folder_is_refused_as_m1_4s_loaders_refuse_it(root: Path) -> None:
    """The read is M1.4's bounded one, so a refusal is the one its loaders give for the same path."""
    result = call(root, {"path": "parts"})

    assert [(f.code, f.message) for f in result.findings] == [
        ("record.path_refused", "parts isn't a regular file: a folder or another special file has its name")
    ]
    loaded = read_text(root, "parts")
    assert isinstance(loaded, Finding)
    assert [finding.model_dump() for finding in result.findings] == [loaded.model_dump()]
    assert "payload" not in shown(result)


def test_an_empty_file_is_the_empty_text(root: Path) -> None:
    """M1.4's loaders refuse an empty file as record.empty; record.read returns it as written."""
    (root / "notes.md").write_bytes(b"")

    result = call(root, {"path": "notes.md"})

    assert (result.status, shown(result)["payload"]) == (
        EnvelopeStatus.ok,
        {"path": "notes.md", "text": "", "sha256": sha256_of(""), **whole("")},
    )


def test_a_file_that_isnt_utf8_text_is_unreadable(root: Path) -> None:
    (root / "assets/fonts").mkdir(parents=True)
    (root / "assets/fonts/base.ttf").write_bytes(b"\xff\xfe\x00binary")

    result = call(root, {"path": "assets/fonts/base.ttf"})

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["record.unreadable"])
    assert "payload" not in shown(result)


def test_a_link_loop_is_unreadable(root: Path) -> None:
    os.symlink("loop.toml", root / "loop.toml")

    result = call(root, {"path": "loop.toml"})

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["record.unreadable"])


def test_a_file_past_the_text_bound_is_too_large_and_unread(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(record_read, "CAP_BYTES", 16)

    result = call(root, {"path": "benchhand.toml"})

    assert [(f.code, f.path) for f in result.findings] == [("record.too_large", "benchhand.toml")]
    assert "payload" not in shown(result)


def test_a_link_to_a_file_past_the_bound_is_too_large_by_the_path_given(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (root / "alias.toml").symlink_to("benchhand.toml")
    monkeypatch.setattr(record_read, "CAP_BYTES", 16)

    aliased = call(root, {"path": "alias.toml"})

    assert [(f.code, f.path) for f in aliased.findings] == [("record.too_large", "alias.toml")]
    assert "payload" not in shown(aliased)


def test_a_call_with_no_project_is_an_error(tmp_path: Path) -> None:
    result = call(None, {"path": "benchhand.toml"}, state=tmp_path / "state")

    assert result.status == EnvelopeStatus.error
    assert [(f.code, f.message) for f in result.findings] == [
        ("flow.migration.no_project", "the call names no project, so there is no record to read")
    ]


# Pages (bead bhn-j971k)

LARGE = "# a note: Ø ±0.05, € — 🔩\n" * 2000


def test_a_range_that_fits_the_bound_is_that_page_with_no_warning(root: Path) -> None:
    (root / "notes.md").write_bytes(LARGE.encode())
    size = len(LARGE.encode())

    result = call(root, {"path": "notes.md", "offset": 0, "length": 500})

    payload = shown(result)["payload"]
    assert (result.status, result.findings, result.next_actions) == (EnvelopeStatus.ok, [], [])
    assert (payload["offset"], payload["total_size"], payload["sha256"]) == (0, size, sha256_of(LARGE))
    assert payload["text"].encode() == LARGE.encode()[: payload["length"]]
    assert 497 <= payload["length"] <= 500 and payload["next_offset"] == payload["length"]


def test_a_length_under_the_first_character_is_refused_not_overrun(root: Path) -> None:
    (root / "notes.md").write_bytes("A🔩B".encode())

    short = call(root, {"path": "notes.md", "offset": 1, "length": 1})
    fits = call(root, {"path": "notes.md", "offset": 1, "length": 4})

    assert (short.status, codes(short), "payload" in shown(short)) == (
        EnvelopeStatus.error,
        ["record.read_range"],
        False,
    )
    assert "pass length 4 or more" in short.findings[0].message
    payload = shown(fits)["payload"]
    assert (fits.status, payload["text"], payload["offset"], payload["length"], payload["next_offset"]) == (
        EnvelopeStatus.ok,
        "🔩",
        1,
        4,
        5,
    )


def test_one_declared_limit_bounds_the_reader_and_every_byte_count_of_the_wire() -> None:
    schemas = (RecordReadInput.model_json_schema(), RecordReadPayload.model_json_schema())
    maxima = {
        field["maximum"]
        for schema in schemas
        for field in (
            option for each in schema["properties"].values() for option in (each, *each.get("anyOf", []))
        )
        if "maximum" in field
    }

    assert maxima == {TOML_CAP_BYTES}


def test_off_the_mcp_surface_a_file_past_the_bound_reads_whole(root: Path) -> None:
    (root / "notes.md").write_bytes(LARGE.encode())

    result = call(root, {"path": "notes.md"}, surface=Surface.cli)

    assert (result.status, codes(result)) == (EnvelopeStatus.ok, [])
    assert shown(result)["payload"] == {
        "path": "notes.md",
        "text": LARGE,
        "sha256": sha256_of(LARGE),
        **whole(LARGE),
    }


def test_the_stamp_of_a_page_names_the_whole_files_digest(root: Path) -> None:
    (root / "notes.md").write_bytes(LARGE.encode())

    result = call(root, {"path": "notes.md", "offset": 0, "length": 100})

    inputs = shown(result)["provenance"]["inputs"]
    assert [(item["path"], item["sha256"]) for item in inputs] == [("notes.md", sha256_of(LARGE))]
