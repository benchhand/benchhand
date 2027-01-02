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

import ctypes
import errno
import functools
import hashlib
import json
import os
import re
import shutil
import signal
from collections.abc import Callable, Mapping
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
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.open import Opened, Refused, open_project
from benchhand_core.project.store import new_ulid
from benchhand_core.storage import atomic
from project.plan_support import intent_exists, killed_at, slot_bytes, two_paths
from project.save_support import saved, two_projects
from repo_support import CHECKOUT

REPOSITORY = CHECKOUT
LAMP_FDM = REPOSITORY / "tests" / "fixtures" / "lamp-fdm"
FLAGS_FILE = REPOSITORY / "packages" / "benchhand" / "src" / "benchhand" / "flags.json"
CONTRACT = "https://benchhand.dev/contracts/record/edit.schema.json"
PART = "parts/LMP-0004/part.toml"
OLD, NEW = "knuckle_r = 9.0", "knuckle_r = 9.5"
# The child of a fork runs only code the test process has already imported, and xdist's threads hold no lock it
# takes, so the fork warning of a multi-threaded process doesn't apply.
pytestmark = pytest.mark.filterwarnings("ignore:This process .* is multi-threaded:DeprecationWarning")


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


def _prefixed(text: str, size: int) -> str:
    """``text``, the file an open made, with a ``[git] tag_prefix`` of ``size`` characters in its ``[git]`` table."""
    assert "[git]\n" in text
    return text.replace("[git]\n", f'[git]\ntag_prefix = "{"p" * size}"\n', 1)


def test_an_edit_sets_a_new_tag_prefix_of_at_most_218_bytes_and_refuses_one_of_219(root: Path) -> None:
    """A new prefix leaves a version name of 32 room in a tag of 250 bytes; the next test covers one held already."""
    text, start = read(root, "benchhand.toml")

    refused = edit(root, "benchhand.toml", start, _prefixed(text, 219))
    kept = edit(root, "benchhand.toml", start, _prefixed(text, 218))

    assert (refused.status, codes(refused)) == (EnvelopeStatus.error, ["record.tag_prefix_too_long"])
    assert "219 bytes, past the 218" in refused.findings[0].message
    assert (kept.status, kept.findings) == (EnvelopeStatus.ok, [])
    assert ("p" * 218) in (root / "benchhand.toml").read_text()


def test_an_edit_that_leaves_a_long_tag_prefix_the_file_holds_already_is_written(root: Path) -> None:
    """Reading is tolerant: a prefix of 219 characters was valid before any limit, so an edit of something else in
    the file keeps it, and one that shortens it is written."""
    text, start = read(root, "benchhand.toml")
    long = _prefixed(text, 219)
    (root / "benchhand.toml").write_text(long)
    _, held = read(root, "benchhand.toml")

    retitled = edit(root, "benchhand.toml", held, long.replace('title = "Lamp arm"', 'title = "Desk lamp"'))
    _, held = read(root, "benchhand.toml")
    shortened = edit(root, "benchhand.toml", held, long.replace("p" * 219, "p" * 10))

    assert [(each.status, each.findings) for each in (retitled, shortened)] == [(EnvelopeStatus.ok, [])] * 2


def test_an_edit_in_a_folder_no_open_recorded_writes_nothing(tmp_path: Path) -> None:
    folder = tmp_path / "lamp"
    shutil.copytree(LAMP_FDM, folder)
    data = (folder / PART).read_bytes()

    result = edit(folder.resolve(), PART, sha256(data), data.decode().replace(OLD, NEW))

    assert result.status is EnvelopeStatus.error
    assert codes(result) == ["project.not_found"]
    assert (folder / PART).read_bytes() == data


def test_the_guide_says_the_agents_own_editor_creates_a_new_file() -> None:
    note = GuideReader(GuidePackage.shipped(), lambda _read: None, ()).tool_note("record.edit")
    assert (
        "Your own editor creates a new file, such as a new part's `part.toml`, since `record.edit` changes only a "
        "file that exists."
    ) in note


# --- the edit under concurrent change and kills ------------------------------------------------------------------


def _at(point: str, action: Callable[[], object]) -> Callable[[str], None]:
    """A fault hook that runs ``action`` once, the first time the edit crosses ``point``."""
    done: list[str] = []

    def hook(name: str) -> None:
        if name == point and not done:
            done.append(name)
            action()

    return hook


