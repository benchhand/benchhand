# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FreeCAD provider's package, manifest, lock and entry point (spec 015, FR-026, FR-032, FR-043, FR-046, FR-056,
FR-060; task T012).

These run in the workspace environment, which has no FreeCAD. The tests marked ``wheel`` build wheels and install them
in a fresh environment, as `task test-wheel` does. The probe's body is a later task (T018); the document hook's tests are in
providers/freecad/tests.
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
import shutil
import subprocess
import sys
import threading
import tomllib
import zipfile
from pathlib import Path

import benchhand_core.providers.builtin as builtin_package
import pytest
from benchhand_contracts.models.provider.protocol_schema import CliRunParams, Status
from benchhand_core.config import ConfigPaths, load_config
from benchhand_core.freecad.environment import (
    FreecadEnvironment,
    FreecadSteps,
    build_freecad_environment,
    resolve_freecad_environment,
)
from benchhand_core.freecad.lock import WorkspaceWheel, read_lock
from benchhand_core.providers.discovery import discover
from benchhand_core.providers.environments.builder import EnvironmentBuilder, EnvironmentBuildFailure
from benchhand_core.providers.environments.key import DirectSource
from benchhand_core.providers.manifests import load_manifest

REPO = Path(__file__).resolve().parents[1]
PACKAGE = REPO / "providers" / "freecad"
BUILTIN = Path(builtin_package.__file__).resolve().parent
MANIFEST = BUILTIN / "freecad" / "benchhand-provider.toml"
LOCK = BUILTIN / "freecad" / "requirements.lock"
LOCK_PROJECT = PACKAGE / "lock"
UV = shutil.which("uv")
CONTRACTS = "https://benchhand.dev/contracts"
WORKSPACE = {
    "benchhand-contracts": REPO / "packages" / "benchhand-contracts",
    "benchhand-freecad": PACKAGE,
    "benchhand-provider": REPO / "packages" / "benchhand-provider",
}
"""The workspace packages that run under FreeCAD, which the lock pins at benchhand's version (FR-060)."""
UNPUBLISHED = hashlib.sha256(b"").hexdigest()
STAND_IN = """\
#!{python}
import json, re, sys
source = open(sys.argv[1], encoding="utf-8").read()
exec(compile(source, sys.argv[1], "exec"), {{"__name__": "__main__"}})
out = re.search(r"with open\\((.+?), \\"w\\"", source).group(1).strip("'")
tags = json.load(open(out, encoding="utf-8"))
tags.update(implementation="cpython", version=[3, 11], abiflags="")
json.dump(tags, open(out, "w", encoding="utf-8"))
"""
"""A stand-in for ``freecadcmd``: it runs the tag script and reports CPython 3.11 on this host's platform."""


def _toml(path: Path) -> dict[str, object]:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def _version_mismatch(manifest: Path, workspace_member: Path) -> str | None:
    """Why the manifest's version isn't the workspace member's, or None when it is (FR-060)."""
    pinned = _toml(manifest)["version"]
    member = _toml(workspace_member)["project"]["version"]  # type: ignore[index]
    return (
        None
        if pinned == member
        else f"the manifest pins benchhand-freecad {pinned}, the workspace has {member}"
    )


# The workspace ---------------------------------------------------------------------------------------------------


def test_the_root_workspace_lists_providers_freecad_and_leaves_the_own_project_providers_out() -> None:
    root = _toml(REPO / "pyproject.toml")
    members = root["tool"]["uv"]["workspace"]["members"]  # type: ignore[index]
    assert members == ["packages/*", "providers/kernel", "providers/freecad"]
    locked = _toml(REPO / "uv.lock")
    assert locked["manifest"]["members"] == [  # type: ignore[index]
        "benchhand",
        "benchhand-contracts",
        "benchhand-core",
        "benchhand-freecad",
        "benchhand-kernel",
        "benchhand-provider",
        "benchhand-sdk",
        "benchhand-workspace",
    ]
    package = next(entry for entry in locked["package"] if entry["name"] == "benchhand-freecad")  # type: ignore[union-attr]
    assert package["source"] == {"editable": "providers/freecad"}
    assert package["dependencies"] == [{"name": "benchhand-provider"}]
    assert (REPO / "providers" / "flatmat" / "pyproject.toml").is_file()
    assert all(entry["name"] != "benchhand-flatmat" for entry in locked["package"])  # type: ignore[union-attr]
    assert (REPO / "providers" / "topopt-scikit" / "pyproject.toml").is_file()
    assert all(entry["name"] != "benchhand-topopt-scikit" for entry in locked["package"])  # type: ignore[union-attr]


