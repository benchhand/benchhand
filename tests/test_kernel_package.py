# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kernel providers' package, manifests and locks (spec 016, FR-006, FR-052, FR-063; research R1).

These run in the workspace environment, which holds no kernel. The kernel suites themselves run in each kernel's
own environment through `just kernel-test`, in CI's provider-conformance job.
"""

from __future__ import annotations

import hashlib
import importlib.util
import shutil
import subprocess
import tomllib
import zipfile
from pathlib import Path

import pytest
import yaml
from benchhand_core.providers.environments.key import DirectSource
from benchhand_core.providers.environments.lock import parse_resolved_set
from benchhand_core.providers.manifests import load_manifest
from kernel_env import __main__ as cli
from kernel_env.environments import Wheel, lock_bytes, store_wheel
from kernel_env.locks import KERNEL_ROOT, REPO_ROOT, SUITES, LockError

MANIFESTS = KERNEL_ROOT / "manifests"


def _copy(tmp_path: Path) -> Path:
    copy = tmp_path / "kernel"
    shutil.copytree(KERNEL_ROOT, copy, ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"))
    return copy


def test_the_workspace_installs_benchhand_kernel_without_a_kernel() -> None:
    workspace = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "providers/kernel" in workspace["tool"]["uv"]["workspace"]["members"]
    locked = tomllib.loads((REPO_ROOT / "uv.lock").read_text(encoding="utf-8"))
    package = next(entry for entry in locked["package"] if entry["name"] == "benchhand-kernel")
    assert package["source"] == {"editable": "providers/kernel"}
    assert package["dependencies"] == [{"name": "benchhand-provider"}]
    project = tomllib.loads((KERNEL_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["dependencies"] == ["benchhand-provider"]
    assert importlib.util.find_spec("benchhand_kernel") is not None
    for kernel in ("OCP", "build123d", "cadquery", "vtk"):
        assert importlib.util.find_spec(kernel) is None, kernel


@pytest.mark.parametrize(
    ("file", "pins"),
    [
        (
            "kernel-cadquery.toml",
            ["benchhand-kernel==0.0.0", "cadquery==2.8.0", "cadquery-ocp==7.9.3.1.1", "vtk==9.6.2"],
        ),
        (
            "kernel-build123d.toml",
            [
                "benchhand-kernel==0.0.0",
                "build123d==0.13.0",
                "cadquery-ocp-novtk==8.0.1.1.0",
                "bd_warehouse==0.4.0",
                "bd_materials==0.2.6",
            ],
        ),
    ],
)
def test_each_manifest_loads_as_a_kernel_provider_with_three_hooks_its_pins_and_no_residency(
    file: str, pins: list[str]
) -> None:
    manifest = load_manifest(MANIFESTS / file)
    assert manifest.name == file.removesuffix(".toml")
    assert [kind.value for kind in manifest.kinds] == ["kernel"]
    assert [(hook.kind.value, hook.id) for hook in manifest.hooks] == [
        ("kernel", "build"),
        ("kernel", "export"),
        ("kernel", "inspect"),
    ]
    assert manifest.resident is False
    assert "resident" not in tomllib.loads((MANIFESTS / file).read_text(encoding="utf-8"))
    environment = manifest.environment
    assert getattr(environment, "kind", None) == "uv"
    assert getattr(environment, "requires_python", None) == "==3.12.*"
    assert list(getattr(environment, "dependencies", [])) == pins
    lock = getattr(environment, "lock", None)
    assert lock is not None
    assert lock.path == f"locks/{manifest.name}.txt"
    assert lock.sha256 == hashlib.sha256((KERNEL_ROOT / lock.path).read_bytes()).hexdigest()


def test_the_wheel_of_benchhand_kernel_says_mpl_2_0_and_names_no_kernel(tmp_path: Path) -> None:
    uv = shutil.which("uv")
    assert uv is not None
    subprocess.run(
        [uv, "build", "--wheel", "--quiet", "--out-dir", str(tmp_path), str(KERNEL_ROOT)],
        check=True,
        capture_output=True,
        timeout=300,
    )
    (wheel,) = tmp_path.glob("*.whl")
    assert wheel.name == "benchhand_kernel-0.0.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel) as archive:
        metadata = archive.read("benchhand_kernel-0.0.0.dist-info/METADATA").decode("utf-8")
        names = archive.namelist()
    headers = metadata.split("\n\n", 1)[0].splitlines()
    assert "Name: benchhand-kernel" in headers
    assert "License-Expression: MPL-2.0" in headers
    assert "License-File: LICENSE" in headers
    assert [line for line in headers if line.startswith("Requires-Dist:")] == [
        "Requires-Dist: benchhand-provider"
    ]
    assert "benchhand_kernel-0.0.0.dist-info/licenses/LICENSE" in names
    assert "benchhand_kernel/__init__.py" in names


def test_the_lock_check_exits_0_on_the_committed_locks(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["lock", "--check", "--frozen"]) == 0
    assert capsys.readouterr().err == ""


def test_the_lock_check_exits_1_after_one_pin_is_edited(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    copy = _copy(tmp_path)
    assert cli.main(["lock", "--check", "--frozen", "--root", str(copy)]) == 0
    lock = copy / "locks" / "kernel-build123d.txt"
    text = lock.read_text(encoding="utf-8")
    assert "bd-warehouse==0.4.0 \\\n" in text
    lock.write_text(text.replace("bd-warehouse==0.4.0 \\\n", "bd-warehouse==0.3.0 \\\n"), encoding="utf-8")

    assert cli.main(["lock", "--check", "--frozen", "--root", str(copy)]) == 1
    assert capsys.readouterr().err.splitlines() == [
        "kernel-lock: kernel-build123d.txt isn't the export of its uv.lock",
        "kernel-lock: kernel-build123d.toml: its lock sha256 isn't the sha256 of kernel-build123d.txt",
    ]


def test_the_lock_check_exits_1_when_a_manifest_pin_differs_from_its_lock_project(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    copy = _copy(tmp_path)
    manifest = copy / "manifests" / "kernel-cadquery.toml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace('"cadquery==2.8.0"', '"cadquery==2.8.1"'),
        encoding="utf-8",
    )

    assert cli.main(["lock", "--check", "--frozen", "--root", str(copy)]) == 1
    assert capsys.readouterr().err.splitlines() == [
        "kernel-lock: kernel-cadquery.toml: its dependencies aren't its lock project's"
    ]


def test_a_test_lock_that_drifts_fails_the_check(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    copy = _copy(tmp_path)
    test_lock = copy / "locks" / "standalone.test.txt"
    test_lock.write_text(
        test_lock.read_text(encoding="utf-8") + "extra==1.0 --hash=sha256:" + "0" * 64 + "\n"
    )

    assert cli.main(["lock", "--check", "--frozen", "--root", str(copy)]) == 1
    assert capsys.readouterr().err.splitlines() == [
        "kernel-lock: standalone.test.txt isn't the export of its uv.lock"
    ]


def test_kernel_env_refuses_a_lock_that_does_not_hash_to_its_manifests_sha256(tmp_path: Path) -> None:
    copy = _copy(tmp_path)
    assert (
        lock_bytes(SUITES["cadquery"], copy, test=False)
        == (copy / "locks" / "kernel-cadquery.txt").read_bytes()
    )
    lock = copy / "locks" / "kernel-cadquery.txt"
    lock.write_bytes(lock.read_bytes().replace(b"cadquery==2.8.0", b"cadquery==2.7.0", 1))

    with pytest.raises(
        LockError, match=r"^kernel-cadquery.txt doesn't hash to the sha256 of kernel-cadquery.toml"
    ):
        lock_bytes(SUITES["cadquery"], copy, test=False)


def test_a_workspace_wheel_is_stored_by_its_sha256_and_pinned_as_a_direct_file_with_that_hash(
    tmp_path: Path,
) -> None:
    built = tmp_path / "built" / "benchhand_kernel-0.0.0-py3-none-any.whl"
    built.parent.mkdir()
    built.write_bytes(b"a wheel's bytes")
    digest = hashlib.sha256(b"a wheel's bytes").hexdigest()

    wheel = store_wheel(built, tmp_path / "store")

    assert wheel == Wheel("benchhand-kernel", tmp_path / "store" / digest / built.name, digest)
    assert wheel.path.read_bytes() == b"a wheel's bytes"
    text = wheel.pin() + (KERNEL_ROOT / "locks" / "kernel-build123d.txt").read_text(encoding="utf-8")
    resolved = {dist.name: dist for dist in parse_resolved_set(text, default_index="https://pypi.org/simple")}
    assert resolved["benchhand-kernel"].sha256 == (digest,)
    assert resolved["benchhand-kernel"].source == DirectSource(wheel.path.as_uri())
    assert resolved["build123d"].version == "0.13.0"
    assert resolved["cadquery-ocp-novtk"].version == "8.0.1.1.0"


def test_ci_runs_both_kernel_suites_outside_pull_requests_only() -> None:
    workflow = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    runs = {
        name: "\n".join(step.get("run", "") for step in job.get("steps", []))
        for name, job in workflow["jobs"].items()
    }
    kernel_jobs = sorted(name for name, run in runs.items() if "kernel-test" in run)
    assert kernel_jobs == ["provider-conformance"]
    job = workflow["jobs"]["provider-conformance"]
    assert job["if"] == "github.event_name != 'pull_request'"
    for command in ("just kernel-lock --check", "just kernel-test cadquery", "just kernel-test build123d"):
        assert command in runs["provider-conformance"].splitlines()
