# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kernel providers' package, manifests and locks (spec 016, FR-006, FR-052, FR-063; research R1).

These run in the workspace environment, which holds no kernel. The kernel suites themselves run in each kernel's
own environment through `task kernel-test`, in CI's provider-conformance job.
"""

from __future__ import annotations

import hashlib
import importlib.util
import shutil
import subprocess
import tarfile
import tomllib
import zipfile
from pathlib import Path

import pytest
from benchhand_core.providers.environments.key import DirectSource
from benchhand_core.providers.environments.lock import parse_resolved_set
from benchhand_core.providers.manifests import load_manifest
from kernel_env import __main__ as cli
from kernel_env.environments import (
    Wheel,
    lock_bytes,
    store_wheel,
    suite_requires_python,
    without_placeholders,
)
from kernel_env.locks import KERNEL_ROOT, REPO_ROOT, SUITES, LockError

MANIFESTS = KERNEL_ROOT / "manifests"
LOCKS = MANIFESTS / "locks"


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
    assert package["dependencies"] == [{"name": "benchhand-provider"}, {"name": "benchhand-sdk"}]
    project = tomllib.loads((KERNEL_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["dependencies"] == ["benchhand-provider", "benchhand-sdk"]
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
                "build123d==0.14.0",
                "cadquery-ocp-novtk==8.0.1.1.0",
                "bd_warehouse==0.4.0",
                "bd_materials==0.2.6",
                "python-fcl==0.7.0.11",
                "pin==4.1.0",
                "lib3mf==2.5.0; platform_machine != 'aarch64' or sys_platform != 'linux'",
                "py-lib3mf==2.5.0; platform_machine == 'aarch64' and sys_platform == 'linux'",
                "trimesh==5.2.6",
            ],
        ),
    ],
)
def test_each_manifest_loads_as_a_kernel_provider_with_three_hooks_its_pins_and_no_residency(
    file: str, pins: list[str]
) -> None:
    manifest = load_manifest(MANIFESTS / file)
    assert manifest.name == file.removesuffix(".toml")
    assert [kind.value for kind in manifest.kinds] == ["kernel", "cli"]
    assert [(hook.kind.value, hook.id) for hook in manifest.hooks] == [
        ("kernel", "build"),
        ("kernel", "export"),
        ("kernel", "inspect"),
        ("cli", "run"),
    ]
    assert manifest.cli is not None
    assert [entry.name for entry in manifest.cli] == ["probe"]
    assert manifest.resident is False
    assert "resident" not in tomllib.loads((MANIFESTS / file).read_text(encoding="utf-8"))
    environment = manifest.environment
    assert getattr(environment, "kind", None) == "uv"
    assert getattr(environment, "requires_python", None) == "==3.12.*"
    assert list(getattr(environment, "dependencies", [])) == pins
    lock = getattr(environment, "lock", None)
    assert lock is not None
    assert lock.path == f"locks/{manifest.name}.txt"
    # spec 010's loader reads a manifest's lock relative to the manifest's folder (providers/inputs.py, lock_file)
    assert lock.sha256 == hashlib.sha256((MANIFESTS / lock.path).read_bytes()).hexdigest()


def _build(kind: str, out: Path) -> Path:
    uv = shutil.which("uv")
    assert uv is not None
    subprocess.run(
        [uv, "build", f"--{kind}", "--quiet", "--out-dir", str(out), str(KERNEL_ROOT)],
        check=True,
        capture_output=True,
        timeout=300,
    )
    (built,) = out.glob("*.whl" if kind == "wheel" else "*.tar.gz")
    return built


SHIPPED = (
    "manifests/kernel-cadquery.toml",
    "manifests/locks/kernel-cadquery.txt",
    "manifests/kernel-build123d.toml",
    "manifests/locks/kernel-build123d.txt",
)
"""Both manifests and the lock each names, relative to the package root, as the wheel and the sdist ship them."""


def test_the_wheel_of_benchhand_kernel_says_mpl_2_0_and_names_no_kernel(tmp_path: Path) -> None:
    wheel = _build("wheel", tmp_path)
    assert wheel.name == "benchhand_kernel-0.0.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel) as archive:
        metadata = archive.read("benchhand_kernel-0.0.0.dist-info/METADATA").decode("utf-8")
        names = archive.namelist()
    headers = metadata.split("\n\n", 1)[0].splitlines()
    assert "Name: benchhand-kernel" in headers
    assert "License-Expression: MPL-2.0" in headers
    assert "License-File: LICENSE" in headers
    assert [line for line in headers if line.startswith("Requires-Dist:")] == [
        "Requires-Dist: benchhand-provider",
        "Requires-Dist: benchhand-sdk",
    ]
    assert "benchhand_kernel-0.0.0.dist-info/licenses/LICENSE" in names
    assert "benchhand_kernel/__init__.py" in names


IN_WHEEL = {
    "manifests/kernel-cadquery.toml": "benchhand_kernel/cadquery/benchhand-provider.toml",
    "manifests/locks/kernel-cadquery.txt": "benchhand_kernel/cadquery/locks/kernel-cadquery.txt",
    "manifests/kernel-build123d.toml": "benchhand_kernel/build123d/benchhand-provider.toml",
    "manifests/locks/kernel-build123d.txt": "benchhand_kernel/build123d/locks/kernel-build123d.txt",
}
"""Where the wheel ships each of ``SHIPPED``: each manifest where its entry point's module folder names it (spec 010's
registered-provider route), with the lock it names beside it (bhn-qhi2r)."""


def test_the_wheel_ships_both_manifests_with_the_lock_each_names_beside_it(tmp_path: Path) -> None:
    wheel = _build("wheel", tmp_path)
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        assert set(IN_WHEEL) == set(SHIPPED)
        assert set(IN_WHEEL.values()) <= names
        for name, shipped_as in IN_WHEEL.items():
            assert archive.read(shipped_as) == (KERNEL_ROOT / name).read_bytes(), name
        for kernel in ("cadquery", "build123d"):
            manifest = tomllib.loads(
                archive.read(f"benchhand_kernel/{kernel}/benchhand-provider.toml").decode()
            )
            lock = manifest["environment"]["lock"]
            shipped = archive.read(f"benchhand_kernel/{kernel}/{lock['path']}")
            assert hashlib.sha256(shipped).hexdigest() == lock["sha256"], kernel
        (entry_points,) = [name for name in names if name.endswith(".dist-info/entry_points.txt")]
        assert archive.read(entry_points).decode().split() == [
            "[benchhand.providers]",
            "kernel-build123d",
            "=",
            "benchhand_kernel.build123d",
            "kernel-cadquery",
            "=",
            "benchhand_kernel.cadquery",
        ]


def test_the_sdist_ships_both_manifests_and_their_locks(tmp_path: Path) -> None:
    sdist = _build("sdist", tmp_path)
    with tarfile.open(sdist) as archive:
        names = set(archive.getnames())
    assert {f"benchhand_kernel-0.0.0/{name}" for name in SHIPPED} <= names


def test_the_lock_check_exits_0_on_the_committed_locks(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["lock", "--check", "--frozen"]) == 0
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    ("requirement", "moved"),
    [("bd_warehouse==0.4.0", "0.3.0"), ("bd_materials==0.2.6", "0.2.5")],
)
def test_the_lock_check_exits_1_after_either_bd_pin_is_edited(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], requirement: str, moved: str
) -> None:
    locked = requirement.replace("_", "-")
    copy = _copy(tmp_path)
    assert cli.main(["lock", "--check", "--frozen", "--root", str(copy)]) == 0
    lock = copy / "manifests" / "locks" / "kernel-build123d.txt"
    text = lock.read_text(encoding="utf-8")
    assert f"{locked} \\\n" in text
    name = locked.partition("==")[0]
    lock.write_text(text.replace(f"{locked} \\\n", f"{name}=={moved} \\\n"), encoding="utf-8")

    assert cli.main(["lock", "--check", "--frozen", "--root", str(copy)]) == 1
    assert capsys.readouterr().err.splitlines() == [
        "kernel-lock: kernel-build123d.txt isn't the export of its uv.lock",
        "kernel-lock: kernel-build123d.toml: its lock sha256 isn't the sha256 of kernel-build123d.txt",
        f"kernel-lock: kernel-build123d.toml: kernel-build123d.txt doesn't pin {requirement}",
    ]


def test_the_build123d_lock_pins_bd_warehouse_and_bd_materials_with_wheel_hashes() -> None:
    resolved = {
        dist.name: dist
        for dist in parse_resolved_set(
            (LOCKS / "kernel-build123d.txt").read_text(encoding="utf-8"),
            default_index="https://pypi.org/simple",
        )
    }
    assert (resolved["bd-warehouse"].version, resolved["bd-materials"].version) == ("0.4.0", "0.2.6")
    for name in ("bd-warehouse", "bd-materials"):
        assert len(resolved[name].sha256) == 2, name
    manifest = tomllib.loads((MANIFESTS / "kernel-build123d.toml").read_text(encoding="utf-8"))
    dependencies = manifest["environment"]["dependencies"]
    assert {"bd_warehouse==0.4.0", "bd_materials==0.2.6"} <= set(dependencies)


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


@pytest.mark.parametrize("provider", ["kernel-cadquery", "kernel-build123d"])
def test_the_lock_check_exits_1_when_a_manifest_requires_another_python(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], provider: str
) -> None:
    copy = _copy(tmp_path)
    manifest = copy / "manifests" / f"{provider}.toml"
    text = manifest.read_text(encoding="utf-8")
    assert 'requires-python = "==3.12.*"\n' in text
    manifest.write_text(
        text.replace('requires-python = "==3.12.*"', 'requires-python = ">=3.12"'), encoding="utf-8"
    )

    assert cli.main(["lock", "--check", "--frozen", "--root", str(copy)]) == 1
    suite = provider.removeprefix("kernel-")
    assert capsys.readouterr().err.splitlines() == [
        f"kernel-lock: {provider}.toml: its requires-python isn't its lock project's",
        f"kernel-lock: {provider}.toml: its requires-python isn't the one locks/{suite}/uv.lock has",
    ]


def test_the_lock_check_exits_1_when_a_manifest_pin_is_not_the_version_its_lock_pins(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    copy = _copy(tmp_path)
    for path in (copy / "manifests" / "kernel-cadquery.toml", copy / "locks" / "cadquery" / "pyproject.toml"):
        path.write_text(
            path.read_text(encoding="utf-8").replace('"vtk==9.6.2"', '"vtk==9.6.3"'), encoding="utf-8"
        )

    assert cli.main(["lock", "--check", "--frozen", "--root", str(copy)]) == 1
    assert capsys.readouterr().err.splitlines() == [
        "kernel-lock: kernel-cadquery.toml: kernel-cadquery.txt doesn't pin vtk==9.6.3"
    ]


def test_kernel_env_refuses_a_manifest_whose_python_is_not_its_lock_projects(tmp_path: Path) -> None:
    copy = _copy(tmp_path)
    assert suite_requires_python(SUITES["build123d"], copy) == "==3.12.*"
    manifest = copy / "manifests" / "kernel-build123d.toml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(
            'requires-python = "==3.12.*"', 'requires-python = ">=3.12"'
        ),
        encoding="utf-8",
    )

    with pytest.raises(
        LockError,
        match=r"^kernel-build123d.toml requires Python >=3.12, but locks/build123d is locked for ==3.12",
    ):
        suite_requires_python(SUITES["build123d"], copy)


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
        == (copy / "manifests" / "locks" / "kernel-cadquery.txt").read_bytes()
    )
    lock = copy / "manifests" / "locks" / "kernel-cadquery.txt"
    lock.write_bytes(lock.read_bytes().replace(b"cadquery==2.8.0", b"cadquery==2.7.0", 1))

    with pytest.raises(
        LockError, match=r"^kernel-cadquery.txt doesn't hash to the sha256 of kernel-cadquery.toml"
    ):
        lock_bytes(SUITES["cadquery"], copy, test=False)


@pytest.mark.parametrize("lock", ["kernel-cadquery.txt", "kernel-build123d.txt"])
def test_each_manifest_lock_pins_benchhands_own_distributions_at_the_unpublished_placeholder(
    lock: str,
) -> None:
    """The lock ships inside the benchhand-kernel wheel, so it can't pin that wheel's sha256 (lead ruling of
    2026-12-23, bhn-qhi2r): it pins the four at the package's version and the empty file's sha256."""
    text = (LOCKS / lock).read_text(encoding="utf-8")
    resolved = {dist.name: dist for dist in parse_resolved_set(text, default_index="https://pypi.org/simple")}
    empty = hashlib.sha256(b"").hexdigest()
    assert {
        name: (resolved[name].version, resolved[name].sha256)
        for name in resolved
        if name.startswith("benchhand")
    } == {
        "benchhand-contracts": ("0.0.0", (empty,)),
        "benchhand-kernel": ("0.0.0", (empty,)),
        "benchhand-provider": ("0.0.0", (empty,)),
        "benchhand-sdk": ("0.0.0", (empty,)),
    }
    assert not any(
        name.startswith("benchhand")
        for name in {
            dist.name
            for dist in parse_resolved_set(
                without_placeholders(text), default_index="https://pypi.org/simple"
            )
        }
    )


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
    text = wheel.pin() + without_placeholders((LOCKS / "kernel-build123d.txt").read_text(encoding="utf-8"))
    resolved = {dist.name: dist for dist in parse_resolved_set(text, default_index="https://pypi.org/simple")}
    assert resolved["benchhand-kernel"].sha256 == (digest,)
    assert resolved["benchhand-kernel"].source == DirectSource(wheel.path.as_uri())
    assert resolved["build123d"].version == "0.14.0"
    assert resolved["cadquery-ocp-novtk"].version == "8.0.1.1.0"


def test_kernel_conformance_runs_the_kits_typed_cases_from_the_manifest_and_the_kernels_inputs_in_its_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real run builds the environment from the lock, so CI's kernel job runs it: `task kernel-conformance`."""
    built: list[tuple[str, bool]] = []
    ran: list[tuple[list[str], dict[str, str]]] = []

    def build(suite: object, *, test: bool) -> Path:
        built.append((getattr(suite, "name", ""), test))
        return tmp_path / "env"

    def run(command: list[str], **options: object) -> subprocess.CompletedProcess[bytes]:
        environ = options["env"]
        assert isinstance(environ, dict)
        ran.append((command, environ))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(cli, "build_environment", build)
    monkeypatch.setattr(cli.subprocess, "run", run)
    monkeypatch.setenv("VIRTUAL_ENV", "/somewhere/.venv")

    assert cli.main(["conformance", "build123d"]) == 0

    assert built == [("build123d", False)]
    ((command, environ),) = ran
    assert command == [
        str(tmp_path / "env" / "bin" / "python"),
        "-m",
        "provider_conformance",
        "--manifest",
        str(MANIFESTS / "kernel-build123d.toml"),
        "--inputs",
        str(KERNEL_ROOT / "conformance" / "build123d" / "conformance-inputs.json"),
        "--case",
        "initialize",
        "--case",
        "coverage",
        "--case",
        "call",
    ]
    assert environ["PYTHONPATH"] == str(REPO_ROOT / "tools" / "provider_conformance")
    assert "VIRTUAL_ENV" not in environ
    assert (KERNEL_ROOT / "conformance" / "build123d" / "conformance-inputs.json").is_file()
    with pytest.raises(SystemExit):
        cli.main(["conformance", "standalone"])


