# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``task companion-flow`` runs in the caller's environment, which can be a git hook's: it must leave the caller's
index alone and write only the two flow files."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest
from companion_flow_support import BIOME, FIXTURE, SOURCE, refresh
from git_support import git


@pytest.mark.skipif(
    not BIOME.is_file() and os.environ.get("CI") != "true", reason="needs `pnpm install` in ui/ for biome"
)
@pytest.mark.enable_socket
def test_a_refresh_run_with_the_callers_git_index_exported_leaves_that_index_head_and_staged_diff_alone(
    tmp_path: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    git(checkout, "init", "-q", "-b", "main")
    (checkout / "a.txt").write_text("1\n2\n3\n")
    git(checkout, "add", "a.txt")
    git(checkout, "commit", "-q", "-m", "first")
    (checkout / "a.txt").write_text("one\n2\n3\n")
    git(checkout, "add", "a.txt")
    (checkout / "a.txt").write_text("one\n2\nthree\n")  # a partial stage: the second edit is not staged
    index = checkout / ".git" / "index"
    before = (index.read_bytes(), git(checkout, "diff", "--cached"), git(checkout, "rev-parse", "HEAD"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(index))
    # A cold checkout's `pnpm exec` prints its progress to stdout: a pnpm that does so must not reach the flow file.
    fake_bin = tmp_path_factory.mktemp("fake-bin")
    fake_pnpm = fake_bin / "pnpm"
    fake_pnpm.write_text("#!/bin/sh\necho 'Scope: all 2 workspace projects'\n")
    fake_pnpm.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ['PATH']}")
    source, fixture = tmp_path / "lamp-flow.json", tmp_path / "flow.json"
    shutil.copy(SOURCE, source)
    fixture.write_bytes(b"{}\n")  # stale, so the run has something to replace

    refresh(source, fixture)

    after = (index.read_bytes(), git(checkout, "diff", "--cached"), git(checkout, "rev-parse", "HEAD"))
    assert after == before
    assert source.read_bytes() == SOURCE.read_bytes()
    assert fixture.read_bytes() == FIXTURE.read_bytes()
    assert sorted(path.name for path in tmp_path.iterdir()) == ["checkout", "flow.json", "lamp-flow.json"]
