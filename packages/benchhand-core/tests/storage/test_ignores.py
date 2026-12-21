# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The managed ignore files against real git: `git check-ignore -v` and `git check-attr` on planted paths, the
restore of a hand-edited file, and the refusal of a path that resolves outside the project (spec 003, FR-015, FR-026 to FR-031, FR-063, FR-070;
research R10; plan-review C2; analyze check S1)."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.record.product_schema import SealedBinaries
from benchhand_core.record.model import MANUFACTURING_DOCUMENTS
from benchhand_core.storage import ProjectLayout, ignores
from benchhand_core.storage.ignores import (
    BINARY_EXTENSIONS,
    GITATTRIBUTES,
    GITIGNORE,
    IGNORES_RESTORED,
    PATH_REFUSED,
    IgnoresRefused,
    IgnoresResult,
    record_ignored,
    render_gitattributes,
    render_gitignore,
    restore_managed_files,
    stale_managed_files,
)

_CHOICES = list(SealedBinaries)
_GIT_ENV = {
    **os.environ,
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}
_MACHINE = ".benchhand"
_V1 = f"{_MACHINE}/sealed/versions/v1"
_RECORD = f"{_V1}/record"
_IGNORED_ZONES = [
    f"{_MACHINE}/objects/sha256/ab/abcdef",
    f"{_MACHINE}/staging/J1/out.json",
    f"{_MACHINE}/state.sqlite",
    f"{_MACHINE}/state.sqlite-wal",
    f"{_MACHINE}/rules/rule.yaml",
    f"{_MACHINE}/work/scratch.md",
    f"{_MACHINE}/logs/storage.log",
    f"{_MACHINE}/exports/v1/part.stl",
    f"{_MACHINE}/exports/v1/part.3mf",
    f"{_MACHINE}/migrate-backups/b1/hw.tar",
    f"{_MACHINE}/flow/commits/DR-001/commit.json",
    f"{_MACHINE}/flow/.lock",
    f"{_MACHINE}/jobs/J1.fence",
]
_TRACKED_TEXT = [
    f"{_MACHINE}/.gitignore",
    f"{_MACHINE}/.gitattributes",
    f"{_V1}/manifest.json",
    f"{_V1}/notes.md",
    f"{_V1}/table.csv",
    f"{_V1}/config.yaml",
]
_RECORD_FILES = [
    f"{_RECORD}/supplier.step",
    f"{_RECORD}/model.py",
    f"{_RECORD}/mesh.stl",
    f"{_RECORD}/no_extension",
    f"{_RECORD}/deep/er/part.FCStd",
]
# FR-032's binary outputs, listed here from the spec text and not from production, so dropping an extension
# from `BINARY_EXTENSIONS` fails the equality test below and the per-extension tests keep their paths.
_FR032_SUFFIXES = ("step", "stl", "3mf", "glb", "png", "pdf", "svg", "FCStd")
_GENERATED = [f"{_V1}/outputs/part.{extension}" for extension in _FR032_SUFFIXES]
_CONVERSIONS = ("text", "eol", "working-tree-encoding", "ident", "filter")
_HOSTILE_PARENT = b"* working-tree-encoding=UTF-16 ident filter=lfs eol=crlf text\n"


def _git(project: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(project), *args], capture_output=True, text=True, env=_GIT_ENV, check=False
    )


def _plant(project: Path, relative: str, data: bytes = b"x\n") -> None:
    path = project / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


@pytest.fixture
def project(tmp_path: Path) -> Iterator[Path]:
    root = tmp_path / "project"
    root.mkdir()
    assert _git(root, "init", "-q").returncode == 0
    # A top-level rule that would drop a supplier STEP or a mesh from a record snapshot (R10).
    (root / ".gitignore").write_bytes(b"*.step\n*.stl\n*.FCStd\n")
    yield root


def _restore(project: Path, choice: SealedBinaries | None) -> IgnoresResult:
    result = restore_managed_files(ProjectLayout(project), choice)
    assert isinstance(result, IgnoresResult), result
    return result


