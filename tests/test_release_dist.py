# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Release tags, version stamping and the dist check (tools/release/release_gate/tags.py and dist.py)."""

from __future__ import annotations

import hashlib
import io
import shutil
import subprocess
import tarfile
import tomllib
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest
import release_gate.dist as release_gate_dist
from benchhand_core.freecad.lock import WORKSPACE_DISTRIBUTIONS
from benchhand_core.freecad.workspace import INSTALLED_PROVIDERS, uv_lock_with_release_wheels
from benchhand_core.providers.environments.builder import EnvironmentBuilder, EnvironmentBuildFailure
from contracts_gen.breaking import last_release_tag
from release_gate.cli import main as release_gate
from release_gate.dist import (
    BUILTIN_PACKAGE,
    CORE_SOURCE,
    FLATMAT,
    FREECAD_BUILTIN,
    FREECAD_PINS,
    KERNEL_MANIFESTS,
    KERNEL_PROVIDERS,
    OWN_PROVIDERS,
    OwnProvider,
    check_dist,
    check_freecad_dist,
    check_kernel_dist,
    check_own_dist,
    kernel_member,
    set_lock_sha256,
    stamp,
    stamp_kernel,
    stamp_text,
    workspace_packages,
)
from release_gate.tags import RC, STABLE, parse_tag

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = {"benchhand", "benchhand-core"}


# --- tags ---


@pytest.mark.parametrize(
    ("name", "kind", "version", "prerelease"),
    [
        ("rc/v0.3.0-rc.1", RC, "0.3.0rc1", True),
        ("rc/v1.20.3-rc.10", RC, "1.20.3rc10", True),
        ("v0.3.0", STABLE, "0.3.0", False),
    ],
)
def test_a_tag_gives_its_python_version(name: str, kind: str, version: str, prerelease: bool) -> None:
    tag = parse_tag(name)
    assert (tag.kind, tag.python_version, tag.prerelease) == (kind, version, prerelease)


@pytest.mark.parametrize(
    "name",
    [
        "rc/v0.3.0-rc.0",
        "rc/v0.3.0-rc.01",
        "rc/v0.03.0-rc.1",
        "v0.3",
        "v0.3.0-rc.1",
        "refs/tags/v0.3.0",
        "0.3.0",
        "",
    ],
)
def test_anything_else_is_not_a_release_tag(name: str) -> None:
    with pytest.raises(ValueError, match="neither"):
        parse_tag(name)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def test_a_candidate_tag_never_becomes_the_breaking_change_baseline(tmp_path: Path) -> None:
    # contracts_gen compares the contracts with the nearest `v*` tag. A candidate tag sits on a newer commit, and the
    # baseline must stay the last stable release.
    _git(tmp_path, "init", "-q")
    for name in ("one", "two"):
        _git(
            tmp_path, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", name
        )
        _git(tmp_path, "tag", "v0.3.0" if name == "one" else "rc/v0.4.0-rc.1")
    assert last_release_tag(tmp_path) == "v0.3.0"


# --- stamping ---


PYPROJECT = """[project]
name = "benchhand"
version = "0.0.0"
dependencies = [
  "benchhand-core",
  "pyyaml>=6.0",
]

[tool.uv.sources]
benchhand-core = { workspace = true }
"""


def test_stamping_sets_the_version_and_pins_each_workspace_dependency() -> None:
    stamped = stamp_text(PYPROJECT, "0.3.0rc1", PACKAGES)
    assert 'version = "0.3.0rc1"' in stamped
    assert '"benchhand-core==0.3.0rc1"' in stamped
    assert '"pyyaml>=6.0"' in stamped
    assert "benchhand-core = { workspace = true }" in stamped


def test_stamping_refuses_a_version_that_is_not_the_placeholder() -> None:
    with pytest.raises(ValueError, match="not '0.0.0'"):
        stamp_text(PYPROJECT.replace("0.0.0", "0.2.0"), "0.3.0rc1", PACKAGES)