def test_the_workspace_environment_has_benchhand_freecad_and_importing_it_loads_no_freecad_or_runtime() -> (
    None
):
    from importlib.metadata import version

    assert version("benchhand-freecad") == "0.0.0"
    code = (
        "import sys, benchhand_cad_app_freecad as p; "
        "loaded = [m for m in ('FreeCAD', 'benchhand_provider', 'benchhand_cad_app_freecad.provider') if m in sys.modules]; "
        "print(p.__file__, loaded)"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False, cwd="/")
    assert done.returncode == 0, done.stderr
    assert done.stdout.split(" ", 1)[1].strip() == "[]"
    assert Path(done.stdout.split(" ", 1)[0]).is_relative_to(PACKAGE)


def test_the_package_is_mpl_2_0_with_pypi_metadata_python_3_11_and_the_document_export_hook() -> None:
    project = _toml(PACKAGE / "pyproject.toml")["project"]
    assert project["name"] == "benchhand-freecad"  # type: ignore[index]
    assert project["license"] == "MPL-2.0"  # type: ignore[index]
    assert project["license-files"] == ["LICENSE"]  # type: ignore[index]
    assert project["requires-python"] == ">=3.11"  # type: ignore[index]
    assert project["dependencies"] == ["benchhand-provider"]  # type: ignore[index]
    assert project["readme"] == "README.md"  # type: ignore[index]
    assert {"description", "authors", "keywords", "classifiers", "urls"} <= set(project)  # type: ignore[arg-type]
    hooks = PACKAGE / "src" / "benchhand_cad_app_freecad" / "hooks"
    assert sorted(path.name for path in hooks.iterdir() if path.name != "__pycache__") == [
        "__init__.py",
        "document.py",
        "document_export.py",
        "document_export_job.py",
        "document_joints.py",
        "document_readback_job.py",
        "document_scene.py",
        "probe_job.py",
    ]
    assert (PACKAGE / "LICENSE").read_bytes() == (REPO / "LICENSE").read_bytes()


# The manifest ----------------------------------------------------------------------------------------------------


def test_the_one_manifest_is_built_in_package_data_with_the_probe_entry_the_document_hook_and_needs_freecad() -> (
    None
):
    assert sorted(REPO.glob("providers/**/benchhand-provider.toml")) == []
    assert MANIFEST.relative_to(REPO).as_posix() == (
        "packages/benchhand-core/src/benchhand_core/providers/builtin/freecad/benchhand-provider.toml"
    )
    manifest = load_manifest(MANIFEST)
    assert manifest.name == "freecad"
    assert [kind.value for kind in manifest.kinds] == ["cli", "cad-app"]
    assert [(hook.kind.value, hook.id) for hook in manifest.hooks] == [
        ("cli", "run"),
        ("cad-app", "document-export"),
    ]
    assert manifest.environment.kind == "freecad"
    assert [(entry.name, entry.access.value) for entry in manifest.cli or []] == [("probe", "read")]
    assert manifest.needs.freecad is True
    assert (manifest.needs.chromium, manifest.needs.network) == (False, False)
    assert manifest.resident is False
    assert manifest.command == [
        "freecadcmd",
        "-c",
        "import os, sys; e = os.environ.get('BENCHHAND_FREECAD_ENVIRONMENT') or None; "
        "e and sys.path.insert(0, os.path.join(e, 'site')); "
        "import benchhand_cad_app_freecad; benchhand_cad_app_freecad.main(e)",
    ]


def test_manifest_pins_the_workspace_version() -> None:
    assert _version_mismatch(MANIFEST, PACKAGE / "pyproject.toml") is None


