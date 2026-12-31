# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The bounded system git runner (design-v8.7 §12, INV-12): a time limit, an output cap, no git, a failing
status and the environment variables that redirect git to another repository or change its configuration, each
through a stub `git` on a `PATH` of the test's own, and the ones that steer real git through a real repository:
an injected configuration value, a `GIT_DIR`, and a nested checkout whose metadata has gone."""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest
from benchhand_core.env.probe import ProbeLimits
from benchhand_core.project.store import Store, find_store
from benchhand_core.project.system_git import (
    SystemGitFailed,
    SystemGitUnavailable,
    UnavailableReason,
    run_system_git,
)
from job_support import running, wait_until

ROOMY = ProbeLimits(timeout_s=30, max_output_bytes=64 * 1024)
_IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false")


@dataclass(frozen=True)
class Repo:
    """A repository as the runner needs it, for the stub `git` tests that open no real one."""

    git_dir: Path
    workdir: Path


def _repo(folder: Path) -> Repo:
    return Repo(folder / ".git", folder)


def _stub_git(folder: Path, body: str) -> dict[str, str]:
    """An environment whose `git` is a shell script running `body`, for answers real git never gives."""
    folder.mkdir()
    script = folder / "git"
    script.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    script.chmod(0o755)
    return {"PATH": f"{folder}:/usr/bin:/bin"}


def _unavailable(root: Path, environ: dict[str, str], limits: ProbeLimits) -> UnavailableReason:
    with pytest.raises(SystemGitUnavailable) as caught:
        run_system_git(_repo(root), ["status"], limits, environ=environ)
    assert caught.value.code == "git.unavailable"
    return caught.value.reason


def test_a_call_that_ends_with_status_zero_returns_its_output_from_git_pinned_to_the_repository(
    tmp_path: Path,
) -> None:
    environ = _stub_git(tmp_path / "bin", "printf '%s\\n' \"$@\"")

    assert run_system_git(_repo(tmp_path), ["gc", "--quiet"], ROOMY, environ=environ) == (
        f"-C\n{tmp_path}\n--git-dir={tmp_path}/.git\n--work-tree={tmp_path}\ngc\n--quiet\n".encode()
    )


def test_a_call_with_no_root_runs_git_with_the_arguments_alone(tmp_path: Path) -> None:
    environ = _stub_git(tmp_path / "bin", "printf '%s\\n' \"$@\"")

    assert run_system_git(None, ["--version"], ROOMY, environ=environ) == b"--version\n"


def test_a_git_that_does_not_end_within_its_time_is_ended_with_its_descendant_and_gives_timeout(
    tmp_path: Path,
) -> None:
    pids = tmp_path / "pids"
    environ = _stub_git(tmp_path / "bin", f"sleep 60 &\necho $$ $! > {pids}\nwait")

    assert _unavailable(tmp_path, environ, ProbeLimits(0.5, 1024)) is UnavailableReason.timeout

    git_pid, descendant = (int(pid) for pid in pids.read_text().split())
    for pid in (git_pid, descendant):
        assert wait_until(lambda pid=pid: not running(pid), 30), f"process {pid} survived the call"


def test_a_git_that_writes_past_its_output_cap_is_ended_and_gives_output_too_long(tmp_path: Path) -> None:
    environ = _stub_git(tmp_path / "bin", "exec head -c 1000000 /dev/zero")

    assert _unavailable(tmp_path, environ, ProbeLimits(30, 1024)) is UnavailableReason.output_too_long


def test_a_git_that_writes_without_end_stops_at_the_cap_not_at_the_time_limit(tmp_path: Path) -> None:
    environ = _stub_git(tmp_path / "bin", "exec yes")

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
        run_system_git(_repo(tmp_path), ["gc"], ROOMY, environ=environ)

    assert (caught.value.code, caught.value.status) == ("git.failed", 3)
    assert "secret" not in str(caught.value)
    assert "out" not in str(caught.value)


def test_a_git_killed_by_a_signal_gives_failed_with_a_non_zero_status(tmp_path: Path) -> None:
    environ = _stub_git(tmp_path / "bin", "kill -9 $$")

    with pytest.raises(SystemGitFailed) as caught:
        run_system_git(_repo(tmp_path), ["gc"], ROOMY, environ=environ)

    assert caught.value.status == -9


def _git_local_environment() -> list[str]:
    """The variables git itself names as repository-local, as this git reports them. `GIT_IMPLICIT_WORK_TREE` is
    left out: git sets it for the children it starts and never reads it from a caller."""
    listed = subprocess.run(
        ["git", "rev-parse", "--local-env-vars"],
        capture_output=True,
        text=True,
        check=True,
        env={"PATH": os.environ["PATH"]},
    ).stdout.split()
    assert "GIT_DIR" in listed, "git no longer lists its repository-local variables"
    return [name for name in listed if name != "GIT_IMPLICIT_WORK_TREE"]


def test_the_variables_that_redirect_git_or_configure_it_are_removed_and_the_others_pass_through(
    tmp_path: Path,
) -> None:
    environ = _stub_git(tmp_path / "bin", "env | grep -E '^(GIT_|GNUPGHOME=|SSH_AUTH_SOCK=)' | sort")
    environ |= {name: "elsewhere" for name in _git_local_environment()}
    # benchhand's own policy, beyond git's list: these change which repository git finds or what it reads there,
    # and this git doesn't name them as repository-local.
    environ |= {
        name: "elsewhere" for name in ("GIT_NAMESPACE", "GIT_CEILING_DIRECTORIES", "GIT_QUARANTINE_PATH")
    }
    configuring = ("GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0", "GIT_CONFIG_PARAMETERS")
    environ |= {
        name: "x" for name in (*configuring, "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM")
    }
    environ |= {"GIT_SSH_COMMAND": "ssh -i key", "GNUPGHOME": "/gpg", "SSH_AUTH_SOCK": "/agent"}

    output = run_system_git(_repo(tmp_path), [], ROOMY, environ=environ)

    assert output == b"GIT_SSH_COMMAND=ssh -i key\nGNUPGHOME=/gpg\nSSH_AUTH_SOCK=/agent\n"


@pytest.fixture(autouse=True)
def ambient_redirects(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A developer's shell may hold `GIT_DIR` and its kin: set them to nothing that exists, so a setup that let
    them through would fail here, not write into a repository outside `tmp_path`."""
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.setenv(name, str(tmp_path / "ambient" / name))