def test_the_workspace_stamps_every_package_and_nothing_else(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        (ROOT / "pyproject.toml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    for package in (ROOT / "packages").iterdir():
        if (package / "pyproject.toml").is_file():
            (tmp_path / "packages" / package.name).mkdir(parents=True)
            source = (package / "pyproject.toml").read_text(encoding="utf-8")
            (tmp_path / "packages" / package.name / "pyproject.toml").write_text(source, encoding="utf-8")
    written = stamp(tmp_path, "0.3.0rc1")
    assert {path.parent.name for path in written} == {
        p.name for p in (ROOT / "packages").iterdir() if p.is_dir()
    }
    assert '"benchhand-core==0.3.0rc1"' in (tmp_path / "packages/benchhand/pyproject.toml").read_text(
        encoding="utf-8"
    )
    assert 'version = "0.0.0"' in (tmp_path / "pyproject.toml").read_text(encoding="utf-8")
    assert set(workspace_packages(ROOT)) >= {"benchhand", "benchhand-core", "benchhand-contracts"}


BUILTIN = CORE_SOURCE / FREECAD_BUILTIN
FLATMAT_BUILTIN = FLATMAT.builtin


def _own_version(provider: OwnProvider) -> str:
    return tomllib.loads((ROOT / provider.folder / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "version"
    ]


FLATMAT_VERSION = _own_version(FLATMAT)


def test_the_release_checks_the_workspace_packages_the_runtime_replaces() -> None:
    assert (
        FREECAD_PINS
        == WORKSPACE_DISTRIBUTIONS
        == ("benchhand-contracts", "benchhand-freecad", "benchhand-provider")
    )


def _copy_workspace(target: Path, *, sources: bool = False) -> None:
    """The workspace's pyproject.toml files, those of each provider of ``OWN_PROVIDERS`` and the built-in manifests
    and locks of FreeCAD and of those providers under `target`; with `sources`, every tracked file of each member and
    of each of those providers' folders, from the working tree, so the copy builds."""
    shutil.copy(ROOT / "pyproject.toml", target / "pyproject.toml")
    members = [path.parent.relative_to(ROOT) for path in workspace_packages(ROOT).values()]
    members += [provider.folder for provider in OWN_PROVIDERS]
    if sources:
        listed = subprocess.run(
            ["git", "-C", str(ROOT), "ls-files", "-z", *map(str, members)], check=True, capture_output=True
        ).stdout.decode()
        files = [Path(name) for name in listed.split("\0") if name and (ROOT / name).is_file()]
    else:
        files = [member / "pyproject.toml" for member in members]
        files += [BUILTIN / "benchhand-provider.toml", BUILTIN / "requirements.lock"]
        for provider in OWN_PROVIDERS:
            builtin = CORE_SOURCE / provider.builtin
            files += [builtin / "benchhand-provider.toml", builtin / "requirements.txt"]
        for kernel in KERNEL_PROVIDERS:
            files += [KERNEL_MANIFESTS / f"{kernel}.toml", KERNEL_MANIFESTS / "locks" / f"{kernel}.txt"]
    for name in files:
        (target / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, target / name)


def _fake_sha256(root: Path, name: str) -> str:
    return hashlib.sha256(f"{root.name} {name}".encode()).hexdigest()


def test_stamping_sets_the_freecad_manifests_version_with_its_provider_projects_and_pins_its_wheels(
    tmp_path: Path,
) -> None:
    _copy_workspace(tmp_path)
    written = stamp(tmp_path, "0.3.0rc1", wheel_sha256=_fake_sha256)
    manifest = tomllib.loads((tmp_path / BUILTIN / "benchhand-provider.toml").read_text(encoding="utf-8"))
    provider = tomllib.loads((tmp_path / "providers/freecad/pyproject.toml").read_text(encoding="utf-8"))
    assert manifest["version"] == provider["project"]["version"] == "0.3.0rc1"
    lock = (tmp_path / BUILTIN / "requirements.lock").read_bytes()
    assert manifest["environment"]["lock"]["sha256"] == hashlib.sha256(lock).hexdigest()
    for name in FREECAD_PINS:
        assert f"{name}==0.3.0rc1 --hash=sha256:{_fake_sha256(tmp_path, name)}\n".encode() in lock
    assert b"==0.0.0" not in lock
    assert {BUILTIN / "benchhand-provider.toml", BUILTIN / "requirements.lock"} <= {
        path.relative_to(tmp_path) for path in written
    }


@pytest.mark.parametrize("provider", OWN_PROVIDERS, ids=lambda provider: provider.name)
def test_stamping_pins_each_own_providers_lock_to_the_wheels_and_keeps_its_distributions_own_version(
    tmp_path: Path, provider: OwnProvider
) -> None:
    """C-15, bhn-mlgww: the release lock pins benchhand-contracts and benchhand-provider at the release and the
    provider's own distribution at its own version, each at its wheel's sha256, so a wheelhouse of the release
    installs it as it is."""
    _copy_workspace(tmp_path)
    written = stamp(tmp_path, "0.3.0rc1", wheel_sha256=_fake_sha256)
    builtin = CORE_SOURCE / provider.builtin
    manifest = tomllib.loads((tmp_path / builtin / "benchhand-provider.toml").read_text(encoding="utf-8"))
    lock = (tmp_path / builtin / "requirements.txt").read_text(encoding="utf-8")
    assert manifest["environment"]["lock"]["sha256"] == hashlib.sha256(lock.encode()).hexdigest()
    own = _own_version(provider)
    assert manifest["version"] == own
    pins = [line for line in lock.splitlines() if line.startswith("benchhand-")]
    assert pins == [
        f"{name}=={own if name == provider.project else '0.3.0rc1'} --hash=sha256:{_fake_sha256(tmp_path, name)}"
        for name in provider.pins
    ]
    assert hashlib.sha256(b"").hexdigest() not in lock
    assert (tmp_path / provider.folder / "pyproject.toml").read_bytes() == (
        ROOT / provider.folder / "pyproject.toml"
    ).read_bytes()
    assert {builtin / "benchhand-provider.toml", builtin / "requirements.txt"} <= {
        path.relative_to(tmp_path) for path in written
    }


def test_the_own_providers_pin_benchhands_distributions_at_these_versions() -> None:
    """The literal pins of each stamped lock: what the release builds from each folder, at its own version."""
    assert {provider.name: (provider.pins, _own_version(provider)) for provider in OWN_PROVIDERS} == {
        "sheet-flatmat": (("benchhand-contracts", "benchhand-flatmat", "benchhand-provider"), "1.1.0"),
        "solver-calculix": (
            ("benchhand-contracts", "benchhand-provider", "benchhand-solver-calculix"),
            "0.1.0",
        ),
        "topopt-scikit": (("benchhand-contracts", "benchhand-provider", "benchhand-topopt-scikit"), "1.0.0"),
        "dynamics-mujoco": (
            ("benchhand-contracts", "benchhand-dynamics-mujoco", "benchhand-provider"),
            "1.0.0",
        ),
    }


EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()


@pytest.mark.parametrize("kernel", KERNEL_PROVIDERS)
def test_stamping_pins_each_kernel_manifest_at_the_release_and_keeps_its_locks_placeholder_hashes(
    tmp_path: Path, kernel: str
) -> None:
    """FR-063 and the lead ruling of 2026-12-23 (bhn-qhi2r): the manifest and its lock ship in the benchhand-kernel
    wheel, so the lock pins benchhand's own four at the release version with the empty file's sha256, and every other
    pin stays as it is."""
    _copy_workspace(tmp_path)
    original = (ROOT / KERNEL_MANIFESTS / "locks" / f"{kernel}.txt").read_text(encoding="utf-8")
    written = stamp(tmp_path, "0.3.0rc1", wheel_sha256=_fake_sha256)
    manifest = tomllib.loads((tmp_path / KERNEL_MANIFESTS / f"{kernel}.toml").read_text(encoding="utf-8"))
    lock = (tmp_path / KERNEL_MANIFESTS / "locks" / f"{kernel}.txt").read_text(encoding="utf-8")
    assert manifest["version"] == "0.3.0rc1"
    assert [pin for pin in manifest["environment"]["dependencies"] if pin.startswith("benchhand")] == [
        "benchhand-kernel==0.3.0rc1"
    ]
    assert manifest["environment"]["lock"]["sha256"] == hashlib.sha256(lock.encode()).hexdigest()
    assert [line for line in lock.splitlines() if line.startswith("benchhand-")] == [
        f"benchhand-contracts==0.3.0rc1 --hash=sha256:{EMPTY_SHA256}",
        f"benchhand-kernel==0.3.0rc1 --hash=sha256:{EMPTY_SHA256}",
        f"benchhand-provider==0.3.0rc1 --hash=sha256:{EMPTY_SHA256}",
        f"benchhand-sdk==0.3.0rc1 --hash=sha256:{EMPTY_SHA256}",
    ]
    assert lock.replace("==0.3.0rc1 --hash", "==0.0.0 --hash") == original
    assert {KERNEL_MANIFESTS / f"{kernel}.toml", KERNEL_MANIFESTS / "locks" / f"{kernel}.txt"} <= {
        path.relative_to(tmp_path) for path in written
    }


def test_stamping_refuses_a_kernel_lock_that_no_longer_hashes_to_its_manifests_sha256_and_writes_nothing(
    tmp_path: Path,
) -> None:
    _copy_workspace(tmp_path)
    lock = tmp_path / KERNEL_MANIFESTS / "locks" / "kernel-cadquery.txt"
    lock.write_text(lock.read_text(encoding="utf-8").replace("cadquery==2.8.0", "cadquery==2.8.1", 1))
    before = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    with pytest.raises(ValueError, match="the kernel-cadquery lock doesn't hash to its manifest's sha256"):
        stamp(tmp_path, "0.3.0rc1", wheel_sha256=_fake_sha256)
    assert {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()} == before


def test_stamping_refuses_a_kernel_lock_without_a_placeholder_pin_and_writes_nothing(tmp_path: Path) -> None:
    _copy_workspace(tmp_path)
    lock = tmp_path / KERNEL_MANIFESTS / "locks" / "kernel-build123d.txt"
    manifest = tmp_path / KERNEL_MANIFESTS / "kernel-build123d.toml"
    text = lock.read_text(encoding="utf-8").replace(
        f"benchhand-sdk==0.0.0 --hash=sha256:{EMPTY_SHA256}\n", ""
    )
    lock.write_text(text, encoding="utf-8")
    old = tomllib.loads(manifest.read_text(encoding="utf-8"))["environment"]["lock"]["sha256"]
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(old, hashlib.sha256(text.encode()).hexdigest()),
        encoding="utf-8",
    )
    before = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    with pytest.raises(ValueError, match="doesn't pin benchhand-sdk once at the placeholder 0.0.0"):
        stamp(tmp_path, "0.3.0rc1", wheel_sha256=_fake_sha256)
    assert {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()} == before


def test_stamping_never_blesses_a_kernel_lock_edited_after_its_sha256_was_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stamp reads the lock once, for its sha256 and its stamp: an edit made just after that read is refused and
    kept, and the manifest never gets the edited lock's sha256 (PR #1139 review)."""
    _copy_workspace(tmp_path)
    lock = tmp_path / KERNEL_MANIFESTS / "locks" / "kernel-cadquery.txt"
    manifest = tmp_path / KERNEL_MANIFESTS / "kernel-cadquery.toml"
    edited = lock.read_bytes() + b"# an edit made while the stamp runs\n"
    real = Path.read_bytes

    def read_bytes(path: Path) -> bytes:
        data = real(path)
        if path == lock and real(lock) != edited:
            lock.write_bytes(edited)
        return data

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    with pytest.raises(ValueError, match="the kernel kernel-cadquery.txt changed while the stamp read it"):
        stamp(tmp_path, "0.3.0rc1", wheel_sha256=_fake_sha256)
    monkeypatch.undo()
    assert lock.read_bytes() == edited
    declared = tomllib.loads(manifest.read_text(encoding="utf-8"))["environment"]["lock"]["sha256"]
    assert declared != hashlib.sha256(edited).hexdigest()
    assert manifest.read_bytes() == (ROOT / KERNEL_MANIFESTS / "kernel-cadquery.toml").read_bytes()


@pytest.mark.parametrize(
    ("file", "edit"),
    [
        (f"locks/{KERNEL_PROVIDERS[-1]}.txt", lambda data: data + b"# an edit made while the stamp runs\n"),
        (f"locks/{KERNEL_PROVIDERS[-1]}.txt", lambda data: data.replace(b"\n", b"\r\n")),
        (f"{KERNEL_PROVIDERS[-1]}.toml", lambda data: data.replace(b"\n", b"\r\n")),
    ],
    ids=["lock-comment", "lock-crlf", "manifest-crlf"],
)
def test_stamping_refuses_a_kernel_lock_edited_after_its_stamp_was_made_and_keeps_the_edit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, file: str, edit: Callable[[bytes], bytes]
) -> None:
    """An edit made after the last kernel's stamp is ready and before the stamp writes is refused, not overwritten,
    and no kernel file is written. An editor's change of line endings alone is an edit too: the stamp compares
    the bytes (PR #1139 review)."""
    _copy_workspace(tmp_path)
    lock = tmp_path / KERNEL_MANIFESTS / file
    edited = edit(lock.read_bytes())
    assert edited != lock.read_bytes()
    real = release_gate_dist.stamp_kernel

    def stamping(folder: Path, name: str, version: str) -> dict[Path, tuple[str, str]]:
        stamped = real(folder, name, version)
        if name == KERNEL_PROVIDERS[-1]:
            lock.write_bytes(edited)
        return stamped

    monkeypatch.setattr(release_gate_dist, "stamp_kernel", stamping)
    kernels = sorted((tmp_path / KERNEL_MANIFESTS).rglob("*.*"))
    before = {path: path.read_bytes() for path in kernels if path != lock}
    with pytest.raises(ValueError, match=f"the kernel {lock.name} changed while the stamp read it"):
        stamp(tmp_path, "0.3.0rc1", wheel_sha256=_fake_sha256)
    assert lock.read_bytes() == edited
    assert {path: path.read_bytes() for path in kernels if path != lock} == before


def test_stamping_refuses_a_sheet_flatmat_lock_that_no_longer_hashes_to_its_manifests_sha256_and_writes_nothing(
    tmp_path: Path,
) -> None:
    _copy_workspace(tmp_path)
    lock = tmp_path / CORE_SOURCE / FLATMAT_BUILTIN / "requirements.txt"
    lock.write_text(lock.read_text(encoding="utf-8").replace("flatmat==0.2.1", "flatmat==0.2.2", 1))
    before = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    with pytest.raises(ValueError, match="the sheet-flatmat lock has sha256 .*; nothing was stamped"):
        stamp(tmp_path, "0.3.0rc1", wheel_sha256=_fake_sha256)
    assert {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()} == before


@pytest.mark.parametrize("provider", OWN_PROVIDERS, ids=lambda provider: provider.name)
def test_stamping_refuses_a_lock_edited_while_its_wheels_build_and_keeps_the_edit(
    tmp_path: Path, provider: OwnProvider
) -> None:
    """The stamp reads the lock, builds the wheels, then writes: an edit made in between is refused, not
    overwritten."""
    _copy_workspace(tmp_path)
    lock = tmp_path / CORE_SOURCE / provider.builtin / "requirements.txt"
    edited = lock.read_bytes() + b"# an edit made while the wheels build\n"

    def building(root: Path, name: str) -> str:
        if name == provider.project:
            lock.write_bytes(edited)
        return _fake_sha256(root, name)

    with pytest.raises(
        ValueError, match=f"the {provider.name} requirements.txt changed while the stamp built"
    ):
        stamp(tmp_path, "0.3.0rc1", wheel_sha256=building)
    assert lock.read_bytes() == edited
    manifest = tomllib.loads((lock.parent / "benchhand-provider.toml").read_text(encoding="utf-8"))
    assert manifest == tomllib.loads(
        (ROOT / CORE_SOURCE / provider.builtin / "benchhand-provider.toml").read_text(encoding="utf-8")
    )


def test_stamping_refuses_a_freecad_manifest_that_is_not_at_the_placeholder(tmp_path: Path) -> None:
    _copy_workspace(tmp_path)
    manifest = tmp_path / BUILTIN / "benchhand-provider.toml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace('version = "0.0.0"', 'version = "0.2.0"', 1)
    )
    before = (tmp_path / "providers/freecad/pyproject.toml").read_bytes()
    with pytest.raises(ValueError, match="FreeCAD manifest's version is '0.2.0'"):
        stamp(tmp_path, "0.3.0rc1", wheel_sha256=_fake_sha256)
    assert (tmp_path / "providers/freecad/pyproject.toml").read_bytes() == before