def _killed_edit(root: Path, path: str, start: str, text: str, point: str) -> None:
    """``record.edit`` through the shipped chain in a forked child that stops itself with SIGKILL at ``point``."""
    pid = os.fork()
    if pid == 0:

        def kill(name: str) -> None:
            if name == point:
                os.kill(os.getpid(), signal.SIGKILL)

        try:
            with fault_hook(kill):
                edit(root, path, start, text)
        finally:
            os._exit(1)
    _, status = os.waitpid(pid, 0)
    assert os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL, status


def _no_rename(monkeypatch: pytest.MonkeyPatch) -> None:
    """A file system that refuses the no-replace rename's flag, so the goal is installed by a link."""

    def rename(src_fd: int, src: bytes, dst_fd: int, dst: bytes) -> int:
        ctypes.set_errno(errno.EINVAL)
        return -1

    monkeypatch.setattr(atomic, "_load_rename_new", lambda: rename)


def _tmp_writes(root: Path) -> list[Path]:
    return sorted((root / ".benchhand" / "tmp").glob("write-*"))


def _opened(result: Opened | Refused) -> Opened:
    assert isinstance(result, Opened), result
    return result


def test_a_file_deleted_as_the_edit_moves_it_aside_is_record_missing_and_never_recreated(root: Path) -> None:
    text, start = read(root, "materials.toml")
    kept = recovered(root)
    unlink = _at("slot.made", (root / "materials.toml").unlink)

    with fault_hook(unlink):
        result = edit(root, "materials.toml", start, text.replace('"PETG"', '"PET-G"'))

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["record.missing"])
    assert not (root / "materials.toml").exists()
    assert recovered(root) == kept
    assert _tmp_writes(root) == []


@pytest.mark.parametrize("install", ["rename", "link"])
def test_a_file_deleted_after_a_killed_edit_installed_it_stays_deleted_on_the_reopen(
    root: Path, monkeypatch: pytest.MonkeyPatch, install: str
) -> None:
    """The kill came after the install, so the reopen finds the plan finished: the user's deletion stands, and the
    bytes the edit replaced stay in their slot."""
    if install == "link":
        _no_rename(monkeypatch)
    text, start = read(root, PART)
    _killed_edit(root, PART, start, text.replace(OLD, NEW), "installed")
    (root / PART).unlink()

    opened = _opened(open_project(root))

    assert not (root / PART).exists()
    assert text.encode() in recovered(root)
    assert "write.conflict" not in [finding.code for finding in opened.findings]
    assert _tmp_writes(root) == []


def _linked_aside(folder: Path, outside: Path) -> None:
    """A checkout that moves ``folder`` aside and puts a link to the empty folder ``outside`` at its name."""
    os.rename(folder, folder.with_name(f"{folder.name}.aside"))
    os.symlink(outside, folder)


def test_a_parent_folder_swapped_for_a_link_after_the_check_is_path_outside_and_writes_nothing_there(
    root: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    text, start = read(root, PART)

    with fault_hook(_at("checked", lambda: _linked_aside(root / "parts/LMP-0004", outside))):
        result = edit(root, PART, start, text.replace(OLD, NEW))

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["write.path_outside"])
    assert list(outside.iterdir()) == []
    assert text.encode() in recovered(root)


def test_a_parent_folder_swapped_for_a_link_after_a_killed_edit_is_left_alone_by_the_reopen(
    root: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    text, start = read(root, PART)
    _killed_edit(root, PART, start, text.replace(OLD, NEW), "checked")
    _linked_aside(root / "parts/LMP-0004", outside)

    reopened = open_project(root)

    assert isinstance(reopened, Refused)
    assert reopened.finding.code == "write.path_outside"
    assert list(outside.iterdir()) == []
    assert text.encode() in recovered(root)
    assert len(_tmp_writes(root)) == 1  # the plan waits for the folder to be a real one again


def test_a_linked_tmp_folder_stages_no_plan_or_goal_outside_the_project(root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "sentinel").write_bytes(b"not benchhand's\n")
    tmp = root / ".benchhand" / "tmp"
    if tmp.exists():
        shutil.rmtree(tmp)
    os.symlink(outside, tmp)
    text, start = read(root, PART)

    result = edit(root, PART, start, text.replace(OLD, NEW))

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["write.path_outside"])
    assert [each.name for each in outside.iterdir()] == ["sentinel"]
    assert (root / PART).read_text() == text


