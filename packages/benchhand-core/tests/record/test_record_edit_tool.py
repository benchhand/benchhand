# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``record.edit`` tool through the shipped registry, wiring and chain (design-v8.7 §5, One-path writes; bead
bhn-gp6tx.17, M2.11a) [C-29], on a copy of ``lamp-fdm`` opened in the repository its open created.

An edit starts from the ``sha256`` that ``record.read`` returned, and its new text passes the file's contract before
anything is written. The one-path write installs it: the replaced bytes stay in a slot under
``.benchhand/recovered/``, an editor's save since the read is ``write.conflict`` with the editor's bytes intact, and
a retry whose text is already there succeeds. ``record.edit`` creates no file, and the guide says that the agent's
own editor creates one."""

from __future__ import annotations

import functools
import hashlib
import json
import shutil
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
from benchhand_core.guide.fragments import GuidePackage, GuideReader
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
from benchhand_core.middleware.descriptors import defined_flags
from benchhand_core.project.open import Opened, open_project

REPOSITORY = Path(__file__).resolve().parents[4]
LAMP_FDM = REPOSITORY / "tests" / "fixtures" / "lamp-fdm"
FLAGS_FILE = REPOSITORY / "packages" / "benchhand" / "src" / "benchhand" / "flags.yaml"
CONTRACT = "https://benchhand.dev/contracts/record/edit.schema.json"
PART = "parts/LMP-0004/part.toml"
OLD, NEW = "knuckle_r = 9.0", "knuckle_r = 9.5"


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


@functools.cache
def _chain() -> Any:
    """The shipped chain, built once: the record tools' bodies take the project from each call's context."""
    return build_chain(_RunInputs(None), defined_flags=defined_flags(FLAGS_FILE), enabled_flags=())[1]


def call(root: Path | None, tool: str, arguments: Any) -> Envelope:
    """``tool`` through the shipped registry, wiring and chain on the ``mcp`` surface."""
    context = CallContext(
        project_root=root,
        session_id="session",
        call_id="call",
        benchhand_version="0.0.0",
        surface=Surface.mcp,
    )
    return _chain().call(tool, json.dumps(arguments).encode(), context)


def codes(envelope: Envelope) -> list[str]:
    return [finding.code for finding in envelope.findings]


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read(root: Path, path: str) -> tuple[str, str]:
    """The text and sha256 that ``record.read`` returns for ``path``."""
    result = call(root, "record.read", {"path": path})
    assert result.status is EnvelopeStatus.ok, result
    payload = result.model_dump(mode="json")["payload"]
    return payload["text"], payload["sha256"]


def edit(root: Path, path: str, start: str, text: str) -> Envelope:
    return call(root, "record.edit", {"path": path, "start": start, "text": text})


def recovered(root: Path) -> list[bytes]:
    """The bytes of every file benchhand kept under ``.benchhand/recovered/`` other than its own records, in the
    order of their slots: the init's ``benchhand.toml`` first."""
    folder = root / ".benchhand/recovered"
    return [
        each.read_bytes() for each in sorted(folder.rglob("*")) if each.is_file() and each.suffix != ".json"
    ]


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A copy of ``lamp-fdm``, opened with init in the repository the open creates."""
    folder = tmp_path_factory.mktemp("template") / "lamp"
    shutil.copytree(LAMP_FDM, folder)
    assert isinstance(open_project(folder.resolve(), init=True), Opened)
    return folder.resolve()


@pytest.fixture
def root(template: Path, tmp_path: Path) -> Path:
    """A copy of the opened template, its repository included."""
    folder = tmp_path / "lamp"
    shutil.copytree(template, folder, symlinks=True)
    return folder.resolve()


def test_record_edit_has_its_contract_in_the_mcp_view() -> None:
    registry, _chain = build_chain(
        _RunInputs(None), defined_flags=defined_flags(FLAGS_FILE), enabled_flags=()
    )
    schemas = registry.schemas("record.edit")
    assert (schemas.input.id, schemas.payload.id) == (CONTRACT, f"{CONTRACT}#/$defs/RecordEditPayload")
    assert "record.edit" in registry.view(Surface.mcp)


def test_record_read_returns_the_sha256_of_the_bytes_it_read(root: Path) -> None:
    text, digest = read(root, PART)
    assert (text.encode(), digest) == ((LAMP_FDM / PART).read_bytes(), sha256((LAMP_FDM / PART).read_bytes()))


def test_an_edit_from_the_read_installs_the_text_and_keeps_the_bytes_it_replaced(root: Path) -> None:
    text, start = read(root, PART)
    goal = text.replace(OLD, NEW)
    kept = recovered(root)

    result = edit(root, PART, start, goal)

    assert (result.status, result.findings) == (EnvelopeStatus.ok, [])
    assert result.model_dump(mode="json")["payload"] == {"path": PART, "sha256": sha256(goal.encode())}
    assert (root / PART).read_text() == goal
    assert recovered(root) == [*kept, text.encode()]


def test_an_editor_save_after_the_read_is_a_conflict_and_keeps_the_editors_bytes(root: Path) -> None:
    text, start = read(root, PART)
    editor = text.replace(OLD, "knuckle_r = 10.0").encode()
    (root / PART).write_bytes(editor)
    kept = recovered(root)

    result = edit(root, PART, start, text.replace(OLD, NEW))

    assert (result.status, codes(result)) == (EnvelopeStatus.refused, ["write.conflict"])
    [action] = result.next_actions
    assert (action.tool, action.arguments) == ("record.read", {"path": PART})
    assert (root / PART).read_bytes() == editor
    assert recovered(root) == kept


def test_a_retry_whose_text_is_already_there_succeeds(root: Path) -> None:
    text, start = read(root, PART)
    goal = text.replace(OLD, NEW)
    assert edit(root, PART, start, goal).status is EnvelopeStatus.ok

    again = edit(root, PART, start, goal)

    assert (again.status, again.findings) == (EnvelopeStatus.ok, [])
    assert (root / PART).read_text() == goal


def test_a_text_that_breaks_the_files_contract_is_refused_and_nothing_is_written(root: Path) -> None:
    text, start = read(root, PART)

    result = edit(root, PART, start, text.replace('supply = "make"', 'supply = "borrow"'))

    assert (result.status, {(each.code, each.path) for each in result.findings}) == (
        EnvelopeStatus.error,
        {("record.schema", PART)},
    )
    assert "/supply" in {each.pointer for each in result.findings}
    assert (root / PART).read_bytes() == (LAMP_FDM / PART).read_bytes()


def test_a_value_no_version_can_hold_is_refused_and_nothing_is_written(root: Path) -> None:
    text, start = read(root, PART)

    result = edit(root, PART, start, text.replace(OLD, f"knuckle_r = {2**60}"))

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["save.invalid"])
    assert (root / PART).read_bytes() == (LAMP_FDM / PART).read_bytes()


def test_a_file_that_is_gone_is_record_missing_and_no_file_is_created(root: Path) -> None:
    text, start = read(root, "materials.toml")
    (root / "materials.toml").unlink()

    result = edit(root, "materials.toml", start, text)

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["record.missing"])
    assert not (root / "materials.toml").exists()


@pytest.mark.parametrize(
    "path", ["spec.md", "parts/LMP-0004/model.py", "decisions/DR-001-print.md", ".git/config"]
)
def test_a_file_with_no_contract_or_a_decision_is_not_edited(root: Path, path: str) -> None:
    before = (root / path).read_bytes() if (root / path).exists() else None

    result = edit(root, path, sha256(b""), "anything\n")

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["record.edit_unsupported"])
    assert ((root / path).read_bytes() if (root / path).exists() else None) == before


def test_an_edit_of_benchhand_toml_keeps_the_project_id(root: Path) -> None:
    text, start = read(root, "benchhand.toml")
    retitled = text.replace('title = "Lamp arm"', 'title = "Desk lamp"')
    other = retitled.replace("[project]\n", '[project]\nid = "01JH0000000000000000000000"\n', 1)
    [own] = [line for line in text.splitlines() if line.startswith("id = ")]

    refused = edit(
        root, "benchhand.toml", start, "\n".join(line for line in other.splitlines() if line != own)
    )
    kept = edit(root, "benchhand.toml", start, retitled)

    assert (refused.status, codes(refused)) == (EnvelopeStatus.error, ["record.project_id_changed"])
    assert (kept.status, kept.findings) == (EnvelopeStatus.ok, [])
    assert (root / "benchhand.toml").read_text() == retitled


def test_an_edit_in_a_folder_no_open_recorded_writes_nothing(tmp_path: Path) -> None:
    folder = tmp_path / "lamp"
    shutil.copytree(LAMP_FDM, folder)
    data = (folder / PART).read_bytes()

    result = edit(folder.resolve(), PART, sha256(data), data.decode().replace(OLD, NEW))

    assert result.status is EnvelopeStatus.error
    assert codes(result) == ["project.not_found"]
    assert (folder / PART).read_bytes() == data


def test_the_guide_says_the_agents_own_editor_creates_a_new_file() -> None:
    note = GuideReader(GuidePackage.shipped(), lambda _read: None).tool_note("record.edit")
    assert (
        "Your own editor creates a new file, such as a new part's `part.toml`, since `record.edit` changes only a "
        "file that exists."
    ) in note
