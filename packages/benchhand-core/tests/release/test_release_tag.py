# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The release kill table and the release tag: a kill at each row and a fresh open, a rerun of ``release.compose``,
an older zip a newer approval leaves, a name that holds other bytes, and a signing git that doesn't answer (design-v8.7
§5 Release, kill table; §12 Bounded system git; V7-8; bead bhn-hdcaj.6, M4.6).

Each kill forks a child that runs the real :func:`~benchhand_core.release.approve.approve` or
:func:`~benchhand_core.release.compose.compose` to a named pause point, then kills it with ``SIGKILL`` and opens the
project afresh, with no cleanup between. On main, ``benchhand_core.release.compose`` doesn't exist."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import subprocess
import tempfile
import time
import tomllib
import traceback
import zipfile
from collections.abc import Callable
from pathlib import Path

import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_core.env.probe import ProbeLimits
from benchhand_core.project import refs
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.pause import PAUSE_AT, PAUSE_DIR, pause, signal_file
from benchhand_core.project.ulid import new_ulid
from benchhand_core.project.write_stop import WriteStopped
from benchhand_core.release import approve as approving
from benchhand_core.release import compose as composing
from benchhand_core.release import pending as pending_release
from benchhand_core.release import tag as tagging
from benchhand_core.release.approve import approve
from benchhand_core.release.compose import compose
from benchhand_core.release.pending import pending_ref
from project.save_support import World

from release.test_release import _approval, _code
from release.test_release_compose import (
    approved,
    built,
    composed,
    exports,
    prepared,
    repo_of,
    tag_message,
)
from release.test_release_compose import no_signing_key as no_signing_key

_WAIT_SECONDS = 60.0
_POLL_SECONDS = 0.01
_RELEASES = "refs/tags/release/"


def _kill_at(project: World, point: str, action: Callable[[], object]) -> None:
    """Run ``action`` in a forked child that stops at the pause point ``point``, and kill it there."""
    pauses = project.root.parent / f"pauses-{new_ulid()}"
    pauses.mkdir()
    pid = os.fork()
    if pid == 0:  # the child: run, and leave without any of pytest's cleanup
        status = 0
        try:
            os.environ[PAUSE_DIR] = str(pauses)
            os.environ[PAUSE_AT] = point
            with fault_hook(pause):
                action()
        except BaseException:
            (pauses / "error").write_text(traceback.format_exc())
            status = 1
        finally:
            os._exit(status)
    ready = signal_file(pauses, point, "ready")
    deadline = time.monotonic() + _WAIT_SECONDS
    while not ready.exists():
        done, _ = os.waitpid(pid, os.WNOHANG)
        error = pauses / "error"
        assert not done, f"the child left before {point}: {error.read_text() if error.exists() else ''}"
        assert time.monotonic() < deadline, f"the child never reached {point}"
        time.sleep(_POLL_SECONDS)
    os.kill(pid, signal.SIGKILL)
    os.waitpid(pid, 0)
    shutil.rmtree(pauses)


def _release_tags(project: World) -> list[str]:
    return sorted(name for name in repo_of(project).references if name.startswith(_RELEASES))


def _codes(project: World) -> list[str]:
    return [each.code for each in project.open().findings if each.code.startswith("release.")]


def _kill_compose_at(project: World, version: str, point: str) -> None:
    opened = project.open()
    _kill_at(project, point, lambda: compose(opened, version))


@pytest.fixture
def lamp(tmp_path: Path) -> tuple[World, str]:
    return built(tmp_path)


def test_a_kill_before_the_pending_ref_leaves_nothing_pending_and_compose_is_not_approved(
    lamp: tuple[World, str],
) -> None:
    """Row 1 [V7-8]: approve is killed after its records are written and before the pending ref. An open reports
    nothing pending, ``release.compose`` returns ``release.not_approved``, and ``exports/`` gains no file."""
    project, version = lamp
    opened, approval = project.open(), _approval(prepared(project, version))

    _kill_at(project, "release.recorded", lambda: approve(opened, approval))

    assert _codes(project) == []
    assert repo_of(project).references.get(pending_ref(project.open().project_id, version)) is None
    assert _code(compose(project.open(), version)) == "release.not_approved"
    assert not (project.folder / "exports").exists()
    assert _release_tags(project) == []