def test_a_project_switched_in_benchhand_toml_as_the_lock_is_taken_is_project_changed(root: Path) -> None:
    """Another project this worktree records in the same folder: the part's bytes are the same, so only the
    admission under the lock tells the two apart."""
    own = (root / "benchhand.toml").read_text()
    [own_id] = [line for line in own.splitlines() if line.startswith("id = ")]
    other = own.replace(own_id, f'id = "{new_ulid()}"')
    (root / "benchhand.toml").write_text(other)
    _opened(open_project(root))
    (root / "benchhand.toml").write_text(own)
    text, start = read(root, PART)
    kept = recovered(root)

    with fault_hook(_at("edit.locked", lambda: (root / "benchhand.toml").write_text(other))):
        result = edit(root, PART, start, text.replace(OLD, NEW))

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["project.changed"])
    assert (root / PART).read_text() == text
    assert recovered(root) == kept


def test_an_interrupted_restore_makes_an_edit_of_another_file_write_interrupted(tmp_path: Path) -> None:
    fixture = two_paths(tmp_path)
    killed_at(fixture, "intent.created")
    folder = fixture.folder
    text, start = read(folder, "benchhand.toml")
    slots = slot_bytes(folder)

    result = edit(folder, "benchhand.toml", start, f'{text}\n[machines]\nfdm = "h2d"\n')

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["write.interrupted"])
    assert (folder / "benchhand.toml").read_text() == text
    assert intent_exists(folder)
    assert slot_bytes(folder) == slots


SPLIT = "assembly/spares.toml"
SPARE = '[occurrence.spare-base]\npn = "LMP-0001"\nparent = "base_sub"\n'
REPEATED = '\n[occurrence.base]\npn = "LMP-0001"\nparent = "base_sub"\n'


def test_an_edit_of_a_split_assembly_file_that_repeats_an_id_of_another_is_refused(root: Path) -> None:
    (root / "assembly").mkdir()
    (root / SPLIT).write_text(SPARE)
    text, start = read(root, SPLIT)
    kept = recovered(root)

    result = edit(root, SPLIT, start, text + REPEATED)

    assert result.status is EnvelopeStatus.error
    assert {(each.code, each.path) for each in result.findings} == {
        ("save.invalid", "assembly.toml"),
        ("save.invalid", SPLIT),
    }
    assert all("assembly.toml" in each.message and SPLIT in each.message for each in result.findings)
    assert (root / SPLIT).read_text() == text
    assert recovered(root) == kept


def test_a_build_input_that_names_no_file_of_the_project_is_record_missing(root: Path) -> None:
    text, start = read(root, "benchhand.toml")
    kept = recovered(root)

    result = edit(
        root,
        "benchhand.toml",
        start,
        text.replace('font = "assets/fonts/base-engraving.ttf"', 'font = "assets/typo.ttf"'),
    )

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["record.missing"])
    assert (result.findings[0].path, result.findings[0].subject) == ("benchhand.toml", "font")
    assert (root / "benchhand.toml").read_text() == text
    assert recovered(root) == kept


def test_a_path_past_its_bound_is_refused_by_the_input_contract(root: Path) -> None:
    result = edit(root, f"parts/{'p' * 4096}/part.toml", sha256(b""), "x = 1\n")

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["chain.validation.argument_invalid"])
    assert (root / PART).read_bytes() == (LAMP_FDM / PART).read_bytes()


def test_an_assembly_file_whose_name_no_file_system_holds_is_refused_not_failed(root: Path) -> None:
    path = f"assembly/{'s' * 251}.toml"

    result = edit(root, path, sha256(b""), SPARE)

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["save.invalid"])
    assert not (root / "assembly").exists()


# The P1 regressions of the review of the first fixes (#1055).