def _set_up(project: Path, choice: SealedBinaries | None) -> None:
    _restore(project, choice)
    for relative in [
        *_IGNORED_ZONES,
        *_TRACKED_TEXT[2:],
        *_RECORD_FILES,
        *_GENERATED,
        "design/product.yaml",
        "design/model.step",
        "releases/R1/part.step",
        "releases/R1/part.png",
    ]:
        _plant(project, relative)


def _is_ignored(project: Path, relative: str) -> bool:
    """Whether `git check-ignore -v` names an ignoring rule: a `!` rule is a match that un-ignores."""
    found = _git(project, "check-ignore", "-v", "--no-index", "--", relative)
    assert found.returncode in (0, 1), found.stderr
    if not found.stdout:
        return False
    return not found.stdout.split("\t")[0].split(":", 2)[2].startswith("!")


def _attrs(project: Path, paths: Sequence[str], names: Sequence[str]) -> dict[tuple[str, str], str]:
    """The value of each attribute in `names` for each of `paths`, from one `git check-attr`."""
    found = _git(project, "check-attr", *names, "--", *paths)
    assert found.returncode == 0, found.stderr
    values: dict[tuple[str, str], str] = {}
    for line in found.stdout.splitlines():
        path, name, value = line.split(": ", 2)
        values[(path, name)] = value
    return values


def _attr(project: Path, relative: str, name: str) -> str:
    found = _git(project, "check-attr", name, "--", relative)
    assert found.returncode == 0, found.stderr
    return found.stdout.strip().split(": ", 2)[2]


# --- the renderer -----------------------------------------------------------------------------------------


def test_renderer_none_means_ignored() -> None:
    assert render_gitignore(None) == render_gitignore(SealedBinaries.ignored)
    assert render_gitattributes(None) == render_gitattributes(SealedBinaries.ignored)


@pytest.mark.parametrize("choice", _CHOICES)
def test_gitignore_lines_follow_the_choice(choice: SealedBinaries) -> None:
    lines = render_gitignore(choice).decode().splitlines()
    assert "/*" in lines
    assert "!/.gitignore" in lines and "!/.gitattributes" in lines
    assert lines[-1] == "!/sealed/versions/*/record/**"  # last, so no earlier rule can win over it
    binary_rules = [f"!/sealed/**/*.{extension}" for extension in _FR032_SUFFIXES]
    assert all((rule in lines) is (choice is not SealedBinaries.ignored) for rule in binary_rules)
    assert not any("rules" in line or "flow" in line or "jobs" in line or "design" in line for line in lines)


def test_the_binary_extensions_are_exactly_fr032s() -> None:
    assert set(BINARY_EXTENSIONS) == set(_FR032_SUFFIXES)
    assert len(BINARY_EXTENSIONS) == len(_FR032_SUFFIXES)


@pytest.mark.parametrize("choice", _CHOICES)
def test_gitattributes_lines_follow_the_choice(choice: SealedBinaries) -> None:
    lines = render_gitattributes(choice).decode().splitlines()
    assert "sealed/** linguist-generated -diff -text -eol -working-tree-encoding -ident -filter" in lines
    lfs = [line for line in lines if "filter=lfs" in line]
    assert bool(lfs) is (choice is SealedBinaries.lfs)
    assert len(lfs) == (len(_FR032_SUFFIXES) if choice is SealedBinaries.lfs else 0)
    assert not any("design" in line or "releases" in line for line in lines)


# --- git check-ignore -------------------------------------------------------------------------------------


@pytest.mark.parametrize("choice", _CHOICES)
def test_machine_zones_are_ignored_under_every_choice(project: Path, choice: SealedBinaries) -> None:
    _set_up(project, choice)
    assert [path for path in _IGNORED_ZONES if not _is_ignored(project, path)] == []


@pytest.mark.parametrize("choice", _CHOICES)
def test_sealed_text_and_managed_files_are_not_ignored(project: Path, choice: SealedBinaries) -> None:
    _set_up(project, choice)
    assert [path for path in _TRACKED_TEXT if _is_ignored(project, path)] == []