def test_the_version_check_fails_when_the_manifest_and_the_workspace_member_differ(tmp_path: Path) -> None:
    manifest = tmp_path / "benchhand-provider.toml"
    manifest.write_text(
        MANIFEST.read_text(encoding="utf-8").replace('version = "0.0.0"', 'version = "0.1.0"', 1)
    )
    assert _version_mismatch(manifest, PACKAGE / "pyproject.toml") == (
        "the manifest pins benchhand-freecad 0.1.0, the workspace has 0.0.0"
    )


def test_spec_010s_built_in_discovery_lists_the_manifest_and_imports_nothing_of_the_provider(
    tmp_path: Path,
) -> None:
    code = (
        "import sys, json\n"
        "from pathlib import Path\n"
        "from benchhand_core.config import ConfigPaths, load_config\n"
        "from benchhand_core.providers.discovery import discover\n"
        "tmp = Path(sys.argv[1])\n"
        "paths = ConfigPaths(user_file=tmp / 'u.toml', project_file=tmp / 'p.toml', home=tmp / 'home')\n"
        "found = discover(load_config(paths))\n"
        "print(json.dumps({'providers': [p.name for p in found.providers], 'findings': [f.code for f in found.findings],\n"
        "  'kinds': [k.value for p in found.providers for k in p.manifest.kinds],\n"
        "  'imported': [m for m in ('benchhand_cad_app_freecad', 'benchhand_flatmat', 'flatmat', 'FreeCAD', "
        "'benchhand_kernel') if m in sys.modules]}))\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path)], capture_output=True, text=True, check=False, cwd=tmp_path
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == (
        '{"providers": ["dynamics-mujoco", "freecad", "sheet-flatmat", "solver-calculix", "topopt-scikit", '
        '"kernel-build123d", "kernel-cadquery"], "findings": [], '
        '"kinds": ["dynamics", "cli", "cli", "cad-app", "cad-app", "cli", "solver", "cli", "solver", "cli", '
        '"kernel", "cli", "kernel", "cli"], '
        '"imported": []}'
    )


def test_discovery_lists_the_shipped_manifest_as_a_built_in_with_its_probe_entry(tmp_path: Path) -> None:
    paths = ConfigPaths(
        user_file=tmp_path / "u.toml", project_file=tmp_path / "p.toml", home=tmp_path / "home"
    )
    found = discover(load_config(paths))
    (provider,) = (each for each in found.providers if each.name == "freecad")
    assert provider.source.value == "builtin"
    assert provider.path == MANIFEST
    assert [item.name for item in provider.cli] == ["probe"]
    assert found.findings == ()


# The lock --------------------------------------------------------------------------------------------------------


def test_the_lock_matches_the_manifests_sha256_and_pins_every_package_by_hash() -> None:
    manifest = _toml(MANIFEST)
    data = LOCK.read_bytes()
    assert manifest["environment"]["lock"] == {  # type: ignore[index]
        "path": "requirements.lock",
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    lock = read_lock(data, expected_sha256=hashlib.sha256(data).hexdigest())
    pinned = {package.name: package.version for package in lock.packages}
    assert pinned["pydantic-core"] == "2.50.5"
    assert pinned["jsonschema-rs"] == "0.66.1"
    assert pinned["msgspec"] == "0.23.0"
    assert len(pinned) == 16
    assert all(package.sha256 for package in lock.packages)
    assert lock.addons == ()


def test_the_lock_pins_each_workspace_package_at_the_workspace_version_with_no_wheels_hash() -> None:
    """FR-060: the lock pins benchhand's own distributions at its exact version. Until a release stamps their wheels'
    sha256, the hash is the empty file's, so the lock as committed installs none of them by mistake."""
    data = LOCK.read_bytes()
    lock = read_lock(data, expected_sha256=hashlib.sha256(data).hexdigest())
    workspace = [package for package in lock.packages if package.name in WORKSPACE]
    versions = {_toml(folder / "pyproject.toml")["project"]["version"] for folder in WORKSPACE.values()}  # type: ignore[index]
    assert versions == {"0.0.0"}
    assert [(package.name, package.version, package.sha256) for package in workspace] == [
        (name, "0.0.0", (UNPUBLISHED,)) for name in sorted(WORKSPACE)
    ]


def _stand_in(tmp_path: Path) -> Path:
    path = tmp_path / "freecadcmd"
    path.write_text(STAND_IN.format(python=sys.executable), encoding="utf-8")
    path.chmod(0o755)
    return path


def _fake_wheels(folder: Path, version: str = "0.0.0") -> tuple[WorkspaceWheel, ...]:
    folder.mkdir()
    paths = []
    for name in sorted(WORKSPACE):
        path = folder / f"{name.replace('-', '_')}-{version}-py3-none-any.whl"
        path.write_bytes(f"a wheel of {name}".encode())
        paths.append(path)
    return tuple(WorkspaceWheel.read(path) for path in paths)


def _shipped(
    tmp_path: Path, wheels: tuple[WorkspaceWheel, ...], lock: bytes | None = None
) -> FreecadEnvironment:
    data = LOCK.read_bytes() if lock is None else lock
    sha256 = hashlib.sha256(data).hexdigest()
    assert lock is not None or sha256 == _toml(MANIFEST)["environment"]["lock"]["sha256"]  # type: ignore[index]
    return FreecadEnvironment("freecad", _stand_in(tmp_path), "1.1.4", data, sha256, workspace_wheels=wheels)


@pytest.mark.skipif(UV is None, reason="needs uv")
def test_the_builders_install_plan_for_the_shipped_lock_installs_each_workspace_wheel(tmp_path: Path) -> None:
    """FR-060: the real FreeCAD builder, given the lock the exporter ships and the workspace wheels, installs
    benchhand-contracts, benchhand-provider and benchhand-freecad from those wheels, by their sha256."""
    assert UV is not None
    wheels = _fake_wheels(tmp_path / "wheels")
    builder = EnvironmentBuilder(UV, tmp_path / "cache")
    resolved = resolve_freecad_environment(builder, _shipped(tmp_path, wheels))
    assert isinstance(resolved.steps, FreecadSteps)
    requirements = resolved.steps.lock.installer_requirements().splitlines()
    for wheel in wheels:
        assert f"{wheel.name} @ {wheel.path.as_uri()} --hash=sha256:{wheel.sha256}" in requirements
    contracts = next(d for d in resolved.distributions if d.name == "benchhand-contracts")
    assert (contracts.version, contracts.sha256) == ("0.0.0", (wheels[0].sha256,))
    assert contracts.source == DirectSource(wheels[0].path.as_uri())
    assert not [line for line in requirements if UNPUBLISHED in line]
    assert len([line for line in requirements if "--hash=" in line]) == 16


@pytest.mark.skipif(UV is None, reason="needs uv")
def test_a_workspace_wheel_of_another_version_than_the_lock_pins_is_refused(tmp_path: Path) -> None:
    assert UV is not None
    wheels = _fake_wheels(tmp_path / "wheels", "0.1.0")
    builder = EnvironmentBuilder(UV, tmp_path / "cache")
    with pytest.raises(
        EnvironmentBuildFailure, match="pins benchhand-contracts 0.0.0, but the workspace wheel"
    ):
        resolve_freecad_environment(builder, _shipped(tmp_path, wheels))


@pytest.mark.skipif(UV is None, reason="needs uv")
def test_a_wheel_of_a_third_party_package_the_lock_pins_is_refused(tmp_path: Path) -> None:
    """FR-060: only benchhand's three distributions are replaced. A local attrs wheel at the version the lock pins
    would otherwise take the place of the shipped attrs pin and its hashes."""
    assert UV is not None
    attrs = tmp_path / "attrs-26.1.0-py3-none-any.whl"
    attrs.write_bytes(b"not the attrs the lock pins")
    wheels = (*_fake_wheels(tmp_path / "wheels"), WorkspaceWheel.read(attrs))
    builder = EnvironmentBuilder(UV, tmp_path / "cache")
    with pytest.raises(EnvironmentBuildFailure, match="wheels of attrs aren't of a workspace distribution"):
        resolve_freecad_environment(builder, _shipped(tmp_path, wheels))


@pytest.mark.skipif(UV is None, reason="needs uv")
def test_a_workspace_wheel_of_other_bytes_than_a_released_pin_is_refused(tmp_path: Path) -> None:
    """FR-060: a lock a release stamped pins each wheel's sha256. A rebuild at that version with other bytes
    doesn't replace the pin; only the unpublished placeholder is replaced."""
    assert UV is not None
    wheels = _fake_wheels(tmp_path / "wheels", "0.3.0")
    released = hashlib.sha256(b"the released wheel").hexdigest()
    stamped = LOCK.read_bytes().replace(
        b"==0.0.0 --hash=sha256:" + UNPUBLISHED.encode(), f"==0.3.0 --hash=sha256:{released}".encode()
    )
    assert stamped.count(released.encode()) == 3
    builder = EnvironmentBuilder(UV, tmp_path / "cache")
    with pytest.raises(
        EnvironmentBuildFailure, match="pins benchhand-contracts 0.3.0 at a released wheel's sha256"
    ):
        resolve_freecad_environment(builder, _shipped(tmp_path, wheels, stamped))


def test_the_lock_has_a_cp311_wheel_of_each_compiled_package_for_the_three_platforms() -> None:
    locked = _toml(LOCK_PROJECT / "uv.lock")
    assert locked["requires-python"] == "==3.11.*"
    wheels = {
        entry["name"]: [wheel["url"].rsplit("/", 1)[1] for wheel in entry.get("wheels", [])]
        for entry in locked["package"]  # type: ignore[union-attr]
    }
    for name, stem in (("pydantic-core", "pydantic_core"), ("msgspec", "msgspec"), ("rpds-py", "rpds_py")):
        cp311 = [wheel for wheel in wheels[name] if f"{stem}-" in wheel and "-cp311-cp311-" in wheel]
        assert any("macosx_11_0_arm64" in wheel for wheel in cp311), name
        assert any("x86_64" in wheel and "manylinux" in wheel for wheel in cp311), name
        assert any("aarch64" in wheel and "manylinux" in wheel for wheel in cp311), name
    assert not [wheel for name in wheels for wheel in wheels[name] if "win" in wheel.rsplit("-", 1)[-1]]


@pytest.mark.skipif(UV is None, reason="needs uv")
def test_the_lock_is_the_export_of_its_uv_lock_and_the_manifest_names_its_sha256() -> None:
    done = subprocess.run(
        [sys.executable, str(LOCK_PROJECT / "freecad_lock.py"), "--check"],
        capture_output=True,
        text=True,
        check=False,
        cwd=REPO,
    )
    assert (done.returncode, done.stdout.strip()) == (0, "the FreeCAD lock is current"), done.stderr


# The entry point -------------------------------------------------------------------------------------------------


def _provider_module():  # noqa: ANN202 - the module under test
    return importlib.import_module("benchhand_cad_app_freecad.provider")


def test_the_provider_registers_the_document_hook_and_the_probe_entry_and_declares_freecad_as_a_need() -> (
    None
):
    provider = _provider_module().make_provider()
    assert provider.name == "freecad"
    assert provider.version == "0.0.0"
    assert list(provider._hooks) == ["cad-app/document-export", "cli/run"]  # noqa: SLF001 - the registration is under test
    assert provider.options.needs.freecad is True
    assert provider.options.max_in_flight == 1


def _cli_run(command: str, tmp_path: Path) -> object:
    """Dispatch ``cli/run`` with ``command`` through the provider's registered hook, as the runtime does."""
    from benchhand_provider.context import Context, Request

    _, run = _provider_module().make_provider()._hooks["cli/run"]  # noqa: SLF001 - the registration is under test
    params = CliRunParams.model_validate(
        {"projectRoot": str(tmp_path), "outDir": str(tmp_path), "input": {"command": command, "args": []}}
    )
    context = Context(Request(2, tmp_path, frozenset(), threading.Event()), lambda method, params: None)
    return run(params, context)


def test_the_manifests_probe_entry_dispatches_to_the_probe_which_passes_nothing_it_was_not_handed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-3ed7c: the entry is a probe, not the stub that answered ``isn't built yet`` whatever FreeCAD was there.
    The host hands it the FreeCAD it selected; called with none, it answers ``unknown`` and names what is missing,
    never a pass, and it runs no FreeCAD job."""
    for name in ("FREECADCMD", "BENCHHAND_FREECAD_PLACE", "BENCHHAND_FREECAD_STATUS"):
        monkeypatch.delenv(name, raising=False)
    (entry,) = load_manifest(MANIFEST).cli or []
    result = _cli_run(entry.name, tmp_path)
    assert result.coverage.status == Status.unknown  # type: ignore[attr-defined]
    assert "didn't hand over the FreeCAD it selected" in result.coverage.reason  # type: ignore[attr-defined]
    assert "isn't built yet" not in result.coverage.reason  # type: ignore[attr-defined]
    assert (result.artifacts, result.output) == ([], None)  # type: ignore[attr-defined]
    from benchhand_provider.errors import ProtocolError

    with pytest.raises(ProtocolError, match=f"no cli command {entry.name}x"):
        _cli_run(f"{entry.name}x", tmp_path)


def test_the_entry_point_is_main_in_the_package_and_dunder_main_calls_it() -> None:
    import benchhand_cad_app_freecad

    assert callable(benchhand_cad_app_freecad.main)
    source = (PACKAGE / "src" / "benchhand_cad_app_freecad" / "__main__.py").read_text(encoding="utf-8")
    assert "from benchhand_cad_app_freecad import main\n\nmain()" in source


# Wheels (task test-wheel) ---------------------------------------------------------------------------------------


def _run(*command: str | Path, cwd: Path, env: dict[str, str] | None = None) -> str:
    done = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, check=False)
    assert done.returncode == 0, f"{command}:\n{done.stdout}{done.stderr}"
    return done.stdout


def _clean_env() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if key not in ("PYTHONPATH", "VIRTUAL_ENV")}


@pytest.mark.wheel
@pytest.mark.skipif(UV is None, reason="needs uv")
def test_uv_build_of_benchhand_freecad_gives_a_wheel_with_license_mpl_2_0(tmp_path: Path) -> None:
    assert UV is not None
    _run(UV, "build", "--wheel", "--quiet", "--out-dir", tmp_path, PACKAGE, cwd=tmp_path, env=_clean_env())
    (wheel,) = tmp_path.glob("*.whl")
    assert wheel.name == "benchhand_freecad-0.0.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        metadata = archive.read("benchhand_freecad-0.0.0.dist-info/METADATA").decode()
    assert "License-Expression: MPL-2.0" in metadata.splitlines()
    assert "Requires-Python: >=3.11" in metadata.splitlines()
    assert "Requires-Dist: benchhand-provider" in metadata.splitlines()
    assert "benchhand_freecad-0.0.0.dist-info/licenses/LICENSE" in names
    assert {
        "benchhand_cad_app_freecad/__init__.py",
        "benchhand_cad_app_freecad/__main__.py",
        "benchhand_cad_app_freecad/provider.py",
        "benchhand_cad_app_freecad/hooks/__init__.py",
    } <= names
    assert not [name for name in names if name.endswith((".toml", ".lock")) and "dist-info" not in name]


@pytest.mark.wheel
@pytest.mark.skipif(UV is None, reason="needs uv")
def test_locked_contracts_wheel_imports_under_freecad_python(tmp_path: Path) -> None:
    """The real FreeCAD environment build installs the lock the exporter ships into ``site/``, with the workspace's
    benchhand-contracts, benchhand-provider and benchhand-freecad as wheels built from the checkout in place of their
    pinned entries (FR-060). CPython 3.11 then imports the ``provider/freecad-job`` bindings (``bhn-vmsq``) and the
    provider, from ``site/``."""
    assert UV is not None
    env = _clean_env()
    dist = tmp_path / "dist"
    for folder in WORKSPACE.values():
        _run(UV, "build", "--wheel", "--quiet", "--out-dir", dist, folder, cwd=tmp_path, env=env)
    wheels = tuple(WorkspaceWheel.read(path) for path in sorted(dist.glob("*.whl")))
    assert [wheel.name for wheel in wheels] == sorted(WORKSPACE)
    _run(
        UV, "python", "install", "3.11", cwd=tmp_path, env=env
    )  # its own interpreter, whatever ran before it
    python = Path(_run(UV, "python", "find", "3.11", cwd=tmp_path, env=env).strip())
    sha256 = _toml(MANIFEST)["environment"]["lock"]["sha256"]  # type: ignore[index]
    environment = FreecadEnvironment(
        "freecad", python, "1.1.4", LOCK.read_bytes(), sha256, workspace_wheels=wheels
    )
    built = build_freecad_environment(EnvironmentBuilder(UV, tmp_path / "cache"), environment)
    site = built.path / "site"
    script = (
        "import json, sys\n"
        "from importlib.resources import files\n"
        "assert sys.version_info[:2] == (3, 11), sys.version\n"
        "import benchhand_contracts\n"
        "assert benchhand_contracts.__file__.startswith(sys.argv[1]), benchhand_contracts.__file__\n"
        "from benchhand_contracts import validate\n"
        "from benchhand_contracts.models.provider.freecad_job_schema import FreecadJob, JobResult\n"
        "cases = json.loads((files('benchhand_contracts') / 'examples' / 'provider' / 'freecad-job.examples.json').read_text())\n"
        "example = cases['cases'][0]['valid'][0]\n"
        f"validate('{CONTRACTS}/provider/freecad-job.schema.json', example)\n"
        "result = FreecadJob.model_validate(example).root\n"
        "assert isinstance(result, JobResult), result\n"
        "import benchhand_cad_app_freecad.provider as freecad\n"
        "assert freecad.__file__.startswith(sys.argv[1]), freecad.__file__\n"
        "print(result.status.value, freecad.make_provider().version)\n"
    )
    out = _run(python, "-c", script, site, cwd=tmp_path, env={**env, "PYTHONPATH": str(site)})
    assert out.strip() == "failed 0.0.0"


@pytest.mark.wheel
@pytest.mark.skipif(UV is None, reason="needs uv")
def test_discovery_from_installed_wheels_lists_the_manifest_without_importing_the_provider(
    tmp_path: Path,
) -> None:
    assert UV is not None
    env = _clean_env()
    dist, venv = tmp_path / "dist", tmp_path / "venv"
    for name in ("benchhand-contracts", "benchhand-provider", "benchhand-sdk", "benchhand-core"):
        _run(
            UV,
            "build",
            "--wheel",
            "--quiet",
            "--out-dir",
            dist,
            REPO / "packages" / name,
            cwd=tmp_path,
            env=env,
        )
    _run(UV, "venv", "--quiet", "--python", sys.executable, venv, cwd=tmp_path, env=env)
    python = venv / "bin" / "python"
    _run(UV, "pip", "install", "--quiet", "--python", python, *dist.glob("*.whl"), cwd=tmp_path, env=env)
    script = (
        "import json, sys\n"
        "from pathlib import Path\n"
        "import benchhand_core\n"
        "from benchhand_core.config import ConfigPaths, load_config\n"
        "from benchhand_core.providers.discovery import discover\n"
        "assert not benchhand_core.__file__.startswith(sys.argv[1]), benchhand_core.__file__\n"
        "assert sys.modules.get('benchhand_cad_app_freecad') is None\n"
        "tmp = Path(sys.argv[2])\n"
        "paths = ConfigPaths(user_file=tmp / 'u.toml', project_file=tmp / 'p.toml', home=tmp / 'home')\n"
        "found = discover(load_config(paths))\n"
        "(provider,) = (each for each in found.providers if each.name == 'freecad')\n"
        "print(json.dumps([[each.name for each in found.providers], provider.source.value,\n"
        "  [k.value for k in provider.manifest.kinds],\n"
        "  provider.manifest.environment.kind, provider.manifest.needs.freecad, provider.manifest.resident,\n"
        "  [c.name for c in provider.cli], [f.code for f in found.findings],\n"
        "  sorted(m for m in ('benchhand_cad_app_freecad', 'benchhand_flatmat', 'flatmat', 'FreeCAD')\n"
        "  if m in sys.modules)]))\n"
    )
    out = _run(python, "-c", script, REPO, tmp_path, cwd=tmp_path, env=env)
    assert (
        out.strip()
        == '[["dynamics-mujoco", "freecad", "sheet-flatmat", "solver-calculix", "topopt-scikit"], "builtin", '
        '["cli", "cad-app"], '
        '"freecad", true, false, ["probe"], [], []]'
    )