@pytest.mark.parametrize(
    ("install", "point"), [("rename", "goal.renamed"), ("link", "goal.linked")], ids=["rename", "link"]
)
def test_a_file_deleted_after_a_kill_right_after_the_install_stays_deleted_on_the_reopen(
    root: Path, monkeypatch: pytest.MonkeyPatch, install: str, point: str
) -> None:
    """The kill comes right after the rename or the link that installs the edit, before the ``installed`` marker;
    the user then deletes the file. The reopen puts nothing back: the old bytes stay in their slot."""
    if install == "link":
        _no_rename(monkeypatch)
    text, start = read(root, PART)
    goal = text.replace(OLD, NEW)
    _killed_edit(root, PART, start, goal, point)
    assert (root / PART).read_text() == goal
    (root / PART).unlink()

    opened = _opened(open_project(root))

    assert not (root / PART).exists()
    assert text.encode() in recovered(root)
    assert "write.conflict" not in [finding.code for finding in opened.findings]
    assert _tmp_writes(root) == []


def test_a_part_folder_removed_as_the_edit_checks_the_old_bytes_is_not_made_again(root: Path) -> None:
    """``record.edit`` only replaces a file that exists: a folder removed after the file was moved aside isn't made
    again, and the bytes the file held stay in the slot the reply names."""
    text, start = read(root, PART)
    folder = root / "parts/LMP-0004"

    with fault_hook(_at("checked", lambda: shutil.rmtree(folder))):
        result = edit(root, PART, start, text.replace(OLD, NEW))

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["record.missing", "write.not_restored"])
    assert ".benchhand/recovered/" in result.findings[1].message
    assert not folder.exists()
    assert text.encode() in recovered(root)
    assert _tmp_writes(root) == []


@pytest.mark.parametrize("point", ["checked", "displaced"], ids=["checked", "editor-wrote-into-the-slot"])
def test_a_part_folder_removed_after_a_killed_edit_is_not_made_again_by_the_reopen(
    root: Path, point: str
) -> None:
    """Killed with the file moved aside, then the part folder is removed. Before its check, an editor's write
    through a descriptor it held makes the slot differ from start, which the reopen's check puts back: into no
    folder it would make again."""
    text, start = read(root, PART)
    folder = root / "parts/LMP-0004"
    held = os.open(root / PART, os.O_WRONLY | os.O_APPEND)
    _killed_edit(root, PART, start, text.replace(OLD, NEW), point)
    os.write(held, b"# an editor's note\n" if point == "displaced" else b"")
    os.close(held)
    shutil.rmtree(folder)

    opened = _opened(open_project(root))

    assert [finding.code for finding in opened.findings] == ["write.not_restored"]
    assert not folder.exists()
    kept = text.encode() + (b"# an editor's note\n" if point == "displaced" else b"")
    assert kept in recovered(root)
    assert _tmp_writes(root) == []


def test_a_checkout_that_switches_the_project_after_the_plan_is_staged_is_project_changed(root: Path) -> None:
    """The checkout comes after the admission under the lock, once the plan is staged; the write's recheck, before
    anything moves, finds it."""
    own = (root / "benchhand.toml").read_text()
    [own_id] = [line for line in own.splitlines() if line.startswith("id = ")]
    other = own.replace(own_id, f'id = "{new_ulid()}"')
    (root / "benchhand.toml").write_text(other)
    _opened(open_project(root))
    (root / "benchhand.toml").write_text(own)
    text, start = read(root, PART)
    kept = recovered(root)

    with fault_hook(_at("plan.synced", lambda: (root / "benchhand.toml").write_text(other))):
        result = edit(root, PART, start, text.replace(OLD, NEW))

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["project.changed"])
    assert (root / PART).read_text() == text
    assert recovered(root) == kept
    assert _tmp_writes(root) == []


def test_a_split_file_saved_with_the_same_id_after_the_plan_is_staged_refuses_the_edit(root: Path) -> None:
    """Another split assembly file, saved once the edit's plan is staged, declares the occurrence the edit adds:
    the write's recheck judges the assembly again before anything moves."""
    (root / "assembly").mkdir()
    (root / SPLIT).write_text(SPARE)
    text, start = read(root, SPLIT)
    added = '\n[occurrence.spare-two]\npn = "LMP-0001"\nparent = "base_sub"\n'
    other = root / "assembly" / "more.toml"
    kept = recovered(root)

    with fault_hook(_at("plan.synced", lambda: other.write_text(added.lstrip()))):
        result = edit(root, SPLIT, start, text + added)

    assert result.status is EnvelopeStatus.error
    [finding] = result.findings
    named = f"{finding.path}: {finding.message}"
    assert finding.code == "save.invalid"
    assert SPLIT in named and "assembly/more.toml" in named
    assert (root / SPLIT).read_text() == text
    assert recovered(root) == kept
    assert _tmp_writes(root) == []