def test_stamping_refuses_a_lock_that_no_longer_hashes_to_its_manifests_sha256_and_writes_nothing(
    tmp_path: Path,
) -> None:
    """A changed third-party hash would otherwise be blessed: the stamp would hash the changed lock into the
    manifest, and the release check would find the two agree."""
    _copy_workspace(tmp_path)
    lock = tmp_path / BUILTIN / "requirements.lock"
    text = lock.read_text(encoding="utf-8")
    third_party = "7f16c411e7930dc79596d42ab44672a3fe5f60eb34b781a1647e7872363120c7"  # typing-inspection's
    assert text.count(third_party) == 1
    lock.write_text(text.replace(third_party, "0" * 64), encoding="utf-8")
    before = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    with pytest.raises(ValueError, match="but its manifest declares .*; nothing was stamped"):
        stamp(tmp_path, "0.3.0rc1", wheel_sha256=_fake_sha256)
    assert {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()} == before


@pytest.mark.wheel
@pytest.mark.skipif(shutil.which("uv") is None, reason="needs uv")
def test_the_stamped_artifacts_carry_one_freecad_version_and_the_lock_pins_the_built_wheels(
    tmp_path: Path,
) -> None:
    """The release's own steps on a copy of the checkout: stamp, then ``uv build`` of each package the FreeCAD
    provider needs. The built benchhand-core wheel's manifest is at the benchhand-freecad wheel's version, and its
    lock pins each built wheel by its sha256."""
    root, dist = tmp_path / "root", tmp_path / "dist"
    root.mkdir()
    _copy_workspace(root, sources=True)
    stamp(root, "0.3.0rc1")
    for name in ("benchhand-core", *FREECAD_PINS):
        subprocess.run(
            ["uv", "build", "--package", name, "--quiet", "--out-dir", str(dist)],
            cwd=root,
            check=True,
            timeout=600,
        )
    assert check_freecad_dist(dist, "0.3.0rc1") == []