def test_a_kill_after_the_pending_ref_is_reported_and_a_rerun_composes_and_tags_it(
    lamp: tuple[World, str],
) -> None:
    """Row 2: approve is killed after the pending ref, before its B2. An open reports ``release.interrupted``, and a
    rerun of ``release.compose`` composes from the stored approval, tags it and deletes the pending ref."""
    project, version = lamp
    opened, approval = project.open(), _approval(prepared(project, version))
    _kill_at(project, "ref.created", lambda: approve(opened, approval))
    assert _codes(project) == ["release.interrupted"]

    found = composed(project, version)

    message = tag_message(project, found.release_tag)
    assert exports(project) == {message.zip.name: message.zip.sha256}
    assert message.zip.sha256 == found.zip_sha256
    assert _codes(project) == []
    assert repo_of(project).references.get(pending_ref(project.open().project_id, version)) is None


def _approved_just_before_midnight(project: World, version: str) -> None:
    """The approval is dated the last second of 2026-11-02 UTC, so every later clock the compose and its rerun read
    is past that midnight."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(approving, "_now", lambda: "2026-11-02T23:59:59Z")
        approved(project, version)


def _okh_release_date(project: World, zip_path: str) -> str:
    with zipfile.ZipFile(project.folder / zip_path) as archive:
        return tomllib.loads(archive.read("okh.toml").decode("utf-8"))["release_date"]


def test_a_kill_after_the_zip_link_reruns_to_the_same_zip_bytes_and_name_and_tags_it(
    lamp: tuple[World, str],
) -> None:
    """Row 3: compose is killed with the zip linked in ``exports/`` and no tag. An open reports
    ``release.interrupted``; a rerun builds the same bytes, finds the name with an equal sha256, accepts it and
    tags it."""
    project, version = lamp
    _approved_just_before_midnight(project, version)
    _kill_compose_at(project, version, "release.zip_linked")
    left = exports(project)
    assert len(left) == 1 and _release_tags(project) == []
    assert _codes(project) == ["release.interrupted"]

    found = composed(project, version)

    assert exports(project) == left
    assert _okh_release_date(project, found.zip) == "2026-11-02"
    assert {Path(found.zip).name: found.zip_sha256} == left
    message = tag_message(project, found.release_tag)
    assert {message.zip.name: message.zip.sha256} == left


def test_a_kill_after_the_release_tag_is_finished_by_the_open_alone(lamp: tuple[World, str]) -> None:
    """Row 4: compose is killed after the release tag's B2 and before the pending ref's delete. The tag's approval
    equals the pending one, so the open deletes the pending ref; no rerun is needed, and one finds the release
    issued."""
    project, version = lamp
    stored = approved(project, version)
    _kill_compose_at(project, version, "release.tagged")
    (tag,) = _release_tags(project)
    name = stored.ref
    assert repo_of(project).references.get(name) is not None

    assert _codes(project) == []

    assert repo_of(project).references.get(name) is None
    message = tag_message(project, tag)
    assert message.approval == stored.approval
    assert exports(project) == {message.zip.name: message.zip.sha256}
    assert _code(compose(project.open(), version)) == "release.released"


def test_a_newer_approval_leaves_the_older_zip_untagged_in_exports(lamp: tuple[World, str]) -> None:
    """A zip composed from an older approval, killed before its tag, stays in ``exports/`` under its own ``sha8``
    when a newer approval replaces the pending one; the release tag names the newer zip."""
    project, version = lamp
    approved(project, version, quote="Release it")
    _kill_compose_at(project, version, "release.zip_linked")
    older = exports(project)
    assert len(older) == 1

    approved(project, version, quote="Release it, with the new words")
    found = composed(project, version)

    now = exports(project)
    assert set(older) < set(now) and len(now) == 2
    assert {name: now[name] for name in older} == older
    message = tag_message(project, found.release_tag)
    assert message.zip.name not in older and now[message.zip.name] == message.zip.sha256


def test_a_zip_name_that_holds_other_bytes_is_a_conflict_and_is_left_as_it_is(
    lamp: tuple[World, str],
) -> None:
    """The zip's name is linked create-only: a file the user put there with other bytes gives
    ``release.zip_conflict``, keeps its bytes, and nothing is tagged."""
    project, version = lamp
    approved(project, version)
    _kill_compose_at(project, version, "release.zip_linked")
    (name,) = exports(project)
    (project.folder / "exports" / name).write_bytes(b"the user's own file\n")

    found = compose(project.open(), version)

    assert _code(found) == "release.zip_conflict"
    assert (project.folder / "exports" / name).read_bytes() == b"the user's own file\n"
    assert _release_tags(project) == []


def _stub_git(folder: Path) -> Path:
    """A ``git`` that, asked to tag, sleeps past any bound; anything else, the read of the signing key that
    :func:`_ssh_signing` sets included, runs the real git."""
    real = shutil.which("git")
    assert real is not None
    folder.mkdir()
    stub = folder / "git"
    lines = ["#!/bin/sh", 'case " $* " in', '  *" tag "*) sleep 30; exit 0 ;;', "esac", f'exec "{real}" "$@"']
    stub.write_text("\n".join(lines) + "\n")
    stub.chmod(0o755)
    return folder


def _ssh_signing(project: World, tmp_path: Path, *, relative: bool = False) -> Path:
    """An SSH signing key in the repository's own configuration, and the allowed-signers file that verifies it; with
    ``relative`` the configured key path is relative to the work tree."""
    key = tmp_path / "signing key"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "owner", "-f", str(key)], check=True)
    for name, value in (
        ("gpg.format", "ssh"),
        ("user.signingkey", os.path.relpath(key, project.root) if relative else str(key)),
        ("user.name", "The owner"),
        ("user.email", "owner@example.com"),
    ):
        project.git("config", name, value)
    signers = tmp_path / "allowed signers"
    signers.write_text(f"owner@example.com {Path(f'{key}.pub').read_text().strip()}\n")
    return signers


@pytest.mark.skipif(shutil.which("ssh-keygen") is None, reason="needs ssh-keygen for a signing key")
def test_a_signing_git_that_times_out_leaves_the_pending_release_for_a_rerun(
    lamp: tuple[World, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§12 runner table, ``git tag -s``: with the signing bound lowered, a ``git`` that sleeps past it gives
    ``release.sign_failed``, no release tag and no unsigned tag, and the pending ref stays. A rerun with a working
    git and a signing key tags the release, signed, with a signature git verifies."""
    project, version = lamp
    stored = approved(project, version)
    signers = _ssh_signing(project, tmp_path)
    monkeypatch.setattr(tagging, "SIGN_LIMITS", ProbeLimits(timeout_s=1.0, max_output_bytes=64 * 1024))
    path = os.environ["PATH"]
    monkeypatch.setenv("PATH", f"{_stub_git(tmp_path / 'stub')}{os.pathsep}{path}")

    started = time.monotonic()
    failed = compose(project.open(), version)

    assert _code(failed) == "release.sign_failed"
    assert isinstance(failed, Finding) and "timeout" in failed.message
    assert time.monotonic() - started < 25
    assert _release_tags(project) == []
    assert str(repo_of(project).references[stored.ref].target) == str(stored.commit)

    monkeypatch.setenv("PATH", path)
    found = composed(project, version)

    assert found.signed and found.findings == ()
    assert _release_tags(project) == [found.release_tag]
    assert tag_message(project, found.release_tag).approval == stored.approval
    verified = subprocess.run(
        ["git", "-C", str(project.root), "-c", f"gpg.ssh.allowedSignersFile={signers}", "verify-tag",
         found.release_tag.removeprefix("refs/tags/")],
        capture_output=True, check=False,
    )  # fmt: skip
    assert verified.returncode == 0, verified.stderr
    assert hashlib.sha256((project.folder / found.zip).read_bytes()).hexdigest() == found.zip_sha256
    assert repo_of(project).references.get(stored.ref) is None


