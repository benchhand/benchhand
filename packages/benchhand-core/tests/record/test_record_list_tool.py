# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``record.list`` tool through the shipped registry, wiring and chain (bead bhn-gwdn1, from bhn-ph5oq F7): the
files of the open project's record, each with the sha256 of its bytes, so a host with only MCP tools learns what
``record.read`` can read. The files are those a ``version.save`` captures, so the oracle of the source set is a real
save's version tree; ``complete`` is true only when nothing was left out."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import signal
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.config.limits import ResolvedLimits, resolve_limits
from benchhand_core.config.load import ConfigRead
from benchhand_core.envelope.limits import RESULT_BOUND_BYTES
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
from benchhand_core.middleware.step import ToolReport
from benchhand_core.project import onepath
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.store import new_ulid
from benchhand_core.tools import record_list, wiring
from git_support import LAMP_FDM
from project.save_support import branched, killed_at, pending
from repo_support import PACKAGES

FLAGS_FILE = PACKAGES / "benchhand" / "src" / "benchhand" / "flags.json"
PROJECT = '[project]\r\ntitle = "Desk lamp"\n# kept as written\n'
PART = 'pn = "LMP-0001"\ntitle = "Arm"\n'
CONTRACT_BASE = "https://benchhand.dev/contracts/record/list.schema.json"
FILES = [
    "benchhand.toml",
    "decisions/DR-0001.md",
    "flow.toml",
    "parts/LMP-0001/part.toml",
    "requirements.toml",
    "spec.md",
]
"""The record of the fixture: its own files, and the ``benchhand.toml`` and ``flow.toml`` the open with init wrote."""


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


def listed(envelope: Envelope) -> list[str]:
    return [entry["path"] for entry in shown(envelope)["payload"]["files"]]


def on_disk(root: Path, paths: list[str]) -> list[dict[str, str]]:
    return [{"path": path, "sha256": sha((root / path).read_bytes())} for path in paths]


def _opened_copy(source: Path, tmp_path: Path) -> Path:
    folder = tmp_path / source.name
    shutil.copytree(source, folder, symlinks=True)
    return folder.resolve()


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A v8 project opened with init in the repository the open creates, with what the record never holds: benchhand's
    own state, a release zip, editor junk and a file no save keeps."""
    project = tmp_path_factory.mktemp("template") / "project"
    (project / "parts/LMP-0001").mkdir(parents=True)
    (project / "decisions").mkdir()
    (project / "benchhand.toml").write_bytes(PROJECT.encode())
    (project / "requirements.toml").write_bytes(b"")
    (project / "spec.md").write_bytes(b"# Lamp\n")
    (project / "parts/LMP-0001/part.toml").write_bytes(PART.encode())
    (project / "decisions/DR-0001.md").write_bytes(b"---\n---\nwhy\n")
    (project / "exports").mkdir()
    (project / "exports/lamp.zip").write_bytes(b"PK")
    (project / "parts/LMP-0001/.DS_Store").write_bytes(b"junk")
    (project / "notes.txt").write_bytes(b"scratch\n")
    assert isinstance(open_project(project.resolve(), init=True), Opened)
    return project.resolve()


@pytest.fixture
def root(template: Path, tmp_path: Path) -> Path:
    """A copy of the opened template, its repository included."""
    return _opened_copy(template, tmp_path)


@pytest.fixture(scope="module")
def lamp_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A copy of ``lamp-fdm``, which a save takes, opened with init."""
    folder = tmp_path_factory.mktemp("lamp") / "lamp"
    shutil.copytree(LAMP_FDM, folder)
    assert isinstance(open_project(folder.resolve(), init=True), Opened)
    return folder.resolve()


@pytest.fixture
def lamp(lamp_template: Path, tmp_path: Path) -> Path:
    return _opened_copy(lamp_template, tmp_path)


def saved_source(root: Path) -> dict[str, str]:
    """The sha256 of each source file of the version a real ``version.save`` of ``root`` makes now, by its path: the
    version tree but for the files the save writes itself, its manifest under ``.benchhand/`` and its ``.gitignore``."""
    saved = shown(call(root, {"message": "a save", "op_id": new_ulid()}, "version.save"))
    assert saved["status"] == "ok", saved
    repo = pygit2.Repository(str(root))
    tree = repo.revparse_single(f"{saved['payload']['tag']}^{{commit}}").peel(pygit2.Tree)
    files: dict[str, str] = {}

    def walk(folder: pygit2.Tree, base: str) -> None:
        for entry in folder:
            path = f"{base}{entry.name}"
            if isinstance(entry, pygit2.Tree):
                walk(entry, f"{path}/")
            elif not path.startswith(".benchhand/") and path != ".gitignore":
                files[path] = sha(repo[entry.id].peel(pygit2.Blob).data)

    walk(tree, "")
    return files