def test_a_build_input_naming_a_file_a_save_never_captures_is_record_missing(root: Path) -> None:
    """``assets/.DS_Store`` is a file of the project folder, and capture's rules leave it out as OS junk, so no
    save could hash it as an input."""
    (root / "assets/.DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1")
    text, start = read(root, "benchhand.toml")

    result = edit(
        root,
        "benchhand.toml",
        start,
        text.replace('font = "assets/fonts/base-engraving.ttf"', 'font = "assets/.DS_Store"'),
    )

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["record.missing"])
    assert (result.findings[0].path, result.findings[0].subject) == ("benchhand.toml", "font")
    assert (root / "benchhand.toml").read_text() == text


def test_a_text_nested_past_the_depth_bound_is_refused_for_its_depth(root: Path) -> None:
    """The depth is checked before the walk for values no version can hold, which copies a key path per level."""
    text, start = read(root, PART)
    deep = "x = " + "[" * 80 + f"{2**60}" + "]" * 80 + "\n"

    result = edit(root, PART, start, text.replace("[parameters]\n", f"[parameters]\n{deep}", 1))

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["record.schema"])
    assert "deeper than 64 levels" in result.findings[0].message
    assert (root / PART).read_text() == text


# --- [git] tag_prefix is checked when it is written (bead bhn-9us1z) -----------------------------------------------


def _prefix_edit(folder: Path, prefix: str) -> Envelope:
    """``record.edit`` of ``benchhand.toml`` in ``folder`` that sets ``[git] tag_prefix`` to ``prefix``."""
    text, start = read(folder, "benchhand.toml")
    line = f'tag_prefix = "{prefix}"'
    if re.search(r"^tag_prefix = .*$", text, re.MULTILINE):
        goal = re.sub(r"^tag_prefix = .*$", line, text, flags=re.MULTILINE)
    elif "[git]\n" in text:
        goal = text.replace("[git]\n", f"[git]\n{line}\n", 1)
    else:
        goal = f"{text}\n[git]\n{line}\n"
    return edit(folder, "benchhand.toml", start, goal)


@pytest.mark.parametrize("prefix", [".hidden", "a..b"])
def test_a_tag_prefix_git_refuses_is_refused_at_the_edit_and_nothing_is_written(
    root: Path, prefix: str
) -> None:
    before = (root / "benchhand.toml").read_bytes()

    result = _prefix_edit(root, prefix)

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["git.tag_prefix_invalid"])
    assert (root / "benchhand.toml").read_bytes() == before


@pytest.mark.parametrize("prefix", ["v", "v1"])
def test_a_tag_prefix_that_overlaps_another_projects_is_refused_at_the_edit(
    tmp_path: Path, prefix: str
) -> None:
    a, b = two_projects(tmp_path, "w")
    assert saved(a.save("first")).tag == "v0.1.0"  # A's version line, under the default prefix
    before = (b.folder / "benchhand.toml").read_bytes()

    result = _prefix_edit(b.folder, prefix)

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["git.tag_prefix_conflict"])
    assert (b.folder / "benchhand.toml").read_bytes() == before


def test_a_tag_prefix_is_refused_for_a_foreign_tag_that_is_exactly_its_first_version(tmp_path: Path) -> None:
    """``v2`` and a version ``0.0.0`` make ``v20.0.0``, the tag of A's explicit version ``20.0.0`` under ``v``: a
    save of B would refuse it, so the edit does, though a save never counts the exact name it is about to make."""
    a, b = two_projects(tmp_path, "w")
    assert saved(a.save("first", version="20.0.0")).tag == "v20.0.0"
    before = (b.folder / "benchhand.toml").read_bytes()

    result = _prefix_edit(b.folder, "v2")

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["git.tag_prefix_conflict"])
    assert result.findings[0].subject == "v20.0.0"
    assert (b.folder / "benchhand.toml").read_bytes() == before


def test_a_tag_prefix_no_other_tag_shares_is_written(tmp_path: Path) -> None:
    a, b = two_projects(tmp_path, "w")
    assert saved(a.save("first")).tag == "v0.1.0"

    result = _prefix_edit(b.folder, "x")

    assert (result.status, result.findings) == (EnvelopeStatus.ok, [])
    assert 'tag_prefix = "x"' in (b.folder / "benchhand.toml").read_text()