def test_the_standalone_suites_bare_lock_holds_build123d_and_no_test_tool() -> None:
    """FR-050: the environment SC-009 runs in has no pytest, so it is the export without the test group."""
    bare = lock_bytes(SUITES["standalone"], KERNEL_ROOT, test=False).decode("utf-8")
    tested = lock_bytes(SUITES["standalone"], KERNEL_ROOT, test=True).decode("utf-8")
    pinned = parse_resolved_set(bare, default_index="https://pypi.org/simple")
    names = {dist.name for dist in pinned}
    assert "build123d" in names
    assert not names & {"pytest", "pluggy", "iniconfig", "benchhand-sdk", "benchhand-kernel"}
    assert "pytest==9.2.0" in tested
    assert "pytest==" not in bare


def test_kernel_test_standalone_builds_the_bare_environment_beside_the_test_one_and_names_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    built: list[tuple[str, bool]] = []
    ran: list[dict[str, str]] = []

    def build(suite: object, *, test: bool) -> Path:
        built.append((getattr(suite, "name", ""), test))
        return tmp_path / ("test-env" if test else "bare-env")

    def run(command: list[str], **options: object) -> subprocess.CompletedProcess[bytes]:
        environ = options["env"]
        assert isinstance(environ, dict)
        ran.append(environ)
        assert command[0] == str(tmp_path / "test-env" / "bin" / "python")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(cli, "build_environment", build)
    monkeypatch.setattr(cli.subprocess, "run", run)

    assert cli.main(["test", "standalone"]) == 0
    assert cli.main(["test", "cadquery"]) == 0

    assert built == [("standalone", True), ("standalone", False), ("cadquery", True)]
    assert ran[0]["BENCHHAND_STANDALONE_ENV"] == str(tmp_path / "bare-env")
    assert ran[0]["BENCHHAND_KERNEL_SUITE"] == "standalone"
    assert "BENCHHAND_STANDALONE_ENV" not in ran[1]