@pytest.mark.wheel
@pytest.mark.skipif(shutil.which("uv") is None, reason="needs uv")
def test_the_stamped_release_builds_each_own_provider_and_its_lock_pins_the_built_wheels(
    tmp_path: Path,
) -> None:
    """The release's own steps on a copy of the checkout, as release.yml's build job runs them: stamp, ``uv build`` of
    benchhand-core and the two packages the providers need, and of each folder of ``OWN_PROVIDERS`` by path. The dist
    check takes each provider's distribution at its own version, and the built benchhand-core wheel's lock of each
    pins each built wheel by its sha256."""
    root, dist = tmp_path / "root", tmp_path / "dist"
    root.mkdir()
    _copy_workspace(root, sources=True)
    stamp(root, "0.3.0rc1")
    targets = [
        ["--package", name] for name in ("benchhand-core", "benchhand-contracts", "benchhand-provider")
    ]
    targets += [[str(root / provider.folder)] for provider in OWN_PROVIDERS]
    for target in targets:
        subprocess.run(
            ["uv", "build", *target, "--quiet", "--out-dir", str(dist)], cwd=root, check=True, timeout=600
        )
    (dist / ".gitignore").unlink(missing_ok=True)
    packages = {"benchhand-core", "benchhand-contracts", "benchhand-provider"}
    own = {provider.project: _own_version(provider) for provider in OWN_PROVIDERS}
    assert check_dist(dist, "0.3.0rc1", packages, own) == []
    for provider in OWN_PROVIDERS:
        assert check_own_dist(dist, "0.3.0rc1", own[provider.project], provider) == [], provider.name


def _core_wheel(dist: Path, manifest: str, lock: str) -> None:
    stem = "benchhand_core-0.3.0rc1"
    with zipfile.ZipFile(dist / f"{stem}-py3-none-any.whl", "w") as wheel:
        wheel.writestr(f"{stem}.dist-info/METADATA", _metadata("benchhand-core", "0.3.0rc1", []))
        wheel.writestr(f"{FREECAD_BUILTIN}/benchhand-provider.toml", manifest)
        wheel.writestr(f"{FREECAD_BUILTIN}/requirements.lock", lock)


