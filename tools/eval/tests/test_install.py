# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Installing a candidate for a round (spec 017 FR-001, FR-004; SEC-009): a wheel whose sum is missing from or
differs from ``SHA256SUMS`` is refused, so is a version that differs from the tag, no attestation check runs, and
the manifest validates and lists every FR-004 field. The external tools are faked at the command seam."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from release_eval import install
from release_eval.install import (
    MANIFEST_SCHEMA,
    InstallRefusedError,
    check_version,
    eval_root,
    install_candidate,
    verify_wheels,
    write_manifest,
)
from release_eval.results import manifest_digest, result_line

TAG = "rc/v0.3.0-rc.10"
COMMIT = "a" * 40
HARNESS = "b" * 40
HOST_WHEELS = ("benchhand-0.3.0rc10-py3-none-any.whl", "benchhand_core-0.3.0rc10-py3-none-any.whl")
WHEELS = (
    *HOST_WHEELS,
    "benchhand_flatmat-1.1.0-py3-none-any.whl",
    "benchhand_solver_calculix-0.1.0-py3-none-any.whl",
    "benchhand_topopt_scikit-1.0.0-py3-none-any.whl",
)
"""The release's wheels: the host's, and those of the providers built from a folder of their own, which only each
provider's own environment installs."""


def release(folder: Path, sums: dict[str, str] | None = None) -> None:
    """Wheels and a ``SHA256SUMS`` as ``gh release download`` leaves them; ``sums`` overrides lines."""
    folder.mkdir(parents=True, exist_ok=True)
    lines = []
    for name in WHEELS:
        (folder / name).write_bytes(f"wheel {name}".encode())
        lines.append(f"{hashlib.sha256((folder / name).read_bytes()).hexdigest()}  {name}")
    lines.append(f"{'c' * 64}  benchhand-0.3.0rc10.tar.gz")
    text = "\n".join(lines) + "\n"
    for name, digest in (sums or {}).items():
        text = "\n".join(line for line in text.splitlines() if not line.endswith(name)) + "\n"
        if digest:
            text += f"{digest}  {name}\n"
    (folder / "SHA256SUMS").write_text(text)


def test_matching_sums_verify_every_wheel(tmp_path: Path) -> None:
    release(tmp_path)

    assert sorted(verify_wheels(tmp_path)) == sorted(WHEELS)


def test_a_wheel_whose_sum_differs_from_sha256sums_is_refused(tmp_path: Path) -> None:
    release(tmp_path, {WHEELS[1]: "0" * 64})

    with pytest.raises(InstallRefusedError, match=f"{WHEELS[1]} has sha256"):
        verify_wheels(tmp_path)


def test_a_wheel_missing_from_sha256sums_is_refused(tmp_path: Path) -> None:
    release(tmp_path, {WHEELS[0]: ""})

    with pytest.raises(InstallRefusedError, match=f"{WHEELS[0]} is missing from SHA256SUMS"):
        verify_wheels(tmp_path)


def test_a_version_that_differs_from_the_tag_is_refused(tmp_path: Path) -> None:
    def prints_rc9(argv: Sequence[str | Path], cwd: Path) -> str:
        return "0.3.0rc9\n"

    with pytest.raises(InstallRefusedError, match="0.3.0rc9"):
        check_version(tmp_path / "benchhand", "0.3.0rc10", prints_rc9)
    check_version(tmp_path / "benchhand", "0.3.0rc9", prints_rc9)


class FakeTools:
    """``gh``, ``uv``, ``git`` and the version probes, recorded; ``benchhand version`` prints ``version``."""

    def __init__(self, version: str = "0.3.0rc10") -> None:
        self.version = version
        self.argvs: list[list[str]] = []

    def __call__(self, argv: Sequence[str | Path], cwd: Path) -> str:
        words = [str(part) for part in argv]
        self.argvs.append(words)
        if words[:3] == ["gh", "release", "download"]:
            release(Path(words[words.index("-D") + 1]))
        if words[0].endswith("/benchhand"):
            return self.version + "\n"
        if words[:2] == ["git", "rev-list"]:
            return COMMIT + "\n"
        if words[:2] == ["git", "rev-parse"]:
            return HARNESS + "\n"
        if words[0] in ("freecadcmd", "claude", "codex", "pi"):
            raise FileNotFoundError(words[0])
        if "importlib.metadata" in " ".join(words):
            raise install.CommandFailedError("not installed")
        return ""