def test_a_project_whose_prefix_overlaps_from_before_still_opens_and_takes_other_edits(
    tmp_path: Path,
) -> None:
    a, b = two_projects(tmp_path, "v")  # B's prefix overlaps A's, as an earlier benchhand allowed
    assert saved(a.save("first")).tag == "v0.1.0"
    assert isinstance(open_project(b.folder), Opened)
    text, start = read(b.folder, "benchhand.toml")

    result = edit(b.folder, "benchhand.toml", start, text.replace('title = "Bracket"', 'title = "Renamed"'))

    assert (result.status, result.findings) == (EnvelopeStatus.ok, [])
    written = (b.folder / "benchhand.toml").read_text()
    assert 'title = "Renamed"' in written and 'tag_prefix = "v"' in written


JOINT = "[joint.j-003]"
"""A joint the lamp's ``assembly.toml`` holds, renamed by the edits below."""


def _long_joint(size: int) -> str:
    return f"[joint.j{'x' * (size - 1)}]"


def test_an_edit_that_adds_an_id_a_build_output_can_t_hold_is_refused_and_nothing_is_written(
    root: Path,
) -> None:
    """A subassembly, occurrence or joint id holds 64 characters in the export tree and the FreeCAD document. The
    record reads a longer one, so the edit is judged by what it adds: the value is named with its field, limit and
    size (bead bhn-lryp0)."""
    text, start = read(root, "assembly.toml")

    result = edit(root, "assembly.toml", start, text.replace(JOINT, _long_joint(65)))

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["record.over_limit"])
    [found] = result.findings
    assert found.pointer is not None
    assert found.pointer.startswith("/joint/jxx")
    assert "the joint id" in found.message
    assert "has 65 characters, and at most 64 can be written" in found.message
    assert (root / "assembly.toml").read_bytes() == (LAMP_FDM / "assembly.toml").read_bytes()


def test_an_edit_that_adds_an_id_of_the_limit_is_written(root: Path) -> None:
    text, start = read(root, "assembly.toml")

    result = edit(root, "assembly.toml", start, text.replace(JOINT, _long_joint(64)))

    assert (result.status, result.findings) == (EnvelopeStatus.ok, [])


def test_a_project_saved_with_an_id_past_the_limit_is_still_edited_and_the_id_can_be_fixed(
    root: Path,
) -> None:
    """The project opens and reads with the over-limit id and an edit elsewhere in its file goes through. A rename to
    another id past the limit is a new value past it, and is refused; the rename to the limit is the fix."""
    text_of = (root / "assembly.toml").read_text().replace(JOINT, _long_joint(70))
    (root / "assembly.toml").write_text(text_of)
    assert isinstance(open_project(root), Opened)
    text, start = read(root, "assembly.toml")
    assert text == text_of

    elsewhere = edit(root, "assembly.toml", start, text.replace('title = "Lamp arm"', 'title = "Lamp arm 2"'))
    text, start = read(root, "assembly.toml")
    renamed = edit(root, "assembly.toml", start, text.replace(_long_joint(70), _long_joint(66)))
    fixed = edit(root, "assembly.toml", start, text.replace(_long_joint(70), _long_joint(64)))

    assert [(each.status, codes(each)) for each in (elsewhere, renamed, fixed)] == [
        (EnvelopeStatus.ok, []),
        (EnvelopeStatus.error, ["record.over_limit"]),
        (EnvelopeStatus.ok, []),
    ]
    assert _long_joint(64) in (root / "assembly.toml").read_text()


def test_a_rename_to_another_id_past_the_limit_is_refused_though_both_ids_are_too_long_to_name_in_a_pointer(
    root: Path,
) -> None:
    """Two ids of 300 characters are two values: the edit is judged by the id, not by the pointer a finding shows, which
    names only the table for an id that long (PR #1783 r1, P1)."""
    old, other = _long_joint(300), f"[joint.k{'x' * 299}]"
    (root / "assembly.toml").write_text((root / "assembly.toml").read_text().replace(JOINT, old))
    before = (root / "assembly.toml").read_bytes()
    text, start = read(root, "assembly.toml")

    result = edit(root, "assembly.toml", start, text.replace(old, other))

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["record.over_limit"])
    assert (root / "assembly.toml").read_bytes() == before