def _freecad_dist(
    dist: Path,
    manifest_version: str,
    edit: Callable[[str], str] = lambda lock: lock,
    path: str = "requirements.lock",
) -> None:
    for name in FREECAD_PINS:
        _wheel(dist, name, "0.3.0rc1", [])
    wheels = {name: dist / f"{name.replace('-', '_')}-0.3.0rc1-py3-none-any.whl" for name in FREECAD_PINS}
    lock = edit(
        "".join(
            f"{name}==0.3.0rc1 --hash=sha256:{hashlib.sha256(path.read_bytes()).hexdigest()}\n"
            for name, path in wheels.items()
        )
    )
    digest = hashlib.sha256(lock.encode()).hexdigest()
    manifest = f'version = "{manifest_version}"\n[environment.lock]\npath = "{path}"\nsha256 = "{digest}"\n'
    _core_wheel(dist, manifest, lock)


def test_the_freecad_dist_check_passes_a_manifest_and_lock_that_agree_with_the_wheels(tmp_path: Path) -> None:
    _freecad_dist(tmp_path, "0.3.0rc1")
    assert check_freecad_dist(tmp_path, "0.3.0rc1") == []


def test_the_freecad_dist_check_fails_an_unstamped_manifest(tmp_path: Path) -> None:
    _freecad_dist(tmp_path, "0.0.0")
    assert check_freecad_dist(tmp_path, "0.3.0rc1") == [
        "the FreeCAD manifest is at 0.0.0, benchhand_freecad-0.3.0rc1-py3-none-any.whl at 0.3.0rc1, "
        "the release at 0.3.0rc1"
    ]


def test_the_freecad_dist_check_fails_a_lock_that_pins_another_wheel(tmp_path: Path) -> None:
    _freecad_dist(tmp_path, "0.3.0rc1")
    _wheel(tmp_path, "benchhand-contracts", "0.3.0rc1", ["attrs"])  # rebuilt: other bytes
    assert check_freecad_dist(tmp_path, "0.3.0rc1") == [
        "the FreeCAD lock pins benchhand-contracts==0.3.0rc1, not benchhand_contracts-0.3.0rc1-py3-none-any.whl"
    ]


def test_the_freecad_dist_check_fails_a_lock_that_omits_a_workspace_package(tmp_path: Path) -> None:
    """The FreeCAD install runs with --no-deps, so nothing fills in a package the lock leaves out."""
    _freecad_dist(
        tmp_path,
        "0.3.0rc1",
        lambda lock: "".join(line + "\n" for line in lock.splitlines() if "provider" not in line),
    )
    assert check_freecad_dist(tmp_path, "0.3.0rc1") == ["the FreeCAD lock doesn't pin benchhand-provider"]


def test_the_freecad_dist_check_reads_a_stale_pin_on_a_continued_line_as_the_runtime_does(
    tmp_path: Path,
) -> None:
    def stale(lock: str) -> str:
        return lock.replace("benchhand-provider==0.3.0rc1 --hash", "benchhand-provider==0.0.0 \\\n    --hash")

    _freecad_dist(tmp_path, "0.3.0rc1", stale)
    assert check_freecad_dist(tmp_path, "0.3.0rc1") == [
        "the FreeCAD lock pins benchhand-provider==0.0.0, not benchhand_provider-0.3.0rc1-py3-none-any.whl"
    ]


def test_the_freecad_dist_check_fails_a_manifest_that_names_another_lock(tmp_path: Path) -> None:
    _freecad_dist(tmp_path, "0.3.0rc1", path="other.lock")
    assert check_freecad_dist(tmp_path, "0.3.0rc1") == [
        "the FreeCAD manifest's lock path is 'other.lock', not 'requirements.lock'"
    ]


# --- the dist check ---


def _metadata(name: str, version: str, requires: list[str]) -> str:
    lines = ["Metadata-Version: 2.4", f"Name: {name}", f"Version: {version}"]
    return "\n".join(lines + [f"Requires-Dist: {r}" for r in requires]) + "\n"


def _wheel(dist: Path, name: str, version: str, requires: list[str]) -> None:
    stem = f"{name.replace('-', '_')}-{version}"
    with zipfile.ZipFile(dist / f"{stem}-py3-none-any.whl", "w") as wheel:
        wheel.writestr(f"{stem}.dist-info/METADATA", _metadata(name, version, requires))


def _sdist(dist: Path, name: str, version: str) -> None:
    stem = f"{name.replace('-', '_')}-{version}"
    data = _metadata(name, version, []).encode()
    with tarfile.open(dist / f"{stem}.tar.gz", "w:gz") as sdist:
        info = tarfile.TarInfo(f"{stem}/PKG-INFO")
        info.size = len(data)
        sdist.addfile(info, io.BytesIO(data))


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    """A directory holding a right release of the two packages."""
    _wheel(tmp_path, "benchhand", "0.3.0rc1", ["benchhand-core==0.3.0rc1", "pyyaml>=6.0"])
    _wheel(tmp_path, "benchhand-core", "0.3.0rc1", ["pyyaml>=6.0"])
    for name in PACKAGES:
        _sdist(tmp_path, name, "0.3.0rc1")
    (tmp_path / ".gitignore").write_text("*\n", encoding="utf-8")
    return tmp_path


def test_a_right_release_directory_passes(dist: Path) -> None:
    assert check_dist(dist, "0.3.0rc1", PACKAGES) == []


def test_a_wheel_of_another_version_fails(dist: Path) -> None:
    assert check_dist(dist, "0.3.0", PACKAGES) != []
    assert "benchhand_core-0.3.0rc1.tar.gz: version 0.3.0rc1, not 0.3.0" in check_dist(
        dist, "0.3.0", PACKAGES
    )


def test_an_unpinned_workspace_dependency_fails(dist: Path) -> None:
    _wheel(dist, "benchhand", "0.3.0rc1", ["benchhand-core", "pyyaml>=6.0"])
    assert check_dist(dist, "0.3.0rc1", PACKAGES) == [
        "benchhand-0.3.0rc1-py3-none-any.whl: 'benchhand-core' is not pinned to ==0.3.0rc1"
    ]


CELCHECK_PIN = "benchhand-celcheck=={}; (sys_platform == 'linux' and platform_machine in 'x86_64 aarch64')"