@pytest.mark.parametrize("choice", _CHOICES)
def test_every_record_file_is_tracked_despite_a_top_level_rule(project: Path, choice: SealedBinaries) -> None:
    _set_up(project, choice)
    # The top-level rule alone would ignore the STEP: the rule that wins is the managed one (R10).
    assert _git(project, "check-ignore", "-q", "--no-index", "--", "elsewhere/supplier.step").returncode == 0
    assert [path for path in _RECORD_FILES if _is_ignored(project, path)] == []


@pytest.mark.parametrize(
    ("choice", "ignored"),
    [(SealedBinaries.ignored, True), (SealedBinaries.lfs, False), (SealedBinaries.git, False)],
)
def test_generated_binaries_follow_the_choice(project: Path, choice: SealedBinaries, ignored: bool) -> None:
    _set_up(project, choice)
    assert {path: _is_ignored(project, path) for path in _GENERATED} == {path: ignored for path in _GENERATED}


@pytest.mark.parametrize("choice", _CHOICES)
def test_nothing_in_design_or_releases_is_ignored_by_a_managed_file(
    project: Path, choice: SealedBinaries
) -> None:
    (project / ".gitignore").unlink()  # only the managed files are left to decide
    _set_up(project, choice)
    paths = ["design/product.yaml", "design/model.step", "releases/R1/part.step", "releases/R1/part.png"]
    assert [path for path in paths if _is_ignored(project, path)] == []
    for path in paths:
        for name in ("text", "diff", "filter", "linguist-generated"):
            assert _attr(project, path, name) == "unspecified"


# --- git check-attr ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("choice", _CHOICES)
def test_sealed_is_unset_for_text_and_diff_and_generated(project: Path, choice: SealedBinaries) -> None:
    _set_up(project, choice)
    for path in [*_TRACKED_TEXT[2:], *_RECORD_FILES, *_GENERATED]:
        assert _attr(project, path, "text") == "unset"
        assert _attr(project, path, "linguist-generated") == "set"
    for path in [*_TRACKED_TEXT[2:], *_RECORD_FILES, *_GENERATED]:
        assert _attr(project, path, "diff") == "unset"


@pytest.mark.parametrize("choice", _CHOICES)
def test_lfs_routes_only_generated_binaries_under_lfs(project: Path, choice: SealedBinaries) -> None:
    _set_up(project, choice)
    routed = {
        path
        for path in [*_TRACKED_TEXT[2:], *_RECORD_FILES, *_GENERATED]
        if _attr(project, path, "filter") == "lfs"
    }
    assert routed == (set(_GENERATED) if choice is SealedBinaries.lfs else set())
    for path in _RECORD_FILES:  # never under record/, even for a binary extension
        assert _attr(project, path, "filter") != "lfs"
        assert _attr(project, path, "merge") != "lfs"
        assert _attr(project, path, "diff") == "unset"
    for path in _GENERATED:
        assert _attr(project, path, "text") == "unset"


# --- inherited conversions (round-1 finding 1) ---------------------------------------------------------


def _hostile_project(project: Path, choice: SealedBinaries) -> None:
    (project / ".gitattributes").write_bytes(_HOSTILE_PARENT)
    _set_up(project, choice)


@pytest.mark.parametrize("choice", _CHOICES)
def test_no_checkout_conversion_is_inherited_below_sealed(project: Path, choice: SealedBinaries) -> None:
    _hostile_project(project, choice)
    sealed = [*_TRACKED_TEXT[2:], *_RECORD_FILES, *_GENERATED]
    values = _attrs(project, ["design/product.yaml", *sealed], _CONVERSIONS)
    assert values["design/product.yaml", "working-tree-encoding"] == "UTF-16"  # the parent rule bites
    for path in sealed:
        routed = choice is SealedBinaries.lfs and path in _GENERATED
        for name in _CONVERSIONS:
            wanted = "lfs" if routed and name == "filter" else "unset"
            assert (path, name, values[path, name]) == (path, name, wanted)


@pytest.mark.parametrize("choice", _CHOICES)
def test_check_attr_all_shows_no_conversion_set(project: Path, choice: SealedBinaries) -> None:
    _hostile_project(project, choice)
    for path in [*_TRACKED_TEXT[2:], *_RECORD_FILES, *_GENERATED]:
        found = _git(project, "check-attr", "-a", "--", path)
        assert found.returncode == 0, found.stderr
        values = dict(line.split(": ", 2)[1:] for line in found.stdout.splitlines())
        assert values.get("working-tree-encoding") == "unset"
        assert values.get("ident") == "unset"