@pytest.mark.skipif(shutil.which("ssh-keygen") is None, reason="needs ssh-keygen for a signing key")
def test_a_signing_key_path_relative_to_the_work_tree_signs_the_release_tag(
    lamp: tuple[World, str], tmp_path: Path
) -> None:
    """PR #1426 delta review, P2: the signing git runs against a scratch git dir, but in the project's work tree, so a
    ``user.signingkey`` that is relative to the checkout resolves as it does for the owner's own ``git tag -s``."""
    project, version = lamp
    approved(project, version)
    signers = _ssh_signing(project, tmp_path, relative=True)

    found = composed(project, version)

    assert found.signed and found.findings == ()
    verified = subprocess.run(
        ["git", "-C", str(project.root), "-c", f"gpg.ssh.allowedSignersFile={signers}", "verify-tag",
         found.release_tag.removeprefix("refs/tags/")],
        capture_output=True, check=False,
    )  # fmt: skip
    assert verified.returncode == 0, verified.stderr


def test_with_no_git_on_the_path_the_release_tag_is_unsigned_with_its_warning(
    lamp: tuple[World, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only no git, or no ``user.signingkey``, gives an unsigned tag: with no git on ``PATH`` the release is tagged
    by benchhand itself, with the warning ``release.unsigned``."""
    project, version = lamp
    approved(project, version)
    empty = tmp_path / "empty bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))

    found = composed(project, version)

    assert not found.signed and [each.code for each in found.findings] == ["release.unsigned"]
    assert _release_tags(project) == [found.release_tag]


def _held_git(folder: Path, gate: Path) -> Path:
    """A ``git`` that, asked to tag while ``gate/hold`` exists, writes ``gate/ready`` and waits for ``gate/go`` before
    it runs the real git, then writes ``gate/done``; anything else runs the real git. It is a child of compose that
    outlives it, as a signing git started in its own session does."""
    real = shutil.which("git")
    assert real is not None
    folder.mkdir()
    stub = folder / "git"
    stub.write_text(
        "#!/bin/sh\n"
        f'gate="{gate}"\n'
        'case " $* " in\n'
        '  *" tag "*)\n'
        '    if [ -e "$gate/hold" ]; then\n'
        '      touch "$gate/ready"\n'
        '      while [ ! -e "$gate/go" ]; do sleep 0.05; done\n'
        f'      "{real}" "$@"; status=$?\n'
        '      touch "$gate/done"\n'
        '      exit "$status"\n'
        "    fi ;;\n"
        "esac\n"
        f'exec "{real}" "$@"\n'
    )
    stub.chmod(0o755)
    return folder


def _wait_for(path: Path, pid: int | None = None) -> None:
    deadline = time.monotonic() + _WAIT_SECONDS
    while not path.exists():
        if pid is not None:
            done, _ = os.waitpid(pid, os.WNOHANG)
            assert not done, f"compose ended before {path.name}"
        assert time.monotonic() < deadline, f"{path.name} never appeared"
        time.sleep(_POLL_SECONDS)


@pytest.mark.skipif(shutil.which("ssh-keygen") is None, reason="needs ssh-keygen for a signing key")
def test_a_signing_git_that_outlives_its_killed_compose_never_tags_the_older_approval(
    lamp: tuple[World, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1426 review r1, P0: compose is killed while its signing git waits, before it writes a tag, and a newer
    approval replaces the pending one. When the old signer then finishes, no release tag appears, since the signer
    never has the release ref; the newer approval composes and is tagged, and both zips stay, only the newer one
    tagged."""
    project, version = lamp
    approved(project, version, quote="Release it")
    _ssh_signing(project, tmp_path)
    gate = tmp_path / "gate"
    gate.mkdir()
    (gate / "hold").touch()
    monkeypatch.setenv("PATH", f"{_held_git(tmp_path / 'held', gate)}{os.pathsep}{os.environ['PATH']}")
    scratch = tmp_path / "tmp"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    opened = project.open()
    pid = os.fork()
    if pid == 0:  # the child: compose, and leave without any of pytest's cleanup
        try:
            compose(opened, version)
        finally:
            os._exit(0)
    _wait_for(gate / "ready", pid)
    os.kill(pid, signal.SIGKILL)
    os.waitpid(pid, 0)
    older = exports(project)
    assert len(older) == 1

    (gate / "hold").unlink()
    newer = approved(project, version, quote="Release it, with the new words")
    (gate / "go").touch()
    _wait_for(gate / "done")

    assert _release_tags(project) == []
    found = composed(project, version)
    assert found.signed
    assert _release_tags(project) == [found.release_tag]
    message = tag_message(project, found.release_tag)
    assert message.approval == newer.approval
    now = exports(project)
    assert set(older) < set(now) and len(now) == 2
    assert message.zip.name not in older and now[message.zip.name] == message.zip.sha256


@pytest.mark.parametrize("recovery", ["open", "compose"])
def test_a_release_tag_whose_sync_fails_keeps_the_pending_ref_until_its_sync_succeeds(
    lamp: tuple[World, str], monkeypatch: pytest.MonkeyPatch, recovery: str
) -> None:
    """PR #1426 review r1, P0: B2 fails only for the release tag. Compose gives ``store.sync_failed`` with
    ``published: true`` (M5.5), the tag and
    the pending ref both in place; while the fault stays, neither an open nor a direct compose deletes the pending
    ref. Once the sync succeeds, each recovery syncs the release tag before it deletes the pending ref."""
    project, version = lamp
    stored = approved(project, version)
    events: list[tuple[str, str]] = []
    fault = {"on": True}
    synced, synced_found = refs.sync_file, refs._sync_ref_file

    def failing(path: Path) -> None:
        events.append(("sync", path.as_posix()))
        if fault["on"] and _RELEASES in path.as_posix():
            raise OSError(5, "Input/output error")

    def sync_file(path: Path) -> None:
        failing(path)
        synced(path)

    def sync_found(fd: int, path: Path) -> None:  # sync_ref's B2 again on a ref it finds in place
        failing(path)
        synced_found(fd, path)

    def recorded(deleted: Callable[..., None]) -> Callable[..., None]:
        def delete_ref(store: object, name: str, old: pygit2.Oid) -> None:
            events.append(("delete", name))
            deleted(store, name, old)

        return delete_ref

    monkeypatch.setattr(refs, "sync_file", sync_file)
    monkeypatch.setattr(refs, "_sync_ref_file", sync_found)
    monkeypatch.setattr(composing, "delete_ref", recorded(composing.delete_ref))
    monkeypatch.setattr(pending_release, "delete_ref", recorded(pending_release.delete_ref))
    tag = f"{_RELEASES}v{version}"

    first = compose(project.open(), version)
    assert isinstance(first, WriteStopped), first
    assert (first.finding.code, first.published) == ("store.sync_failed", True)
    assert _release_tags(project) == [tag]
    assert repo_of(project).references.get(stored.ref) is not None
    opened = project.open()
    assert "store.sync_failed" in [each.code for each in opened.findings]
    again = compose(opened, version)
    assert isinstance(again, WriteStopped), again
    assert (again.finding.code, again.published) == ("store.sync_failed", True)
    assert repo_of(project).references.get(stored.ref) is not None
    assert ("delete", stored.ref) not in events

    fault["on"] = False
    events.clear()
    if recovery == "open":
        assert _codes(project) == []
    else:
        # the open taken while the fault was on, so compose recovers it alone
        found = compose(opened, version)
        assert isinstance(found, composing.Composed) and found.release_tag == tag, found

    assert repo_of(project).references.get(stored.ref) is None
    tag_syncs = [at for at, event in enumerate(events) if event[0] == "sync" and _RELEASES in event[1]]
    deleted = events.index(("delete", stored.ref))
    assert tag_syncs and tag_syncs[0] < deleted


def test_a_release_tag_with_the_approval_on_another_commit_never_settles_the_pending_release(
    lamp: tuple[World, str],
) -> None:
    """PR #1426 review r1, P2: an open settles a pending release only by compose's own check, a release tag that
    targets the approved build commit and holds this approval. A tag with that very message on the version commit
    instead is left as it is, the pending ref stays, and compose names the release released."""
    project, version = lamp
    stored = approved(project, version)
    repo = repo_of(project)
    stored_bytes = pending_release.approval_bytes(repo, stored.commit)
    assert stored_bytes is not None
    raw = json.loads(stored_bytes)
    message = tagging.tag_message(raw, "lamp-fdm-retagged.zip", "0" * 64)
    version_commit = pygit2.Oid(hex=stored.approval.version_commit)
    assert str(version_commit) != stored.approval.build_commit
    repo.create_tag(
        f"release/v{version}",
        version_commit,
        pygit2.enums.ObjectType.COMMIT,
        pygit2.Signature("someone", "someone@example.com"),
        message.decode(),
    )

    assert _codes(project) == []

    assert str(repo_of(project).references[stored.ref].target) == str(stored.commit)
    assert _code(compose(project.open(), version)) == "release.released"
    assert repo_of(project).references.get(stored.ref) is not None