def _with_celcheck(dist: Path, pin: str) -> dict[str, str]:
    """`dist` with benchhand requiring benchhand-celcheck as `pin` says, and the tool's wheel and sdist at 0.1.0."""
    _wheel(dist, "benchhand", "0.3.0rc1", ["benchhand-core==0.3.0rc1", "pyyaml>=6.0", pin])
    _wheel(dist, "benchhand-celcheck", "0.1.0", [])
    _sdist(dist, "benchhand-celcheck", "0.1.0")
    return {"benchhand-celcheck": "0.1.0"}


def test_a_celcheck_pin_at_the_tools_own_version_with_its_marker_passes(dist: Path) -> None:
    own = _with_celcheck(dist, CELCHECK_PIN.format("0.1.0"))
    assert check_dist(dist, "0.3.0rc1", PACKAGES, own) == []


@pytest.mark.parametrize(
    "pin", ["benchhand-celcheck", "benchhand-celcheck>=0.1.0", "benchhand-celcheck==0.0.9"]
)
def test_a_celcheck_pin_that_isnt_the_tools_own_version_fails(dist: Path, pin: str) -> None:
    requirement = f"{pin}; sys_platform == 'linux'"
    own = _with_celcheck(dist, requirement)
    assert check_dist(dist, "0.3.0rc1", PACKAGES, own) == [
        f"benchhand-0.3.0rc1-py3-none-any.whl: {requirement!r} is not pinned to ==0.1.0"
    ]


def test_a_direct_reference_to_celcheck_isnt_the_pin(dist: Path) -> None:
    """``name @ url`` names the project too: a split at the specifier characters alone read it as another project."""
    requirement = "benchhand-celcheck@ https://example.invalid/tool.whl"
    own = _with_celcheck(dist, requirement)
    assert check_dist(dist, "0.3.0rc1", PACKAGES, own) == [
        f"benchhand-0.3.0rc1-py3-none-any.whl: {requirement!r} is not pinned to ==0.1.0"
    ]


def test_a_marker_on_a_workspace_pin_fails(dist: Path) -> None:
    """Only the tool of its own, whose wheel ships on some platforms, may be conditional: benchhand-core is needed
    everywhere."""
    requirement = "benchhand-core==0.3.0rc1; sys_platform == 'linux'"
    _wheel(dist, "benchhand", "0.3.0rc1", [requirement, "pyyaml>=6.0"])
    assert check_dist(dist, "0.3.0rc1", PACKAGES, {}) == [
        f"benchhand-0.3.0rc1-py3-none-any.whl: {requirement!r} is not pinned to ==0.3.0rc1"
    ]


def test_stamping_leaves_the_celcheck_pin_at_the_tools_own_version() -> None:
    text = PYPROJECT.replace(
        '  "benchhand-core",\n', f'  "benchhand-core",\n  "{CELCHECK_PIN.format("0.1.0")}",\n'
    )
    stamped = stamp_text(text, "0.3.0rc1", PACKAGES)
    assert tomllib.loads(stamped)["project"]["dependencies"] == [
        "benchhand-core==0.3.0rc1",
        CELCHECK_PIN.format("0.1.0"),
        "pyyaml>=6.0",
    ]


def test_a_missing_sdist_or_a_stray_file_fails(dist: Path) -> None:
    (dist / "benchhand_core-0.3.0rc1.tar.gz").unlink()
    (dist / "notes.txt").write_text("", encoding="utf-8")
    assert check_dist(dist, "0.3.0rc1", PACKAGES) == [
        "notes.txt: neither a wheel nor an sdist",
        "benchhand-core: expected one wheel and one sdist, found ['wheel']",
    ]


def test_a_wheel_of_a_package_outside_the_workspace_fails(dist: Path) -> None:
    _wheel(dist, "benchhand-extra", "0.3.0rc1", [])
    assert (
        "benchhand_extra-0.3.0rc1-py3-none-any.whl: benchhand-extra is not a workspace package"
        in check_dist(dist, "0.3.0rc1", PACKAGES)
    )


def test_benchhand_flatmat_passes_the_dist_check_at_its_own_version_and_fails_at_another(dist: Path) -> None:
    _wheel(dist, "benchhand-flatmat", "1.1.0", ["benchhand-provider", "flatmat==0.2.1"])
    _sdist(dist, "benchhand-flatmat", "1.1.0")
    assert check_dist(dist, "0.3.0rc1", PACKAGES, {"benchhand-flatmat": "1.1.0"}) == []
    assert check_dist(dist, "0.3.0rc1", PACKAGES, {"benchhand-flatmat": "1.2.0"}) == [
        "benchhand_flatmat-1.1.0-py3-none-any.whl: version 1.1.0, not 1.2.0",
        "benchhand_flatmat-1.1.0.tar.gz: version 1.1.0, not 1.2.0",
    ]


def test_a_release_without_benchhand_flatmat_fails_the_dist_check(dist: Path) -> None:
    assert check_dist(dist, "0.3.0rc1", PACKAGES, {"benchhand-flatmat": "1.1.0"}) == [
        "benchhand-flatmat: expected one wheel and one sdist, found []"
    ]