@pytest.mark.parametrize("choice", _CHOICES)
def test_a_sealed_file_survives_a_checkout_byte_for_byte(project: Path, choice: SealedBinaries) -> None:
    (project / ".gitattributes").write_bytes(b"*.json working-tree-encoding=UTF-16 ident\n* eol=crlf\n")
    _restore(project, choice)
    sealed = project / _V1 / "manifest.json"
    data = b'{"id": "$Id$", "lines": "a\\nb"}\n\xe2\x82\xac\n'
    _plant(project, f"{_V1}/manifest.json", data)
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    assert _git(project, "add", "--", f"{_V1}/manifest.json").returncode == 0
    assert _git(project, *identity, "commit", "-q", "-m", "seal").returncode == 0
    sealed.unlink()
    assert _git(project, "checkout", "--", f"{_V1}/manifest.json").returncode == 0
    assert sealed.read_bytes() == data


# --- restore ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("choice", _CHOICES)
def test_restore_writes_both_files_and_reports_each(project: Path, choice: SealedBinaries) -> None:
    result = _restore(project, choice)
    assert result.restored == (GITIGNORE, GITATTRIBUTES)
    assert [(finding.code, finding.path) for finding in result.findings] == [
        (IGNORES_RESTORED, f"{_MACHINE}/{GITIGNORE}"),
        (IGNORES_RESTORED, f"{_MACHINE}/{GITATTRIBUTES}"),
    ]
    assert (project / _MACHINE / GITIGNORE).read_bytes() == render_gitignore(choice)
    assert (project / _MACHINE / GITATTRIBUTES).read_bytes() == render_gitattributes(choice)
    assert (project / ".gitignore").read_bytes() == b"*.step\n*.stl\n*.FCStd\n"  # FR-026


def test_an_unchanged_pair_is_not_rewritten_or_reported(project: Path) -> None:
    _restore(project, SealedBinaries.git)
    before = {name: (project / _MACHINE / name).stat().st_ino for name in (GITIGNORE, GITATTRIBUTES)}
    result = _restore(project, SealedBinaries.git)
    assert (result.restored, result.findings) == ((), ())
    assert {name: (project / _MACHINE / name).stat().st_ino for name in before} == before


@pytest.mark.parametrize("name", [GITIGNORE, GITATTRIBUTES])
def test_a_hand_edited_file_is_restored_and_reported(project: Path, name: str) -> None:
    _restore(project, SealedBinaries.lfs)
    target = project / _MACHINE / name
    target.write_bytes(target.read_bytes() + b"!/objects/\n")
    result = _restore(project, SealedBinaries.lfs)
    assert result.restored == (name,)
    assert [finding.code for finding in result.findings] == [IGNORES_RESTORED]
    wanted = (
        render_gitignore(SealedBinaries.lfs)
        if name == GITIGNORE
        else render_gitattributes(SealedBinaries.lfs)
    )
    assert target.read_bytes() == wanted


def test_a_changed_choice_rewrites_only_what_differs(project: Path) -> None:
    _restore(project, SealedBinaries.ignored)
    result = _restore(project, SealedBinaries.git)
    assert result.restored == (GITIGNORE,)  # the attributes are the same under `ignored` and `git`


def test_an_emptied_file_is_restored(project: Path) -> None:
    _restore(project, None)
    (project / _MACHINE / GITIGNORE).write_bytes(b"")
    assert _restore(project, None).restored == (GITIGNORE,)


# --- the path boundary (FR-063, analyze S1) ---------------------------------------------------------------


def _refused(project: Path, choice: SealedBinaries | None) -> IgnoresRefused:
    result = restore_managed_files(ProjectLayout(project), choice)
    assert isinstance(result, IgnoresRefused), result
    assert result.finding.code == PATH_REFUSED
    assert result.finding.severity == Severity.error
    return result