def listed_source(root: Path) -> tuple[dict[str, str], object]:
    """The files ``record.list`` names, by path, but for the ``.gitignore`` a save rewrites, and its ``complete``."""
    result = shown(call(root, {}))
    assert result["status"] == "ok", result
    files = {
        entry["path"]: entry["sha256"]
        for entry in result["payload"]["files"]
        if entry["path"] != ".gitignore"
    }
    return files, result["payload"].get("complete")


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
        "files": on_disk(root, FILES),
        "total": len(FILES),
        "complete": True,
        "inventory_complete": True,
    }


def test_every_listed_path_reads_with_record_read_to_the_listed_sha256(root: Path) -> None:
    for entry in shown(call(root, {}))["payload"]["files"]:
        read = shown(call(root, {"path": entry["path"]}, "record.read"))

        assert read["status"] == "ok"
        assert read["payload"]["sha256"] == entry["sha256"]


def test_record_list_names_what_a_save_captures_of_a_real_project(lamp: Path) -> None:
    listed, complete = listed_source(lamp)

    assert listed == saved_source(lamp)
    assert complete is True


def test_an_ignored_glob_match_is_left_out_and_an_ignored_named_path_kept_as_a_save_does(lamp: Path) -> None:
    (lamp / "lib").mkdir()
    (lamp / "lib/helper.py").write_bytes(b"x = 1\n")
    (lamp / "lib/scratch.py").write_bytes(b"y = 2\n")
    (lamp / ".gitignore").write_bytes(b"lib/scratch.py\nparts/LMP-0001/part.toml\n")

    listed, complete = listed_source(lamp)

    assert "lib/scratch.py" not in listed
    assert {"lib/helper.py", "parts/LMP-0001/part.toml"} <= set(listed)
    assert listed == saved_source(lamp)
    assert complete is True


def test_a_rule_only_the_last_save_holds_still_lists_its_files_with_their_current_digest(lamp: Path) -> None:
    config = (lamp / "benchhand.toml").read_bytes()
    (lamp / "benchhand.toml").write_bytes(config + b'\n[source]\nextra = ["jigs/**"]\n')
    (lamp / "jigs").mkdir()
    (lamp / "jigs/clamp.step").write_bytes(b"ISO-10303-21; first\n")
    saved_source(lamp)
    (lamp / "benchhand.toml").write_bytes(config)
    (lamp / "jigs/clamp.step").write_bytes(b"ISO-10303-21; edited\n")

    listed, complete = listed_source(lamp)

    assert listed.get("jigs/clamp.step") == sha(b"ISO-10303-21; edited\n")
    assert listed == saved_source(lamp)
    assert complete is True


def test_record_list_follows_the_source_rules_of_the_projects_config(root: Path) -> None:
    with (root / "benchhand.toml").open("ab") as config:
        config.write(b'\n[source]\nextra = ["notes.txt"]\n')

    assert "notes.txt" in listed(call(root, {}))


def test_a_binary_file_of_the_record_is_listed_with_the_digest_of_its_bytes(root: Path) -> None:
    (root / "parts/LMP-0001/model.py").write_bytes(b"\xff\xfe not text")

    files = shown(call(root, {}))["payload"]["files"]

    assert {"path": "parts/LMP-0001/model.py", "sha256": sha(b"\xff\xfe not text")} in files


def test_a_file_that_cannot_be_digested_is_named_by_a_warning_and_the_list_is_incomplete(root: Path) -> None:
    (root / "spec.md").unlink()
    (root / "spec.md").symlink_to("requirements.toml")
    with (root / "assembly.toml").open("wb") as huge:  # a project file, which a save reads under 4 MiB
        huge.truncate(4 * 1024 * 1024 + 1)

    result = call(root, {})

    assert result.status == EnvelopeStatus.ok
    assert listed(result) == [path for path in FILES if path != "spec.md"]
    assert shown(result)["payload"]["complete"] is False
    assert warned(result) == [
        ("record.too_large", "warning", "assembly.toml"),
        ("record.path_refused", "warning", "spec.md"),
    ]