@pytest.mark.parametrize("provider", OWN_PROVIDERS, ids=lambda provider: provider.name)
def test_check_dist_refuses_an_own_project_without_its_builtin_manifest(
    tmp_path: Path, provider: OwnProvider, capsys: pytest.CaptureFixture[str]
) -> None:
    """The provider's project is on the tree and its wheel and sdist are in the dist, but its built-in manifest and
    lock are in neither the source nor the built benchhand-core wheel: an installed host couldn't discover it, so
    check-dist names what is missing. The other providers' projects have no package on this tree, and are left
    out as #1082 leaves such a project."""
    root, dist = tmp_path / "root", tmp_path / "dist"
    dist.mkdir()
    root.mkdir()
    shutil.copy(ROOT / "pyproject.toml", root / "pyproject.toml")
    folders = [path.parent.relative_to(ROOT) for path in workspace_packages(ROOT).values()] + [
        provider.folder
    ]
    for folder in folders:
        (root / folder).mkdir(parents=True)
        shutil.copy(ROOT / folder / "pyproject.toml", root / folder / "pyproject.toml")
    package = (
        root / CORE_SOURCE / BUILTIN_PACKAGE
    )  # the built-in providers' package, without this one's folder
    package.mkdir(parents=True)
    shutil.copy(ROOT / CORE_SOURCE / BUILTIN_PACKAGE / "__init__.py", package / "__init__.py")
    versions = dict.fromkeys(workspace_packages(ROOT), "0.3.0rc1") | {
        provider.project: _own_version(provider)
    }
    for name, version in versions.items():
        _wheel(dist, name, version, [])
        _sdist(dist, name, version)

    assert release_gate(["check-dist", str(dist), "0.3.0rc1", "--root", str(root)]) == 1
    builtin = CORE_SOURCE / provider.builtin
    assert capsys.readouterr().err.splitlines() == [
        f"release-gate: {builtin / 'benchhand-provider.toml'}: missing, but the {provider.project} project is on "
        "the tree",
        f"release-gate: {builtin / 'requirements.txt'}: missing, but the {provider.project} project is on the tree",
        f"release-gate: the {provider.name} manifest or lock is unreadable (benchhand_core-0.3.0rc1-py3-none-any.whl: "
        f"no {provider.builtin}/benchhand-provider.toml of at most 1048576 bytes)",
    ]


Edit = Callable[[str, str], str]
"""An edit of a kernel provider's stamped manifest or lock text, given the provider's name."""


def _kernel_wheel(
    dist: Path, scratch: Path, *, manifest: Edit = lambda _, text: text, lock: Edit = lambda _, text: text
) -> Path:
    """A benchhand-kernel wheel at 0.3.0rc1 in ``dist`` that ships each kernel manifest and lock as the release
    stamps them, with ``lock`` applied to each lock (the manifest's lock sha256 to match) and then ``manifest``."""
    shutil.copytree(ROOT / KERNEL_MANIFESTS, scratch)
    stem = "benchhand_kernel-0.3.0rc1"
    path = dist / f"{stem}-py3-none-any.whl"
    with zipfile.ZipFile(path, "w") as wheel:
        wheel.writestr(f"{stem}.dist-info/METADATA", _metadata("benchhand-kernel", "0.3.0rc1", []))
        for name in KERNEL_PROVIDERS:
            stamped = {
                path.suffix: text for path, (_, text) in stamp_kernel(scratch, name, "0.3.0rc1").items()
            }
            text = lock(name, stamped[".txt"])
            sha256 = {each: hashlib.sha256(each.encode()).hexdigest() for each in (stamped[".txt"], text)}
            toml = set_lock_sha256(stamped[".toml"], sha256[stamped[".txt"]], sha256[text])
            wheel.writestr(f"{kernel_member(name)}/benchhand-provider.toml", manifest(name, toml))
            wheel.writestr(f"{kernel_member(name)}/locks/{name}.txt", text)
    return path


def _in_cadquery(old: str, new: str) -> Edit:
    return lambda name, text: text.replace(old, new, 1) if name == "kernel-cadquery" else text


KERNEL_WHEEL = "benchhand_kernel-0.3.0rc1-py3-none-any.whl"
CADQUERY_MANIFEST = f"{KERNEL_WHEEL}: benchhand_kernel/cadquery/benchhand-provider.toml"
CADQUERY_LOCK = f"{KERNEL_WHEEL}: benchhand_kernel/cadquery/locks/kernel-cadquery.txt"
OWN_PLACEHOLDERS = "benchhand-contracts==0.3.0rc1 (placeholder), benchhand-kernel==0.3.0rc1 (placeholder), benchhand-provider==0.3.0rc1 (placeholder)"
NOT_EACH = "not each of benchhand-contracts, benchhand-kernel, benchhand-provider, benchhand-sdk at 0.3.0rc1 and the placeholder sha256"


def test_the_kernel_dist_check_passes_the_manifests_and_locks_as_the_release_stamps_them(
    tmp_path: Path,
) -> None:
    _kernel_wheel(tmp_path, tmp_path / "scratch")
    assert check_kernel_dist(tmp_path, "0.3.0rc1") == []


@pytest.mark.parametrize(
    ("edits", "problem"),
    [
        (
            {"manifest": _in_cadquery('"benchhand-kernel==0.3.0rc1"', '"benchhand-kernel==0.0.0"')},
            f"{CADQUERY_MANIFEST} pins ['benchhand-kernel==0.0.0'], not benchhand-kernel==0.3.0rc1 alone (FR-063)",
        ),
        (
            {"manifest": _in_cadquery('version = "0.3.0rc1"', 'version = "0.0.0"')},
            f"{CADQUERY_MANIFEST} is at '0.0.0'",
        ),
        (
            {
                "lock": _in_cadquery(
                    f"benchhand-sdk==0.3.0rc1 --hash=sha256:{EMPTY_SHA256}",
                    f"benchhand-sdk==0.0.0 --hash=sha256:{EMPTY_SHA256}",
                )
            },
            f"{CADQUERY_LOCK} pins {OWN_PLACEHOLDERS}, benchhand-sdk==0.0.0 (placeholder), {NOT_EACH}",
        ),
        (
            {
                "lock": _in_cadquery(
                    f"benchhand-sdk==0.3.0rc1 --hash=sha256:{EMPTY_SHA256}",
                    f"benchhand-sdk==0.3.0rc1 --hash=sha256:{EMPTY_SHA256} --hash=sha256:{'1' * 64}",
                )
            },
            f"{CADQUERY_LOCK} pins {OWN_PLACEHOLDERS}, benchhand-sdk==0.3.0rc1 (placeholder), {NOT_EACH}",
        ),
        (
            {
                "lock": _in_cadquery(
                    f"benchhand-sdk==0.3.0rc1 --hash=sha256:{EMPTY_SHA256}",
                    f"benchhand-sdk==0.3.0rc1 --hash=sha256:{'1' * 64}",
                )
            },
            f"{CADQUERY_LOCK} pins {OWN_PLACEHOLDERS}, benchhand-sdk==0.3.0rc1, {NOT_EACH}",
        ),
        (
            {"manifest": _in_cadquery('sha256 = "', 'sha256 = "0')},
            f"{CADQUERY_LOCK} doesn't hash to {CADQUERY_MANIFEST}'s lock sha256",
        ),
        (
            {
                "manifest": _in_cadquery(
                    '"benchhand-kernel==0.3.0rc1"', '"benchhand-kernel==0.3.0rc1", " benchhand-kernel==0.0.0"'
                )
            },
            f"{CADQUERY_MANIFEST} pins ['benchhand-kernel==0.3.0rc1', ' benchhand-kernel==0.0.0'], not "
            "benchhand-kernel==0.3.0rc1 alone (FR-063)",
        ),
    ],
    ids=[
        "manifest-pin",
        "manifest-version",
        "lock-placeholder-version",
        "lock-mixed-hash",
        "lock-real-hash",
        "lock-sha256",
        "manifest-stale-pin-with-leading-space",
    ],
)
def test_the_kernel_dist_check_names_a_manifest_or_lock_the_release_didnt_stamp(
    tmp_path: Path, edits: dict[str, Edit], problem: str
) -> None:
    _kernel_wheel(tmp_path, tmp_path / "scratch", **edits)
    assert check_kernel_dist(tmp_path, "0.3.0rc1") == [problem]


