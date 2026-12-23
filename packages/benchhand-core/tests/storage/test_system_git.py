# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The bounded system git runner (design-v8.7 §12, INV-12): a time limit, an output cap, no git, a failing
status and the environment variables that redirect git to another repository, each through a stub `git` on a
`PATH` of the test's own, and the one that steers real git through a real repository."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from benchhand_core.env.probe import ProbeLimits
from benchhand_core.storage.system_git import (
    REPOSITORY_OVERRIDES,
    SystemGitFailed,
    SystemGitUnavailable,
    UnavailableReason,
    run_system_git,
)

ROOMY = ProbeLimits(timeout_s=30, max_output_bytes=64 * 1024)
_IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false")


def _stub_git(folder: Path, body: str) -> dict[str, str]:
    """An environment whose `git` is a shell script running `body`, for answers real git never gives."""
    folder.mkdir()
    script = folder / "git"
    script.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    script.chmod(0o755)
    return {"PATH": f"{folder}:/usr/bin:/bin"}


def _unavailable(root: Path, environ: dict[str, str], limits: ProbeLimits) -> UnavailableReason:
    with pytest.raises(SystemGitUnavailable) as caught:
        run_system_git(root, ["status"], limits, environ=environ)
    assert caught.value.code == "git.unavailable"
    return caught.value.reason


def test_a_call_that_ends_with_status_zero_returns_its_output_from_git_run_in_the_root(
    tmp_path: Path,
) -> None:
    environ = _stub_git(tmp_path / "bin", "printf '%s\\n' \"$@\"")

    assert run_system_git(tmp_path, ["gc", "--quiet"], ROOMY, environ=environ) == (
        f"-C\n{tmp_path}\ngc\n--quiet\n".encode()
    )


def test_a_call_with_no_root_runs_git_with_the_arguments_alone(tmp_path: Path) -> None:
    environ = _stub_git(tmp_path / "bin", "printf '%s\\n' \"$@\"")

    assert run_system_git(None, ["--version"], ROOMY, environ=environ) == b"--version\n"


def test_a_git_that_does_not_end_within_its_time_is_ended_and_gives_timeout(tmp_path: Path) -> None:
    environ = _stub_git(tmp_path / "bin", "exec sleep 30")

    assert _unavailable(tmp_path, environ, ProbeLimits(0.2, 1024)) is UnavailableReason.timeout


def test_a_git_that_writes_past_its_output_cap_is_ended_and_gives_output_too_long(tmp_path: Path) -> None:
    environ = _stub_git(tmp_path / "bin", "exec head -c 1000000 /dev/zero")

    assert _unavailable(tmp_path, environ, ProbeLimits(30, 1024)) is UnavailableReason.output_too_long


def test_output_on_stderr_counts_toward_the_cap(tmp_path: Path) -> None:
    environ = _stub_git(tmp_path / "bin", "head -c 1000000 /dev/zero >&2")

    assert _unavailable(tmp_path, environ, ProbeLimits(30, 1024)) is UnavailableReason.output_too_long


def test_no_git_on_the_path_gives_not_installed(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()

    assert _unavailable(tmp_path, {"PATH": str(empty)}, ROOMY) is UnavailableReason.not_installed


def test_a_git_in_a_relative_path_entry_is_not_found(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _stub_git(tmp_path / "bin", "echo planted")
    monkeypatch.chdir(tmp_path)

    assert _unavailable(tmp_path, {"PATH": "bin"}, ROOMY) is UnavailableReason.not_installed


def test_a_git_that_cannot_be_started_gives_could_not_run(tmp_path: Path) -> None:
    folder = tmp_path / "bin"
    folder.mkdir()
    script = folder / "git"
    script.write_text("#!/no/such/interpreter\n", encoding="utf-8")
    script.chmod(0o755)

    assert _unavailable(tmp_path, {"PATH": str(folder)}, ROOMY) is UnavailableReason.could_not_run


def test_a_git_that_ends_with_a_status_gives_failed_with_that_status_and_none_of_its_text(
    tmp_path: Path,
) -> None:
    environ = _stub_git(tmp_path / "bin", "echo 'fatal: secret detail' >&2; echo 'out' ; exit 3")

    with pytest.raises(SystemGitFailed) as caught:
        run_system_git(tmp_path, ["gc"], ROOMY, environ=environ)

    assert (caught.value.code, caught.value.status) == ("git.failed", 3)
    assert "secret" not in str(caught.value)
    assert "out" not in str(caught.value)


def test_a_git_killed_by_a_signal_gives_failed_with_a_non_zero_status(tmp_path: Path) -> None:
    environ = _stub_git(tmp_path / "bin", "kill -9 $$")

    with pytest.raises(SystemGitFailed) as caught:
        run_system_git(tmp_path, ["gc"], ROOMY, environ=environ)

    assert caught.value.status == -9


def test_the_variables_that_redirect_git_are_removed_and_the_others_pass_through(tmp_path: Path) -> None:
    environ = _stub_git(tmp_path / "bin", "env | grep -E '^(GIT_|GNUPGHOME=)' | sort")
    environ |= {name: "elsewhere" for name in REPOSITORY_OVERRIDES}
    environ |= {"GIT_SSH_COMMAND": "ssh -i key", "GNUPGHOME": "/gpg"}

    output = run_system_git(tmp_path, [], ROOMY, environ=environ)

    assert output == b"GIT_SSH_COMMAND=ssh -i key\nGNUPGHOME=/gpg\n"
    assert REPOSITORY_OVERRIDES == (
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_COMMON_DIR",
        "GIT_NAMESPACE",
        "GIT_CEILING_DIRECTORIES",
    )


def _repository(folder: Path, branch: str) -> Path:
    folder.mkdir(parents=True)
    for args in (("init", "-q", "-b", branch), ("commit", "-q", "--allow-empty", "-m", "first")):
        subprocess.run(["git", "-C", str(folder), *_IDENTITY, *args], check=True, capture_output=True)
    return folder


def test_real_git_acts_on_the_root_though_git_dir_names_another_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    ours = _repository(tmp_path / "ours", "ours")
    other = _repository(tmp_path / "other", "other")
    environ = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "GIT_DIR": str(other / ".git")}

    output = run_system_git(ours, ["symbolic-ref", "--short", "HEAD"], ROOMY, environ=environ)

    assert output == b"ours\n"