def _pytest_runs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *arguments: str) -> list[str]:
    """The pytest command ``kernel_env test`` starts for ``arguments``, with the environment build and the run faked."""
    ran: list[list[str]] = []

    def run(command: list[str], **options: object) -> subprocess.CompletedProcess[bytes]:
        ran.append(command)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(cli, "build_environment", lambda suite, *, test: tmp_path / "env")
    monkeypatch.setattr(cli.subprocess, "run", run)
    assert cli.main(["test", *arguments]) == 0
    return ran[0]


def test_kernel_test_runs_four_xdist_workers_a_module_to_a_worker_and_lists_the_thirty_slowest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-d02sq: CI's runners have four vCPUs. A module's fixtures compose sheets for minutes, so a module
    stays on one worker, and a stall names its test in the 30 slowest."""
    command = _pytest_runs(monkeypatch, tmp_path, "build123d")

    assert command[:3] == [str(tmp_path / "env" / "bin" / "python"), "-m", "pytest"]
    assert command[command.index("-n") + 1] == "4"
    assert command[command.index("--dist") + 1] == "loadscope"
    assert "--durations=30" in command
    assert command[-1] == "providers/kernel/tests/kernel"


def test_kernel_test_with_one_worker_turns_xdist_off_and_keeps_the_named_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    command = _pytest_runs(
        monkeypatch, tmp_path, "cadquery", "--workers", "1", "providers/kernel/tests/kernel/a.py"
    )

    assert command[command.index("-n") + 1] == "0"
    assert "--dist" not in command
    assert command[-1] == "providers/kernel/tests/kernel/a.py"


def test_kernel_test_refuses_no_workers(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as refused:
        cli.main(["test", "build123d", "--workers", "0"])

    assert refused.value.code == 2
    assert "needs at least one worker" in capsys.readouterr().err