def test_the_kernel_dist_check_names_a_placeholder_pin_wrapped_onto_a_continuation_line_the_runtime_refuses(
    tmp_path: Path,
) -> None:
    """A requirements formatter can wrap a pin's hash onto a continuation line and keep its parsed name, version
    and hash. The host replaces a placeholder only on a line of its own and refuses this lock, so check-dist names it
    with the runtime's own check (PR #1139 review)."""
    one_line = f"benchhand-sdk==0.3.0rc1 --hash=sha256:{EMPTY_SHA256}\n"
    wrapped = f"benchhand-sdk==0.3.0rc1 \\\n    --hash=sha256:{EMPTY_SHA256}\n"
    wheel = _kernel_wheel(tmp_path, tmp_path / "scratch", lock=_in_cadquery(one_line, wrapped))
    with zipfile.ZipFile(wheel) as archive:
        lock = archive.read(f"{kernel_member('kernel-cadquery')}/locks/kernel-cadquery.txt").decode()
    assert wrapped in lock
    assert one_line not in lock
    assert check_kernel_dist(tmp_path, "0.3.0rc1") == [
        f"{CADQUERY_LOCK} is refused as the runtime reads it: the lock pins benchhand-contracts, benchhand-kernel, "
        "benchhand-provider, benchhand-sdk at the unpublished placeholder, each of which must be its one pin, on a line of its own, with no other hash: "
        "<name>==<version> --hash=sha256:<the empty file's>"
    ]
    builder = EnvironmentBuilder("/nonexistent/uv", tmp_path / "cache")
    with pytest.raises(EnvironmentBuildFailure, match="on a line of its own"):
        uv_lock_with_release_wheels(
            builder,
            lock,
            hashlib.sha256(lock.encode()).hexdigest(),
            pins=INSTALLED_PROVIDERS["kernel-cadquery"].pins,
            wheelhouse=tmp_path / "house",
        )
    assert not (tmp_path / "cache").exists()


def _flatmat_dist(dist: Path, manifest_version: str, edit: Callable[[str], str] = lambda lock: lock) -> None:
    versions = {
        "benchhand-contracts": "0.3.0rc1",
        "benchhand-flatmat": "1.1.0",
        "benchhand-provider": "0.3.0rc1",
    }
    for name, version in versions.items():
        _wheel(dist, name, version, [])
    lines = []
    for name, version in versions.items():
        wheel = dist / f"{name.replace('-', '_')}-{version}-py3-none-any.whl"
        lines.append(f"{name}=={version} --hash=sha256:{hashlib.sha256(wheel.read_bytes()).hexdigest()}\n")
    lock = edit("".join(lines))
    digest = hashlib.sha256(lock.encode()).hexdigest()
    manifest = f'version = "{manifest_version}"\n[environment.lock]\npath = "requirements.txt"\nsha256 = "{digest}"\n'
    stem = "benchhand_core-0.3.0rc1"
    with zipfile.ZipFile(dist / f"{stem}-py3-none-any.whl", "w") as wheel:
        wheel.writestr(f"{stem}.dist-info/METADATA", _metadata("benchhand-core", "0.3.0rc1", []))
        wheel.writestr(f"{FLATMAT_BUILTIN}/benchhand-provider.toml", manifest)
        wheel.writestr(f"{FLATMAT_BUILTIN}/requirements.txt", lock)


def test_the_flatmat_dist_check_passes_a_manifest_and_lock_that_agree_with_the_wheels(tmp_path: Path) -> None:
    _flatmat_dist(tmp_path, "1.1.0")
    assert check_own_dist(tmp_path, "0.3.0rc1", "1.1.0", FLATMAT) == []


def test_the_flatmat_dist_check_fails_an_unstamped_pin_and_a_manifest_at_another_version(
    tmp_path: Path,
) -> None:
    empty = hashlib.sha256(b"").hexdigest()

    def unstamped(lock: str) -> str:
        head, _, _ = lock.partition("benchhand-provider==")
        return f"{head}benchhand-provider==0.0.0 --hash=sha256:{empty}\n"

    _flatmat_dist(tmp_path, "1.0.0", unstamped)
    assert check_own_dist(tmp_path, "0.3.0rc1", "1.1.0", FLATMAT) == [
        "the sheet-flatmat manifest is at 1.0.0, benchhand_flatmat-1.1.0-py3-none-any.whl at 1.1.0, its project at "
        "1.1.0",
        "the sheet-flatmat lock pins benchhand-provider==0.0.0, not benchhand_provider-0.3.0rc1-py3-none-any.whl",
    ]


def test_the_release_checks_the_distributions_the_runtime_builds_from_the_checkout() -> None:
    """Each provider the release stamps is one a checkout builds the same three distributions for, from the same
    folders: the runtime's ``CHECKOUT_PROVIDERS`` and the stamp's ``OWN_PROVIDERS`` name one set."""
    from benchhand_core.freecad.workspace import CHECKOUT_PROVIDERS

    assert {
        name: (tuple(entry.members), entry.manifest.parent.name) for name, entry in CHECKOUT_PROVIDERS.items()
    } == {provider.name: (provider.pins, provider.name) for provider in OWN_PROVIDERS}
    for provider in OWN_PROVIDERS:
        assert CHECKOUT_PROVIDERS[provider.name].members[provider.project] == provider.folder