def test_an_install_runs_no_attestation_check_and_makes_a_valid_manifest(tmp_path: Path) -> None:
    tools = FakeTools()

    installation = install_candidate(TAG, tmp_path / "scratch", tools)

    assert not [argv for argv in tools.argvs if "attestation" in argv]
    assert ["gh", "release", "download", TAG] == tools.argvs[0][:4]
    installs = [argv for argv in tools.argvs if argv[:3] == ["uv", "pip", "install"]]
    assert len(installs) == 1
    assert sorted(Path(word).name for word in installs[0] if word.endswith(".whl")) == sorted(HOST_WHEELS)
    assert installation.python == tmp_path / "scratch" / "venv" / "bin" / "python"
    assert (installation.suite / "release_eval" / "oracles.py").is_file()

    document = installation.manifest.document()
    Draft202012Validator(json.loads(MANIFEST_SCHEMA.read_text())).validate(document)
    assert set(document) == {"round", "tag", "commit", "wheels", "harness_revision", "platform", "found"}
    assert (document["round"], document["tag"], document["commit"]) == ("rc10", TAG, COMMIT)
    assert sorted(document["wheels"]) == sorted(WHEELS)
    assert installation.manifest.harness_revision == document["harness_revision"] == HARNESS
    assert document["found"] == {
        "freecad": None,
        "kernels": {"build123d": None, "cadquery": None},
        "hosts": {"claude": None, "codex": None, "pi": None},
    }


def test_the_download_names_the_repository_release_toml_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ``-R`` value comes from release.toml (ADR-0015), not a literal in the installer."""
    on_disk = tomllib.loads((install.CHECKOUT / "release.toml").read_text(encoding="utf-8"))["repo"]
    tools = FakeTools()
    install_candidate(TAG, tmp_path / "one", tools)
    assert tools.argvs[0][tools.argvs[0].index("-R") + 1] == on_disk

    monkeypatch.setattr(install, "release_repo", lambda: "someone/else")
    tools = FakeTools()
    install_candidate(TAG, tmp_path / "two", tools)
    assert tools.argvs[0][tools.argvs[0].index("-R") + 1] == "someone/else"


def test_an_install_refuses_a_candidate_whose_version_differs_from_the_tag(tmp_path: Path) -> None:
    with pytest.raises(InstallRefusedError, match="0.3.0rc9"):
        install_candidate(TAG, tmp_path / "scratch", FakeTools(version="0.3.0rc9"))


def test_an_install_refuses_a_stable_tag_and_a_scratch_inside_the_checkout(tmp_path: Path) -> None:
    with pytest.raises(InstallRefusedError, match="isn't a candidate tag"):
        install_candidate("v0.3.0", tmp_path / "scratch", FakeTools())
    with pytest.raises(InstallRefusedError, match="inside the checkout"):
        install_candidate(TAG, install.CHECKOUT / "scratch", FakeTools())


def test_the_manifest_is_written_under_its_round_and_each_result_line_carries_its_digest(
    tmp_path: Path,
) -> None:
    installation = install_candidate(TAG, tmp_path / "scratch", FakeTools())

    path = write_manifest(tmp_path / "eval", installation.manifest)
    line = json.loads(result_line(manifest_digest(path), {"case": "S013-US2-AS3", "status": "pass"}))

    assert path == tmp_path / "eval" / "rc10" / "manifest.json"
    assert json.loads(path.read_text()) == installation.manifest.document()
    assert line["manifest"] == hashlib.sha256(path.read_bytes()).hexdigest()


def test_the_copied_suite_imports_the_result_helpers_with_inherited_paths_cleared(tmp_path: Path) -> None:
    installation = install_candidate(TAG, tmp_path / "scratch", FakeTools())
    environ = {key: value for key, value in os.environ.items() if key not in ("PYTHONPATH", "VIRTUAL_ENV")}
    smoke = (
        "import release_eval.results as results\n"
        "print(results.__file__)\n"
        "print(results.result_line('d' * 64, {'case': 'S013-US2-AS3'}))\n"
    )

    done = subprocess.run(
        [sys.executable, "-c", smoke],
        cwd=installation.suite,
        env=environ,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )

    assert done.returncode == 0, done.stderr
    module, line = done.stdout.splitlines()
    assert Path(module).is_relative_to(installation.suite)
    assert json.loads(line)["manifest"] == "d" * 64


def test_a_manifest_missing_a_field_is_refused(tmp_path: Path) -> None:
    installation = install_candidate(TAG, tmp_path / "scratch", FakeTools())
    schema = Draft202012Validator(json.loads(MANIFEST_SCHEMA.read_text()))
    document = installation.manifest.document()

    for field in document:
        assert not schema.is_valid({key: value for key, value in document.items() if key != field}), field


def test_rounds_keep_their_files_under_the_main_repository_s_agent_scratch(tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    subprocess.run(["git", "init", "--quiet", repository], check=True)

    assert eval_root(repository) == (repository / ".git" / "agent-scratch" / "eval").resolve()