def _plain(home: Path) -> dict[str, str]:
    """An environment for setting up a real repository: no variable that redirects git or configures it, and no
    configuration of the machine, so setup never writes outside the folder it is given."""
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(home),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
    }


def _git(folder: Path, home: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(folder), *_IDENTITY, *args], check=True, capture_output=True, env=_plain(home)
    )


def _repository(folder: Path, home: Path, branch: str) -> Path:
    folder.mkdir(parents=True)
    _git(folder, home, "init", "-q", "-b", branch)
    _git(folder, home, "commit", "-q", "--allow-empty", "-m", "first")
    return folder


def _opened(folder: Path) -> Store:
    store = find_store(folder)
    assert isinstance(store, Store)
    return store


def _call(store: Store, home: Path, args: list[str], extra: dict[str, str] | None = None) -> bytes:
    return run_system_git(store, args, ROOMY, environ=_plain(home) | (extra or {}))


def test_real_git_acts_on_the_root_though_git_dir_names_another_repository(tmp_path: Path) -> None:
    ours = _opened(_repository(tmp_path / "ours", tmp_path, "ours"))
    other = _repository(tmp_path / "other", tmp_path, "other")

    output = _call(ours, tmp_path, ["symbolic-ref", "--short", "HEAD"], {"GIT_DIR": str(other / ".git")})

    assert output == b"ours\n"


def test_real_git_ignores_a_configuration_value_the_environment_injects(tmp_path: Path) -> None:
    store = _opened(_repository(tmp_path / "ours", tmp_path, "main"))
    _git(store.workdir, tmp_path, "config", "user.name", "from the repository")
    injected = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "user.name", "GIT_CONFIG_VALUE_0": "injected"}

    assert _call(store, tmp_path, ["config", "user.name"]) == b"from the repository\n"
    assert _call(store, tmp_path, ["config", "user.name"], injected) == b"from the repository\n"
    assert _call(
        store, tmp_path, ["config", "user.name"], {"GIT_CONFIG_PARAMETERS": "'user.name=injected'"}
    ) == (b"from the repository\n")


def test_a_nested_checkout_whose_metadata_is_gone_is_refused_not_answered_by_the_repository_around_it(
    tmp_path: Path,
) -> None:
    _repository(tmp_path / "outer", tmp_path, "outer")
    inner = _opened(_repository(tmp_path / "outer" / "inner", tmp_path, "inner"))
    assert _call(inner, tmp_path, ["symbolic-ref", "--short", "HEAD"]) == b"inner\n"

    shutil.move(inner.git_dir, tmp_path / "moved")

    with pytest.raises(SystemGitFailed) as caught:
        _call(inner, tmp_path, ["symbolic-ref", "--short", "HEAD"])
    assert caught.value.code == "git.failed"