def test_an_id_past_the_limit_is_repaired_while_a_longer_one_stays(root: Path) -> None:
    """With a joint id of 400 characters and another of 300, the edit that shortens only the second goes through: the
    longer id is the same value it was, and not a worse one than the last id of the table (PR #1783 r1, P1)."""
    other = "[joint.j-007]"
    text_of = (
        (root / "assembly.toml")
        .read_text()
        .replace(JOINT, _long_joint(400))
        .replace(other, _long_joint(300).replace("[joint.j", "[joint.k"))
    )
    (root / "assembly.toml").write_text(text_of)
    text, start = read(root, "assembly.toml")

    result = edit(
        root,
        "assembly.toml",
        start,
        text.replace(_long_joint(300).replace("[joint.j", "[joint.k"), "[joint.k-007]"),
    )

    assert (result.status, result.findings) == (EnvelopeStatus.ok, [])
    assert _long_joint(400) in (root / "assembly.toml").read_text()


def test_a_value_already_past_its_limit_can_be_shortened_and_not_lengthened(root: Path) -> None:
    """A subassembly title of 250 characters is read, so an edit that leaves it or shortens it goes through, while
    one that lengthens it is a new value past the limit and is refused."""
    base = 'title = "Base subassembly (base plate and pivot boss, its bushing)"'
    (root / "assembly.toml").write_text(
        (root / "assembly.toml").read_text().replace(base, f'title = "{"t" * 250}"')
    )
    text, start = read(root, "assembly.toml")

    shorter = edit(root, "assembly.toml", start, text.replace("t" * 250, "t" * 210))
    longer = edit(root, "assembly.toml", start, text.replace("t" * 250, "t" * 251))
    text, start = read(root, "assembly.toml")
    fixed = edit(root, "assembly.toml", start, text.replace("t" * 210, "t" * 200))

    assert [(each.status, codes(each)) for each in (shorter, longer, fixed)] == [
        (EnvelopeStatus.ok, []),
        (EnvelopeStatus.error, ["record.over_limit"]),
        (EnvelopeStatus.ok, []),
    ]


def test_an_edit_that_adds_a_machine_id_the_plates_can_t_name_is_refused(root: Path) -> None:
    """``[machines]`` of ``benchhand.toml`` names the machine a plate is printed on, and a plate's name holds a machine
    id of 64 characters (bead bhn-vj7aq); the config reads a longer one, and its write is refused."""
    text, start = read(root, "benchhand.toml")

    refused = edit(root, "benchhand.toml", start, text.replace('fdm = "h2d"', f'fdm = "{"m" * 65}"'))
    allowed = edit(root, "benchhand.toml", start, text.replace('fdm = "h2d"', f'fdm = "{"m" * 64}"'))

    assert (refused.status, codes(refused)) == (EnvelopeStatus.error, ["record.over_limit"])
    assert [each.pointer for each in refused.findings] == ["/machines/fdm"]
    assert "has 65 characters, and at most 64" in refused.findings[0].message
    assert (allowed.status, allowed.findings) == (EnvelopeStatus.ok, [])


@pytest.mark.parametrize(
    ("old", "new", "field"),
    [
        (
            "[parameters]\n",
            "[parameters]\n" + "".join(f"extra_{n} = 1.0\n" for n in range(1001)),
            "count of parameters",
        ),
        ('material = "petg"', f'material = "{"m" * 129}"', "material id"),
        ("[hints.fdm]\n", f'[inputs]\n{"p" * 129} = "font"\n\n[hints.fdm]\n', "input's model parameter"),
    ],
    ids=["parameters", "material", "input"],
)
def test_an_edit_of_a_part_that_adds_a_value_its_request_can_t_hold_is_refused(
    root: Path, old: str, new: str, field: str
) -> None:
    text, start = read(root, PART)
    assert text.count(old) == 1

    result = edit(root, PART, start, text.replace(old, new))

    assert (result.status, codes(result)) == (EnvelopeStatus.error, ["record.over_limit"])
    assert f"the {field}" in result.findings[0].message
    assert (root / PART).read_bytes() == (LAMP_FDM / PART).read_bytes()