def test_a_machine_folder_linked_outside_is_refused_and_nothing_outside_is_written(
    project: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (project / _MACHINE).symlink_to(outside, target_is_directory=True)
    result = _refused(project, SealedBinaries.lfs)
    assert str(tmp_path) not in result.finding.message
    assert list(outside.iterdir()) == []


def test_the_stale_check_names_what_the_restore_would_replace_and_writes_nothing(project: Path) -> None:
    layout = ProjectLayout(project)
    assert stale_managed_files(layout, None) == (GITIGNORE, GITATTRIBUTES)
    assert not (project / _MACHINE).exists()

    restore_managed_files(layout, None)
    assert stale_managed_files(layout, None) == ()
    assert stale_managed_files(layout, SealedBinaries.lfs) == (GITIGNORE, GITATTRIBUTES)
    (project / _MACHINE / GITATTRIBUTES).write_bytes(b"edited\n")
    assert stale_managed_files(layout, None) == (GITATTRIBUTES,)


def test_the_stale_check_refuses_a_machine_folder_linked_outside(project: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (project / _MACHINE).symlink_to(outside, target_is_directory=True)
    result = stale_managed_files(ProjectLayout(project), None)
    assert isinstance(result, IgnoresRefused)
    assert result.finding.code == "storage.path_refused"


@pytest.mark.parametrize("name", [GITIGNORE, GITATTRIBUTES])
def test_a_managed_file_linked_outside_is_refused_and_neither_file_written(
    project: Path, tmp_path: Path, name: str
) -> None:
    (project / _MACHINE).mkdir()
    victim = tmp_path / "victim.txt"
    victim.write_bytes(b"precious")
    (project / _MACHINE / name).symlink_to(victim)
    _refused(project, None)
    assert victim.read_bytes() == b"precious"
    assert sorted(entry.name for entry in (project / _MACHINE).iterdir()) == [name]


@pytest.mark.parametrize("name", [GITIGNORE, GITATTRIBUTES])
def test_a_managed_file_linked_inside_the_project_is_replaced_not_written_through(
    project: Path, name: str
) -> None:
    (project / _MACHINE).mkdir()
    target = project / "design" / "notes.md"
    _plant(project, "design/notes.md", b"mine\n")
    (project / _MACHINE / name).symlink_to(target)
    assert name in _restore(project, None).restored
    assert target.read_bytes() == b"mine\n"
    assert not (project / _MACHINE / name).is_symlink()


@pytest.mark.parametrize("name", [GITIGNORE, GITATTRIBUTES])
def test_a_hard_linked_managed_file_is_replaced_not_written_through(
    project: Path, tmp_path: Path, name: str
) -> None:
    (project / _MACHINE).mkdir()
    victim = tmp_path / "victim.txt"
    victim.write_bytes(b"precious")
    os.link(victim, project / _MACHINE / name)
    assert name in _restore(project, None).restored
    assert victim.read_bytes() == b"precious"  # a rename, so the other link keeps its bytes
    rendered = {GITIGNORE: render_gitignore(None), GITATTRIBUTES: render_gitattributes(None)}
    assert (project / _MACHINE / name).read_bytes() == rendered[name]


def test_a_fifo_at_a_managed_file_is_replaced_without_hanging(project: Path) -> None:
    (project / _MACHINE).mkdir()
    os.mkfifo(project / _MACHINE / GITIGNORE)
    assert GITIGNORE in _restore(project, None).restored
    assert (project / _MACHINE / GITIGNORE).read_bytes() == render_gitignore(None)


def test_a_missing_project_folder_is_not_created(tmp_path: Path) -> None:
    missing = tmp_path / "missing"
    with pytest.raises(FileNotFoundError):
        restore_managed_files(ProjectLayout(missing), None)
    assert not missing.exists()


def test_record_ignored_names_only_the_files_the_record_s_own_gitignore_excludes(project: Path) -> None:
    """Option A (bhn-nsrm): a file is left out only when git's deciding rule is one that isn't negated, in a
    `.gitignore` inside `design/`. The project's `*.step` rule is outside the record, so `bracket.step` stays for
    FR-071 to judge; `!keep.pdf` keeps its file; a rule file is never left out by another record's rule."""
    (project / ".gitignore").write_bytes(b"*.step\ndrawings/\n")
    _plant(project, "design/.gitignore", b"/drawings/\n*.pdf\n!keep.pdf\n")
    _plant(project, "design/sources/.gitignore", b"*.bak\n")
    planted = [
        "drawings/sub/a.dwg",
        "sources/bracket.step",
        "sources/old.bak",
        "sources/drop.pdf",
        "keep.pdf",
    ]
    for path in planted:
        _plant(project, f"design/{path}")
    paths = sorted([*planted, ".gitignore", "sources/.gitignore"])

    left_out = record_ignored(ProjectLayout(project), paths, environ=_GIT_ENV)

    assert left_out == frozenset({"drawings/sub/a.dwg", "sources/old.bak", "sources/drop.pdf"})


def test_record_ignored_keeps_a_file_that_only_a_rule_outside_the_record_excludes(project: Path) -> None:
    """The project's own `drawings/` rule excludes `design/drawings/a.dwg`, but it isn't the record's: the file stays in
    the snapshot, and the managed rules track its sealed copy."""
    (project / ".gitignore").write_bytes(b"drawings/\n")
    _plant(project, "design/drawings/a.dwg")

    assert record_ignored(ProjectLayout(project), ["drawings/a.dwg"], environ=_GIT_ENV) == frozenset()


def test_record_ignored_outside_git_judges_the_record_s_own_gitignore_alone(tmp_path: Path) -> None:
    """FR-017: outside git the record's own `.gitignore` files are judged in a scratch repository, so the same
    files are left out as in git, a negation and a rule in a subfolder included."""
    outside = tmp_path / "outside"
    _plant(outside, "design/.gitignore", b"/drawings/\n*.pdf\n!keep.pdf\n")
    _plant(outside, "design/sources/.gitignore", b"*.bak\n")
    planted = ["drawings/sub/a.dwg", "sources/old.bak", "sources/drop.pdf", "keep.pdf", "product.yaml"]
    for path in planted:
        _plant(outside, f"design/{path}")
    paths = sorted([*planted, ".gitignore", "sources/.gitignore"])

    left_out = record_ignored(ProjectLayout(outside), paths, environ=_GIT_ENV)

    assert left_out == frozenset({"drawings/sub/a.dwg", "sources/old.bak", "sources/drop.pdf"})
    assert sorted(entry.name for entry in tmp_path.iterdir()) == ["outside"]  # nothing written beside it


def _left_out(project: Path, paths: list[str], environ: dict[str, str] = _GIT_ENV) -> frozenset[str]:
    left_out = record_ignored(ProjectLayout(project), paths, environ=environ)
    assert isinstance(left_out, frozenset), left_out
    return left_out


def test_record_ignored_is_the_same_in_git_when_a_rule_outside_the_record_prunes_design(
    project: Path, tmp_path: Path
) -> None:
    """P2 (delta3), FR-017: the repository's `/design/` rule stops git reading `design/.gitignore` there, but the
    record's own rules are judged alone in both modes, so the same files are left out in and outside git."""
    (project / ".gitignore").write_bytes(b"/design/\n")
    outside = tmp_path / "outside"
    paths = [".gitignore", "sources/drop.pdf", "keep.yaml"]
    for root in (project, outside):
        _plant(root, "design/.gitignore", b"*.pdf\n")
        for path in paths[1:]:
            _plant(root, f"design/{path}")

    assert _left_out(project, paths) == _left_out(outside, paths) == frozenset({"sources/drop.pdf"})


def test_record_ignored_takes_no_user_setting_or_template_into_its_scratch_repository(tmp_path: Path) -> None:
    """P2 (delta3): a user's `core.excludesFile` and `init.templateDir`, each with a `sources/` rule that would stop
    git reading `design/sources/.gitignore`, don't reach the scratch repository the record's rules are judged in."""
    settings = tmp_path / "settings"
    _plant(settings, "excludes", b"sources/\n")
    _plant(settings, "template/info/exclude", b"sources/\n")
    config = settings / "gitconfig"
    config.write_text(
        f"[core]\n\texcludesFile = {settings / 'excludes'}\n[init]\n\ttemplateDir = {settings / 'template'}\n"
    )
    outside = tmp_path / "outside"
    _plant(outside, "design/sources/.gitignore", b"*.bak\n")
    _plant(outside, "design/sources/old.bak")
    environ = {**_GIT_ENV, "GIT_CONFIG_GLOBAL": str(config)}

    assert _left_out(outside, ["sources/.gitignore", "sources/old.bak"], environ) == frozenset(
        {"sources/old.bak"}
    )


@pytest.mark.parametrize("ignores_case", [True, False])
def test_record_ignored_matches_case_as_the_project_s_file_system_does(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ignores_case: bool
) -> None:
    """P2 (delta3): the scratch repository can stand on another file system than the project. Git there matches
    `*.PDF` as the project's file system would, so `drop.pdf` is left out only where that one ignores case."""
    monkeypatch.setattr(ignores, "_ignores_case", lambda _folder: ignores_case, raising=False)
    outside = tmp_path / "outside"
    _plant(outside, "design/.gitignore", b"*.PDF\n")
    _plant(outside, "design/drop.pdf")

    expected = frozenset({"drop.pdf"}) if ignores_case else frozenset()
    assert _left_out(outside, [".gitignore", "drop.pdf"]) == expected


def test_record_ignored_refuses_two_rule_folders_that_differ_only_in_case(tmp_path: Path) -> None:
    """P1 (delta4): on a case-sensitive project `Fixtures/.gitignore` (`*.log`) and `fixtures/.gitignore` (`*.step`)
    are two files, but a case-insensitive scratch volume holds them as one, and the second would drop
    `Fixtures/jig.step`. The walk's paths are refused before any is judged, on either kind of file system."""
    outside = tmp_path / "outside"
    _plant(outside, "design/Fixtures/.gitignore", b"*.log\n")
    _plant(outside, "design/Fixtures/jig.step")
    _plant(outside, "design/fixtures/.gitignore", b"*.step\n")
    walked = ["Fixtures/.gitignore", "Fixtures/jig.step", "fixtures/.gitignore"]

    refused = record_ignored(ProjectLayout(outside), walked, environ=_GIT_ENV)

    assert isinstance(refused, Finding)
    assert refused.code == "ignores.case_collision"
    assert refused.message == (
        "Two record paths differ only in case, so their ignore rules can't be judged apart: "
        "design/fixtures. Nothing was written."
    )


@pytest.mark.parametrize(
    "document",
    [
        "product.yaml",
        "requirements.yaml",
        "bom.csv",
        "verification.csv",
        "parts/LMP-0001/part.yaml",
        f"manufacturing/{MANUFACTURING_DOCUMENTS[0]}.yaml",
        "manufacturing/guidelines/sheet-metal.yaml",
        "decisions/DR-001-material.md",
    ],
)
def test_record_ignored_refuses_a_rule_that_excludes_a_record_document(tmp_path: Path, document: str) -> None:
    """P1 (delta3): only a file the record reader never opens may be left out; a rule that excludes a record
    document is `ignores.record_document_ignored`, naming the document alone. The YAML and Markdown files the
    same rules exclude beside a part, among the decisions and below the guidelines are supporting files."""
    outside = tmp_path / "outside"
    supporting = ["parts/LMP-0001/notes.yaml", "decisions/notes.md", "manufacturing/guidelines/old/a.yaml"]
    _plant(outside, "design/.gitignore", f"/{document}\nnotes.*\n/manufacturing/guidelines/old/\n".encode())
    for path in [document, *supporting]:
        _plant(outside, f"design/{path}")

    refused = record_ignored(ProjectLayout(outside), [".gitignore", document, *supporting], environ=_GIT_ENV)

    assert isinstance(refused, Finding)
    assert refused.code == "ignores.record_document_ignored"
    assert refused.message == (
        "The record's own ignore rules exclude record documents that the record reader opens: "
        f"design/{document}. Nothing was written."
    )


def test_record_ignored_with_a_git_that_can_t_run_is_git_unavailable(project: Path) -> None:
    unavailable = record_ignored(ProjectLayout(project), ["a.pdf"], environ={"PATH": ""})

    assert not isinstance(unavailable, frozenset)
    assert unavailable.code == "version.git_unavailable"