def test_a_file_that_is_not_a_regular_file_is_named_by_a_warning_and_the_list_is_incomplete(
    root: Path,
) -> None:
    (root / "spec.md").unlink()
    os.mkfifo(root / "spec.md")

    result = call(root, {})

    assert "spec.md" not in listed(result)
    assert shown(result)["payload"]["complete"] is False
    assert warned(result) == [("record.path_refused", "warning", "spec.md")]


def test_a_folder_the_system_wont_list_is_named_and_the_list_is_incomplete(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (root / "lib").mkdir()
    (root / "lib/helper.py").write_bytes(b"x = 1\n")
    lib = os.stat(root / "lib").st_ino
    scandir = os.scandir

    def refused(target: Any = ".") -> Any:
        if os.stat(target).st_ino == lib:
            raise PermissionError(errno.EACCES, "Permission denied")
        return scandir(target)

    monkeypatch.setattr(os, "scandir", refused)

    result = call(root, {})

    assert result.status == EnvelopeStatus.ok
    assert listed(result) == FILES
    assert warned(result) == [("record.unreadable", "warning", "lib")]
    assert shown(result)["payload"]["complete"] is False


@pytest.mark.parametrize("path", ["parts/LMP-0001/part.toml", "lib/helper.py"], ids=["named", "glob_match"])
def test_a_folder_at_a_saved_files_path_is_refused_as_the_save_refuses_it_and_the_list_is_incomplete(
    lamp: Path, path: str
) -> None:
    (lamp / "lib").mkdir()
    (lamp / "lib/helper.py").write_bytes(b"x = 1\n")
    saved_source(lamp)
    (lamp / path).unlink()
    (lamp / path).mkdir()

    result = call(lamp, {})
    save = call(lamp, {"message": "a save", "op_id": new_ulid()}, "version.save")

    assert result.status == EnvelopeStatus.ok
    assert path not in listed(result)
    assert shown(result)["payload"]["complete"] is False
    assert warned(result) == [("record.path_refused", "warning", path)]
    assert warned(save) == [("record.path_refused", "error", path)]


def test_a_project_past_the_byte_bound_lists_the_files_it_read_and_is_incomplete(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = len((root / "benchhand.toml").read_bytes()) + len("---\n---\nwhy\n")
    monkeypatch.setattr(record_list, "MOST_BYTES", first)

    result = call(root, {})

    assert listed(result) == FILES[:2]
    assert shown(result)["payload"]["complete"] is False
    assert warned(result) == [("record.list_capped", "warning", ".")]
    assert "bytes together" in result.findings[0].message


def test_a_folder_that_is_a_link_is_never_entered(root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "part.toml").write_bytes(b"pn = 'X'\n")
    (root / "parts/LMP-0002").symlink_to(outside)

    assert "parts/LMP-0002/part.toml" not in listed(call(root, {}))


def test_a_project_past_the_file_bound_lists_the_first_files_and_is_incomplete(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(record_list, "MOST_FILES", 2)

    result = call(root, {})

    assert listed(result) == FILES[:2]
    assert shown(result)["payload"]["complete"] is False
    assert warned(result) == [("record.list_capped", "warning", ".")]
    assert "4 more were left out" in result.findings[0].message


def test_a_walk_past_the_entry_bound_is_incomplete(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(record_list, "MOST_ENTRIES", 3)

    result = call(root, {})

    assert shown(result)["payload"]["complete"] is False
    assert warned(result) == [("record.list_capped", "warning", ".")]
    assert "more files may be left out" in result.findings[0].message


def test_a_save_killed_with_the_gitignore_in_its_slot_leaves_the_list_incomplete_until_it_is_settled(
    tmp_path: Path,
) -> None:
    """A named save killed after it moved the committed ``.gitignore`` aside: the walk no longer sees the rule that
    hides ``lib/scratch.py``, so only the pending-save record says the list isn't the record. The list settles
    nothing; the next open does, and the rule hides the file again."""
    bracket = branched(tmp_path, lamp=True)
    (bracket.folder / "lib").mkdir()
    (bracket.folder / "lib/helper.py").write_bytes(b"x = 1\n")
    (bracket.folder / ".gitignore").write_bytes(b"lib/scratch.py\n")
    bracket.git("add", "-A")
    bracket.git("commit", "-qm", "a helper and an ignore rule")
    (bracket.folder / "lib/scratch.py").write_bytes(b"y = 2\n")
    killed_at(tmp_path, bracket.save, "displaced(.gitignore)")
    assert not (bracket.folder / ".gitignore").exists()

    result = call(bracket.folder, {})

    assert result.status == EnvelopeStatus.ok
    assert shown(result)["payload"]["complete"] is False
    assert ("record.write_pending", "warning", ".") in warned(result)
    assert pending(bracket.root) != []  # the list settled nothing
    bracket.open()
    after = call(bracket.folder, {})
    assert shown(after)["payload"]["complete"] is True
    assert "lib/scratch.py" not in listed(after)
    assert "lib/helper.py" in listed(after)


def _killed_edit(root: Path, path: str, text: str, point: str) -> None:
    """``record.edit`` of ``path`` through the shipped chain, in a forked child that stops itself with SIGKILL at
    the fault point ``point``."""
    pid = os.fork()
    if pid == 0:

        def kill(name: str) -> None:
            if name == point:
                os.kill(os.getpid(), signal.SIGKILL)

        try:
            with fault_hook(kill):
                start = sha((root / path).read_bytes())
                call(root, {"path": path, "start": start, "text": text}, "record.edit")
        finally:
            os._exit(1)
    _, status = os.waitpid(pid, 0)
    assert os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL, status


@pytest.mark.filterwarnings("ignore:This process .* is multi-threaded:DeprecationWarning")
def test_an_edit_killed_with_its_file_in_a_slot_leaves_the_list_incomplete_until_the_open_puts_it_back(
    root: Path,
) -> None:
    """A ``record.edit`` killed after it moved ``requirements.toml`` aside: the file is in a recovery slot, so a walk
    can't see it, and only the plan the kill left says the list isn't the record. The open puts the original back."""
    requirements = root / "requirements.toml"
    _killed_edit(root, "requirements.toml", "# none yet\n", "displaced")
    assert not requirements.exists()

    result = call(root, {})

    assert result.status == EnvelopeStatus.ok
    assert "requirements.toml" not in listed(result)
    assert shown(result)["payload"]["complete"] is False
    assert ("record.write_pending", "warning", ".") in warned(result)
    assert sorted((root / ".benchhand" / "tmp").glob("write-*")) != []  # the list settled nothing
    assert isinstance(open_project(root), Opened)
    assert requirements.read_bytes() == b""
    after = call(root, {})
    assert (listed(after), shown(after)["payload"]["complete"]) == (FILES, True)


def _plan(root: Path) -> None:
    """The ``plan.json`` of a one-path write, as a kill, or a write that still runs, leaves it."""
    plan = root / ".benchhand" / "tmp" / f"write-{new_ulid()}" / "plan.json"
    plan.parent.mkdir(parents=True)
    plan.write_bytes(b"{}")


@pytest.mark.parametrize("before", [0, 1])
def test_a_one_path_write_that_begins_during_the_walk_leaves_the_list_incomplete(
    root: Path, monkeypatch: pytest.MonkeyPatch, before: int
) -> None:
    """The check runs again after the walk, so a write whose plan appears while the files are read is seen, also
    when the check before the walk had found one already."""
    walk = record_list.source_inventory
    for _ in range(before):
        _plan(root)

    def walked(*arguments: Any) -> Any:
        found = walk(*arguments)
        _plan(root)
        return found

    monkeypatch.setattr(record_list, "source_inventory", walked)

    result = call(root, {})

    assert listed(result) == FILES
    assert shown(result)["payload"]["complete"] is False
    assert warned(result) == [("record.write_pending", "warning", ".")] * (before + 1)
    assert ("2 one-path writes" in result.findings[-1].message) is (before == 1)


def test_a_recovery_folder_the_system_wont_list_leaves_the_list_incomplete(root: Path) -> None:
    tmp = root / ".benchhand" / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    tmp.chmod(0)
    try:
        result = call(root, {})
    finally:
        tmp.chmod(0o755)

    assert listed(result) == FILES
    assert shown(result)["payload"]["complete"] is False
    assert warned(result) == [("record.write_pending", "warning", ".")]
    assert "can't be read" in result.findings[0].message


def test_a_recovery_folder_of_more_entries_than_the_bound_leaves_the_list_incomplete_unread(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(record_list, "MOST_PLANS", 3)
    tmp = root / ".benchhand" / "tmp"
    for _ in range(4):
        (tmp / f"job-{new_ulid()}").mkdir(parents=True)

    result = call(root, {})

    assert listed(result) == FILES
    assert shown(result)["payload"]["complete"] is False
    assert warned(result) == [("record.list_capped", "warning", ".")]
    assert "more than 3 entries" in result.findings[0].message


def test_a_recovery_folder_of_as_many_entries_as_the_bound_is_read_to_its_end(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(record_list, "MOST_PLANS", 3)
    tmp = root / ".benchhand" / "tmp"
    for _ in range(3):
        (tmp / f"job-{new_ulid()}").mkdir(parents=True)

    result = call(root, {})

    assert (result.findings, shown(result)["payload"]["complete"]) == ([], True)


def test_a_recovery_folder_scan_at_the_bound_asks_for_one_entry_past_it_and_no_more(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tmp = root / ".benchhand" / "tmp"
    for _ in range(10):
        (tmp / f"job-{new_ulid()}").mkdir(parents=True)
    pulled: list[str] = []
    real = os.scandir

    class Counting:
        def __init__(self, scan: Any) -> None:
            self.scan = scan

        def __enter__(self) -> Counting:
            return self

        def __exit__(self, kind: object, value: object, trace: object) -> None:
            self.scan.close()

        def __iter__(self) -> Any:
            for entry in self.scan:
                pulled.append(entry.name)
                yield entry

    monkeypatch.setattr(onepath.os, "scandir", lambda fd: Counting(real(fd)))

    with pytest.raises(onepath.TooManyEntries):
        onepath.pending_paths(root, most=3)

    assert len(pulled) == 4


@pytest.mark.parametrize("kind", ["file", "fifo"])
def test_a_file_name_with_a_backslash_is_named_by_its_subject_and_the_list_is_incomplete(
    root: Path, kind: str
) -> None:
    name = "lib/a\\b.py"
    (root / "lib").mkdir()
    if kind == "fifo":
        os.mkfifo(root / name)
    else:
        (root / name).write_bytes(b"x = 1\n")

    result = call(root, {})

    assert result.status == EnvelopeStatus.ok
    assert listed(result) == FILES
    assert shown(result)["payload"]["complete"] is False
    assert [finding.model_dump(exclude_none=True, mode="json") for finding in result.findings] == [
        {
            "code": "record.path_refused",
            "severity": "warning",
            "subject": name,
            "message": f"{name} "
            + (
                "is a FIFO, where the record keeps a file, so it isn't listed"
                if kind == "fifo"
                else "has a name the record's paths can't hold, so it isn't listed"
            ),
        }
    ]


def test_a_nested_benchhand_folder_of_source_is_listed_and_saved_with_its_current_bytes(lamp: Path) -> None:
    """Only the project's own ``.benchhand/`` is state: ``lib/vendor/.benchhand/model.py`` is source, so the list
    names its digest and the save holds those bytes in its manifest and its tagged tree."""
    path = "lib/vendor/.benchhand/model.py"
    data = b"def model():\n    return 1\n"
    (lamp / path).parent.mkdir(parents=True)
    (lamp / path).write_bytes(data)

    listed_files, complete = listed_source(lamp)
    saved = shown(call(lamp, {"message": "a save", "op_id": new_ulid()}, "version.save"))

    assert saved["status"] == "ok", saved
    assert listed_files[path] == sha(data)
    assert complete is True
    tree = (
        pygit2.Repository(str(lamp))
        .revparse_single(f"{saved['payload']['tag']}^{{commit}}")
        .peel(pygit2.Tree)
    )
    assert tree[path].peel(pygit2.Blob).data == data
    manifest = json.loads(tree[".benchhand/version/manifest.json"].peel(pygit2.Blob).data)
    assert manifest["source"][path] == sha(data)


def test_a_config_that_is_a_link_inside_the_project_is_named_and_the_list_is_incomplete(root: Path) -> None:
    (root / "real.toml").write_bytes((root / "benchhand.toml").read_bytes())
    (root / "benchhand.toml").unlink()
    (root / "benchhand.toml").symlink_to("real.toml")

    result = call(root, {})

    assert result.status == EnvelopeStatus.ok
    assert "benchhand.toml" not in listed(result)
    assert shown(result)["payload"]["complete"] is False
    assert warned(result) == [("record.path_refused", "warning", "benchhand.toml")]


def test_a_config_that_is_a_link_out_of_the_project_is_refused_and_never_read(
    root: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside.toml"
    outside.write_bytes((root / "benchhand.toml").read_bytes() + b'\n[source]\nextra = ["notes.txt"]\n')
    (root / "benchhand.toml").unlink()
    (root / "benchhand.toml").symlink_to(outside)

    result = call(root, {})

    assert result.status == EnvelopeStatus.error
    assert [finding.code for finding in result.findings] == ["settings.outside_roots"]
    assert "payload" not in shown(result)


def test_the_stamp_names_each_listed_file_with_the_digest_of_its_bytes(root: Path) -> None:
    inputs = shown(call(root, {}))["provenance"]["inputs"]

    assert [{"path": item["path"], "sha256": item["sha256"]} for item in inputs] == on_disk(root, FILES)


def test_a_folder_no_open_recorded_is_an_error_with_no_payload(tmp_path: Path) -> None:
    (tmp_path / "benchhand.toml").write_bytes(PROJECT.encode())

    result = call(tmp_path.resolve(), {})

    assert result.status == EnvelopeStatus.error
    assert "payload" not in shown(result)


def test_a_call_with_no_project_is_an_error_with_no_payload() -> None:
    result = call(None, {})

    assert result.status == EnvelopeStatus.error
    assert result.findings[0].code == "flow.migration.no_project"
    assert "payload" not in shown(result)


def test_an_argument_is_refused_because_the_tool_takes_none(root: Path) -> None:
    result = call(root, {"path": "benchhand.toml"})

    assert result.status == EnvelopeStatus.error
    assert [finding.code for finding in result.findings] == ["chain.validation.argument_invalid"]


def pages(root: Path, arguments: dict[str, Any] | None = None) -> list[Envelope]:
    """Every reply of listing the record from its start, following ``next_cursor`` until it is absent."""
    replies = [call(root, dict(arguments or {}))]
    while "next_cursor" in shown(replies[-1])["payload"]:
        assert len(replies) < 200, "the pages never reached the end of the listing"
        replies.append(
            call(root, {**(arguments or {}), "cursor": shown(replies[-1])["payload"]["next_cursor"]})
        )
    return replies


def grown(root: Path, count: int) -> list[str]:
    """``count`` more source files in the record, under ``decisions/`` with long names, and the record's paths as a
    listing gives them."""
    for number in range(count):
        (root / "decisions").mkdir(exist_ok=True)
        (root / f"decisions/DR-{'n' * 60}-{number:04d}.md").write_bytes(f"note {number}\n".encode())
    return sorted([*FILES, *(f"decisions/DR-{'n' * 60}-{number:04d}.md" for number in range(count))])


def uneven(root: Path, count: int) -> list[str]:
    """``count`` more source files whose names differ in length from 10 to 210 characters, so a page's cursor costs
    more or less than the next one's, and the record's paths as a listing gives them."""
    (root / "decisions").mkdir(exist_ok=True)
    names = [f"decisions/DR-{number:04d}-{'n' * (10 + number * 37 % 200)}.md" for number in range(count)]
    for number, name in enumerate(names):
        (root / name).write_bytes(f"note {number}\n".encode())
    return sorted([*FILES, *names])


@pytest.fixture
def maximal(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, bool] | None]:
    """The ends the search chose, each checked against every larger end up to the one asked for: none fits, the
    largest page that fits is the one chosen, whatever the search does to find it."""
    found: list[tuple[int, bool] | None] = []
    search = record_list._Fitting.end

    def checked(self: record_list._Fitting, wanted: int) -> tuple[int, bool] | None:
        chosen = search(self, wanted)
        larger = range(self.first + 1 if chosen is None else chosen[0] + 1, wanted)
        assert not [end for end in larger if self.fits(end, paged=True)], "a larger page fits"
        if chosen is not None and chosen[1]:
            assert self.fits(chosen[0], paged=True), "the chosen page does not fit"
        found.append(chosen)
        return chosen

    monkeypatch.setattr(record_list._Fitting, "end", checked)
    return found


def test_a_limit_pages_the_listing_and_the_pages_join_to_exactly_the_record(root: Path) -> None:
    replies = pages(root, {"limit": 2})

    payloads = [shown(reply)["payload"] for reply in replies]
    assert [[entry["path"] for entry in payload["files"]] for payload in payloads] == [
        FILES[0:2],
        FILES[2:4],
        FILES[4:6],
    ]
    assert {payload["total"] for payload in payloads} == {len(FILES)}
    assert [payload.get("next_cursor") for payload in payloads] == [FILES[1], FILES[3], None]
    assert all(reply.findings == [] and reply.next_actions == [] for reply in replies)
    # no page is the whole listing, so none says its files cover the record; the inventory's health is its own
    assert [payload["complete"] for payload in payloads] == [False, False, False]
    assert all(payload["inventory_complete"] is True for payload in payloads)
    assert [entry for payload in payloads for entry in payload["files"]] == on_disk(root, FILES)


def test_a_cursor_starts_the_page_after_its_path_though_no_such_file_is_listed(root: Path) -> None:
    first = call(root, {"limit": 3})
    cursor = shown(first)["payload"]["next_cursor"]
    (root / FILES[2]).unlink()  # the file the cursor names goes, and the page still starts after it

    second = call(root, {"cursor": cursor})

    assert cursor == FILES[2]
    assert listed(second) == FILES[3:]
    assert "next_cursor" not in shown(second)["payload"]
    past = call(root, {"cursor": "zzz"})
    assert (listed(past), shown(past)["payload"]["total"]) == ([], len(FILES) - 1)


def test_a_listing_past_the_result_bound_pages_to_the_largest_page_that_fits(
    root: Path, maximal: list[tuple[int, bool] | None]
) -> None:
    every = uneven(root, 400)

    replies = pages(root)

    assert len(maximal) == len(replies)
    assert [chosen[1] for chosen in maximal if chosen is not None] == [True] * (len(replies) - 1) + [False]

    first = replies[0]
    assert len(replies) > 1
    assert [finding.code for finding in first.findings] == ["record.list_paged"]
    assert [(action.tool, action.arguments) for action in first.next_actions] == [
        ("record.list", {"cursor": shown(first)["payload"]["next_cursor"]})
    ]
    assert shown(first)["payload"]["next_cursor"] == listed(first)[-1]
    joined = [path for reply in replies for path in listed(reply)]
    assert joined == every  # no gap, no repeat, in path order
    assert {shown(reply)["payload"]["total"] for reply in replies} == {len(every)}
    last = replies[-1]
    assert (last.findings, last.next_actions, "next_cursor" in shown(last)["payload"]) == ([], [], False)
    for reply in replies:  # every reply, stamped, fits the bound whole: no cut, no stand-in
        wire = json.dumps(shown(reply), ensure_ascii=False, separators=(",", ":")).encode()
        assert len(wire) <= RESULT_BOUND_BYTES
        assert "truncated" not in shown(reply)


def test_a_limit_past_the_bound_is_cut_at_the_same_file_and_one_under_it_is_no_warning(root: Path) -> None:
    grown(root, 400)
    first = call(root, {})
    count = len(listed(first))

    past = call(root, {"limit": 2000})
    small = call(root, {"limit": 5})

    assert count < 400
    assert listed(past) == listed(first)
    assert [finding.code for finding in past.findings] == ["record.list_paged"]
    assert (len(listed(small)), small.findings, small.next_actions) == (
        5,
        [],
        [],
    )  # the limit cut it: no warning
    assert shown(small)["payload"]["next_cursor"] == listed(small)[-1]


def test_a_page_that_fits_names_no_next_call_and_the_cli_surface_is_never_cut(root: Path) -> None:
    every = grown(root, 400)
    _registry, chain = build_chain(
        _RunInputs(root), defined_flags=defined_flags(FLAGS_FILE), enabled_flags=()
    )
    context = CallContext(
        project_root=root,
        session_id="session",
        call_id="call",
        benchhand_version="0.0.0",
        surface=Surface.cli,
        state_dir=None,
    )

    reply = chain.call("record.list", b"{}", context)

    assert listed(reply) == every
    assert ([finding.code for finding in reply.findings], "next_cursor" in shown(reply)["payload"]) == (
        [],
        False,
    )


def test_the_search_takes_the_largest_end_that_fits_though_a_smaller_end_than_it_does_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A page's size need not grow with its end: its cursor is its last path. What the search may rely on is the page
    with a one-character cursor, which never costs more than the page itself."""
    fitting = {3, 20, 41, 59}  # 57, 58 and 60 don't, though 59 does, and the stand-in cursor fits to 60

    def fits(_self: object, end: int, *, paged: bool, boundary: str | None = None) -> bool:
        return end <= 60 if boundary is not None else paged and end in fitting

    monkeypatch.setattr(record_list._Fitting, "fits", fits)
    search = record_list._Fitting(None, None, None, 0)  # type: ignore[arg-type]

    assert search.end(100) == (59, True)
    monkeypatch.setattr(record_list._Fitting, "fits", lambda *_a, **_k: False)
    assert search.end(100) is None


def test_a_page_that_cannot_fit_one_file_is_an_error_with_no_page_and_no_cursor(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    grown(root, 400)
    monkeypatch.setattr(record_list._Fitting, "fits", lambda *_a, **_k: False)

    result = call(root, {})

    assert result.status == EnvelopeStatus.error
    assert [finding.code for finding in result.findings] == ["record.list_unfit"]
    assert (result.next_actions, "payload" in shown(result)) == ([], False)


def refused_at_the_stamp(monkeypatch: pytest.MonkeyPatch, refused: set[str]) -> None:
    """The stamp refuses each path of ``refused`` as if its file were removed after the walk."""
    report = ToolReport.pre_read_input

    def refusing(self: ToolReport, root: object, path: str, **kwargs: Any) -> None:
        if path in refused:
            raise FileNotFoundError(path)
        report(self, root, path, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(ToolReport, "pre_read_input", refusing)


def test_a_file_the_stamp_leaves_out_is_named_counted_in_the_total_and_the_page_is_not_complete(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    refused_at_the_stamp(monkeypatch, {FILES[2]})

    whole = shown(call(root, {}))
    page = shown(call(root, {"limit": 3}))

    assert [entry["path"] for entry in whole["payload"]["files"]] == [f for f in FILES if f != FILES[2]]
    assert (whole["payload"]["total"], whole["payload"]["complete"]) == (len(FILES), False)
    assert whole["payload"]["inventory_complete"] is True
    assert [finding["code"] for finding in whole["findings"]] == ["record.path_refused"]
    # the cursor is the scan boundary: the last path the page scanned, though the page left it out
    assert [entry["path"] for entry in page["payload"]["files"]] == FILES[:2]
    assert page["payload"]["next_cursor"] == FILES[2]


def test_a_page_is_sized_with_the_warnings_of_the_files_the_stamp_leaves_out(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    every = grown(root, 400)
    left = {path for number, path in enumerate(every) if number % 3 == 0}
    refused_at_the_stamp(monkeypatch, left)

    replies = pages(root)

    assert len(replies) > 1
    assert sorted(path for reply in replies for path in listed(reply)) == sorted(set(every) - left)
    for reply in replies:
        wire = json.dumps(shown(reply), ensure_ascii=False, separators=(",", ":")).encode()
        assert len(wire) <= RESULT_BOUND_BYTES
        assert "truncated" not in shown(reply)
        assert shown(reply)["payload"]["complete"] is False


def test_the_warnings_of_a_reply_are_bounded_and_every_page_still_holds_files_and_a_cursor(
    root: Path,
) -> None:
    every = grown(root, 400)
    (root / "lib").mkdir()
    for number in range(
        record_list.MOST_WARNINGS * 3
    ):  # a name with a backslash is left out, named by a warning
        (root / f"lib/a\\b{number:03d}.py").write_bytes(b"x = 1\n")

    replies = pages(root)

    assert len(replies) > 1
    assert [
        path for reply in replies for path in listed(reply)
    ] == every  # the files with a backslash aren't listed
    for reply in replies:
        payload = shown(reply)["payload"]
        assert len(reply.findings) <= record_list.MOST_WARNINGS + 2  # and the cap's own, and the page's
        assert "record.list_capped" in [finding.code for finding in reply.findings]
        assert (payload["complete"], payload["inventory_complete"]) == (False, False)
        wire = json.dumps(shown(reply), ensure_ascii=False, separators=(",", ":")).encode()
        assert len(wire) <= RESULT_BOUND_BYTES
        assert "truncated" not in shown(reply)
    assert replies[0].next_actions and listed(replies[0])
