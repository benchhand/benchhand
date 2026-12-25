# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``freecad`` environment build as steps inside spec 010's builder: ``site/``, ``Mod/<addon>/``, the user
template, the key and the per-job folders (spec 015, F4; FR-022 to FR-025, FR-041, FR-059, FR-069; SC-005; plan X2).

The builds run the real ``EnvironmentBuilder`` and the real ``uv``, offline, over wheels of synthetic packages. A local
HTTPS server stands in for GitHub's codeload and for the host of a pinned file, and a stand-in ``freecadcmd`` in a
fixture FreeCAD install reports FreeCAD 1.1.4's CPython 3.11 on Linux. The host's ``freecad`` branch calls the build in
``bhn-5lyd``; the host test here points its files-only resolution at the build, so a failure goes through the host as
it does for any provider."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import pytest
from api.host_support import call_lease
from api.wheel_support import FIXTURES
from benchhand_contracts import violations
from benchhand_contracts.models.provider.environment_record_schema import AddonsRecord
from benchhand_contracts.models.provider.manifest_schema import FreecadAddon, PinnedFile
from benchhand_core.config import ConfigPaths, load_config
from benchhand_core.freecad.addons import AddonFailure
from benchhand_core.freecad.environment import (
    ADDONS_FILE,
    FreecadEnvironment,
    JobFolders,
    build_freecad_environment,
    job_folders,
    resolve_freecad_environment,
)
from benchhand_core.freecad.site_packages import LockAbiMismatch
from benchhand_core.middleware.digest import canonical_sha256
from benchhand_core.providers import InputRoots, ProviderHost
from benchhand_core.providers.environments.builder import (
    BuildRequest,
    BuiltEnvironment,
    EnvironmentBuilder,
    EnvironmentBuildFailure,
    ResolvedBuild,
)
from benchhand_core.providers.environments.freecad import FreeCADInterpreter, FreeCADNotFound
from benchhand_core.providers.environments.store import (
    MARKER_FILE,
    RootRecord,
    environments_folder,
    locate_environment,
)
from benchhand_core.providers.manifests import MANIFEST_FILE
from pydantic import JsonValue

from .test_freecad_addons import (  # noqa: F401 - the fixtures are used by name
    ASSEMBLY4,
    SHEETMETAL,
    Codeload,
    certificate,
    path_of,
    server,
    sha,
    tarball,
)
from .test_freecad_lock import LINUX, make_wheel, stand_in, uv, wheels  # noqa: F401

FASTCORE_TAG = "cp311-cp311-manylinux_2_17_x86_64"
RECORD_ID = "https://benchhand.dev/contracts/provider/environment-record.schema.json"
PINNED = b"a pinned file\n"
PINNED_URL = "/files/data.bin"


def archive(pinned: tuple[str, str, str]) -> bytes:
    """The codeload tarball of ``pinned``: its ``InitGui.py`` and a ``COMMIT`` file that names the commit."""
    owner, repo, commit = pinned
    return tarball(f"{repo}-{commit}", {"InitGui.py": f"# {repo}\n".encode(), "COMMIT": commit.encode()})


def addon(pinned: tuple[str, str, str]) -> FreecadAddon:
    return FreecadAddon(url=f"https://github.com/{pinned[0]}/{pinned[1]}", commit=pinned[2])


def snapshot(folder: Path) -> dict[str, tuple[str, int, int]]:
    """Every path under ``folder`` with a digest of its bytes or link target, its mode and its mtime."""
    found: dict[str, tuple[str, int, int]] = {}
    for path in sorted(folder.rglob("*")):
        status = path.lstat()
        if path.is_symlink():
            what = f"link {path.readlink()}"
        elif path.is_dir():
            what = "folder"
        else:
            what = hashlib.sha256(path.read_bytes()).hexdigest()
        found[path.relative_to(folder).as_posix()] = (what, status.st_mode, status.st_mtime_ns)
    return found


@dataclass
class World:
    """One test's builder, FreeCAD install and user FreeCAD folder, the wheels and the archive server."""

    builder: EnvironmentBuilder
    install: Path
    user_folder: Path
    server: Codeload
    wheels: Path
    interpreter: Path
    fastcore: str
    purepkg: str

    def serve(self, *pinned: tuple[str, str, str]) -> dict[tuple[str, str, str], bytes]:
        data = {each: archive(each) for each in pinned}
        for each, content in data.items():
            self.server.serve(each, content)
        return data

    def lock(self, data: dict[tuple[str, str, str], bytes], comment: str = "") -> bytes:
        lines = [comment, f"--find-links {self.wheels}\n"]
        lines += [
            f"fastcore==1.0 --hash=sha256:{self.fastcore}\n",
            f"purepkg==2.0 --hash=sha256:{self.purepkg}\n",
        ]
        for (owner, repo, commit), content in data.items():
            lines.append(
                f"{repo.lower()} @ https://codeload.github.com/{owner}/{repo}/tar.gz/{commit} "
                f"--hash=sha256:{sha(content)}\n"
            )
        return "".join(lines).encode()

    def environment(
        self,
        data: dict[tuple[str, str, str], bytes],
        *,
        comment: str = "",
        files: tuple[PinnedFile, ...] = (),
    ) -> FreecadEnvironment:
        lock = self.lock(data, comment)
        return FreecadEnvironment(
            "fcad",
            self.interpreter,
            "1.1.4",
            lock,
            sha(lock),
            tuple(addon(each) for each in data),
            files,
            10.0,
        )

    def pinned_file(self, name: str) -> PinnedFile:
        return PinnedFile(name=name, url=self.server.base + PINNED_URL, sha256=sha(PINNED))

    def build(self, environment: FreecadEnvironment) -> BuiltEnvironment:
        return build_freecad_environment(self.builder, environment)

    def entries(self) -> list[str]:
        folder = environments_folder(self.builder.cache)
        return sorted(path.name for path in folder.iterdir()) if folder.exists() else []


@pytest.fixture
def world(tmp_path: Path, server: Codeload, wheels: Path) -> Iterator[World]:  # noqa: F811
    install = tmp_path / "freecad-install"
    (install / "bin").mkdir(parents=True)
    stand = stand_in(tmp_path, LINUX)
    interpreter = install / "bin" / "freecadcmd"
    shutil.move(stand, interpreter)
    (install / "lib").mkdir()
    (install / "lib" / "FreeCAD.so").write_bytes(b"\x7fELF fixture")
    user_folder = tmp_path / "home" / ".local" / "share" / "FreeCAD"
    (user_folder / "Mod" / "MyAddon").mkdir(parents=True)
    (user_folder / "Mod" / "MyAddon" / "InitGui.py").write_text("# the user's own addon\n")
    (user_folder.parent / "FreeCAD.conf").write_text("[General]\n")
    server.routes[PINNED_URL] = lambda handler: _send(handler, PINNED)
    fastcore = make_wheel(wheels, "fastcore", "1.0", FASTCORE_TAG)
    purepkg = make_wheel(wheels, "purepkg", "2.0", "py3-none-any")
    builder = EnvironmentBuilder(uv(), tmp_path / "cache")
    before = snapshot(tmp_path / "freecad-install"), snapshot(tmp_path / "home")
    yield World(builder, install, user_folder, server, wheels, interpreter, fastcore, purepkg)
    assert (snapshot(tmp_path / "freecad-install"), snapshot(tmp_path / "home")) == before


def _send(handler: BaseHTTPRequestHandler, data: bytes) -> None:
    handler.send_response(200)
    handler.send_header("Content-Length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)


def test_the_built_environment_holds_both_addons_at_their_commits_and_the_locked_packages(
    world: World,
) -> None:
    data = world.serve(SHEETMETAL, ASSEMBLY4)

    built = world.build(world.environment(data))

    assert built.built is True
    assert built.path == environments_folder(world.builder.cache) / built.key.digest
    assert sorted(path.name for path in built.path.iterdir()) == sorted(
        [ADDONS_FILE, MARKER_FILE, "Mod", "site", "user"]
    )
    assert (built.path / "Mod/FreeCAD_SheetMetal/COMMIT").read_text() == SHEETMETAL[2]
    assert (built.path / "Mod/FreeCAD_Assembly4/COMMIT").read_text() == ASSEMBLY4[2]
    assert (built.path / "Mod/FreeCAD_SheetMetal/InitGui.py").read_text() == "# FreeCAD_SheetMetal\n"
    assert f"TAG = '{FASTCORE_TAG}'" in (built.path / "site/fastcore/__init__.py").read_text()
    assert "TAG = 'py3-none-any'" in (built.path / "site/purepkg/__init__.py").read_text()
    assert (built.path / MARKER_FILE).read_text().count(built.key.digest) == 1
    assert world.entries() == [built.key.digest, f"{built.key.digest}.lock"]


def test_the_built_environment_records_its_key_and_addons_sorted_by_url_for_the_provider_to_report(
    world: World,
) -> None:
    """The provider's runtime report names the addons from this record (``benchhand_cad_app_freecad``), so it holds
    each addon's url and commit as ``common/runtime`` has them, sorted by url, whatever the manifest's order, and
    the key of the build that wrote it, which the provider checks against the marker's."""
    data = world.serve(SHEETMETAL, ASSEMBLY4)

    built = world.build(world.environment(data))

    assert json.loads((built.path / ADDONS_FILE).read_text()) == {
        "key": built.key.digest,
        "addons": [
            {"url": f"https://github.com/{owner}/{repo}", "commit": commit}
            for owner, repo, commit in sorted((ASSEMBLY4, SHEETMETAL), key=lambda each: each[1])
        ],
    }
    assert ADDONS_FILE == "addons.json"


def test_the_record_is_the_generated_envelope_and_nothing_else(world: World) -> None:
    """``addons.json`` is an ``AddonsRecord`` of ``contracts/provider/environment-record``: it validates against the
    published schema and parses into the generated model, whose bytes it equals."""
    built = world.build(world.environment(world.serve(SHEETMETAL, ASSEMBLY4)))
    raw = (built.path / ADDONS_FILE).read_bytes()

    assert violations(RECORD_ID, json.loads(raw)) == []
    parsed = AddonsRecord.model_validate_json(raw)
    assert parsed.key == built.key.digest
    assert [addon.url for addon in parsed.addons] == [
        "https://github.com/" + "/".join(pinned[:2]) for pinned in (ASSEMBLY4, SHEETMETAL)
    ]
    assert violations(RECORD_ID, {**json.loads(raw), "extra": 1}) != []


MOVED_SHEETMETAL = (SHEETMETAL[0], SHEETMETAL[1], "6d3b7e4f0a1c2b5d8e9f3a4b7c0d1e2f5a6b8c9d")


def _no_record(folder: Path, world: World) -> str:
    """A folder built before the record existed: its marker and folders match, and it has no ``addons.json``."""
    (folder / ADDONS_FILE).unlink()
    return f"the environment has no {ADDONS_FILE}"


def _another_builds_record(folder: Path, world: World) -> str:
    """The record of a build of another SheetMetal commit, copied over this one's, as a cache restore could."""
    other = world.build(world.environment(world.serve(MOVED_SHEETMETAL)))
    shutil.copyfile(other.path / ADDONS_FILE, folder / ADDONS_FILE)
    return f"the environment's {ADDONS_FILE} isn't the one its build writes"


def _record_of_the_key_with_another_commit(folder: Path, world: World) -> str:
    """The record still names the key, and lists another commit."""
    record = json.loads((folder / ADDONS_FILE).read_text())
    record["addons"][0]["commit"] = MOVED_SHEETMETAL[2]
    (folder / ADDONS_FILE).write_text(json.dumps(record))
    return f"the environment's {ADDONS_FILE} isn't the one its build writes"


def _record_with_more_bytes(folder: Path, world: World) -> str:
    (folder / ADDONS_FILE).write_bytes((folder / ADDONS_FILE).read_bytes() + b" ")
    return f"the environment's {ADDONS_FILE} isn't the one its build writes"


def _fifo_record(folder: Path, world: World) -> str:
    (folder / ADDONS_FILE).unlink()
    os.mkfifo(folder / ADDONS_FILE)
    return f"the environment's {ADDONS_FILE} isn't a regular file"


def _linked_record(folder: Path, world: World) -> str:
    """A restored cache whose ``addons.json`` is a link to an in-folder copy with the right bytes: the provider's
    startup opens the record without following a link, so the folder isn't ready."""
    (folder / "addons.copy").write_bytes((folder / ADDONS_FILE).read_bytes())
    (folder / ADDONS_FILE).unlink()
    (folder / ADDONS_FILE).symlink_to("addons.copy")
    return f"the environment's {ADDONS_FILE} isn't a regular file"


@pytest.mark.parametrize(
    "spoil",
    [
        _no_record,
        _another_builds_record,
        _record_of_the_key_with_another_commit,
        _record_with_more_bytes,
        _fifo_record,
        _linked_record,
    ],
    ids=["missing", "another build's", "another commit", "longer", "a fifo", "a link"],
)
def test_a_ready_environment_whose_addon_record_isnt_its_builds_is_rebuilt_and_never_reused(
    world: World, spoil: Callable[[Path, World], str]
) -> None:
    """The marker, the folders and the pinned files all match, but ``addons.json`` is missing, or isn't the bytes
    this build writes for its key and addons: the builder's cache hit and the store's lookup refuse the folder,
    and the next build rebuilds it cold with the right record."""
    environment = world.environment(world.serve(SHEETMETAL))
    first = world.build(environment)
    written = (first.path / ADDONS_FILE).read_bytes()
    reason = spoil(first.path, world)
    requests = len(world.server.requests)
    resolved = resolve_freecad_environment(world.builder, environment)

    assert resolved.records == (RootRecord(ADDONS_FILE, written),)
    assert world.builder.found(resolved) is None
    lookup = locate_environment(
        first.key, (), cache=world.builder.cache, layout=resolved.layout, records=resolved.records
    )
    assert lookup.found is None
    assert [refused.reason for refused in lookup.refused] == [reason]

    again = world.build(environment)

    assert (again.key, again.path, again.built) == (first.key, first.path, True)
    assert (again.path / ADDONS_FILE).read_bytes() == written
    assert len(world.server.requests) == requests + 1, "the addon fetched again: a cold build"
    assert world.build(environment).built is False


def test_a_ready_environment_whose_marker_is_a_link_is_rebuilt_and_never_reused(world: World) -> None:
    """The marker is read as the provider's startup reads it, never through a link: a link to an in-folder copy
    with the right bytes is refused by the store's lookup and the next build rebuilds the folder."""
    environment = world.environment(world.serve(SHEETMETAL))
    first = world.build(environment)
    (first.path / "marker.copy").write_bytes((first.path / MARKER_FILE).read_bytes())
    (first.path / MARKER_FILE).unlink()
    (first.path / MARKER_FILE).symlink_to("marker.copy")
    resolved = resolve_freecad_environment(world.builder, environment)

    lookup = locate_environment(
        first.key, (), cache=world.builder.cache, layout=resolved.layout, records=resolved.records
    )

    assert lookup.found is None
    assert [refused.reason for refused in lookup.refused] == ["the marker isn't a regular file"]
    assert world.build(environment).built is True
    assert (first.path / MARKER_FILE).is_symlink() is False


def test_the_lookup_opens_the_marker_and_the_record_by_name_and_needs_no_folder_read_permission(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The provider's startup opens ``benchhand-environment.json`` and ``addons.json`` by their paths, which needs
    search permission on the folder and no more. The lookup opens the same two files the same way: no folder is
    opened (a folder opened for reading needs read permission where there is no ``O_PATH``) and no file through a
    folder handle, and each is opened without following a link or waiting for a writer."""
    environment = world.environment(world.serve(SHEETMETAL))
    first = world.build(environment)
    resolved = resolve_freecad_environment(world.builder, environment)
    opened: list[tuple[str, int, int | None]] = []
    real_open = os.open

    def spy(path: str | Path, flags: int, *args: int, dir_fd: int | None = None) -> int:
        opened.append((os.fspath(path), flags, dir_fd))
        return real_open(path, flags, *args, dir_fd=dir_fd)

    monkeypatch.setattr(os, "open", spy)

    lookup = locate_environment(
        first.key, (), cache=world.builder.cache, layout=resolved.layout, records=resolved.records
    )

    assert lookup.found is not None
    here = [
        entry for entry in opened if entry[0].startswith(str(first.path.resolve())) or entry[2] is not None
    ]
    assert sorted(Path(path).name for path, _, _ in here) == sorted([ADDONS_FILE, MARKER_FILE])
    for _, flags, dir_fd in here:
        assert dir_fd is None
        assert not flags & os.O_DIRECTORY
        assert flags & os.O_NOFOLLOW
        assert flags & os.O_NONBLOCK


def test_the_key_is_spec_010s_canonical_key_with_the_freecad_inputs_added(world: World) -> None:
    data = world.serve(SHEETMETAL)
    environment = world.environment(data, files=(world.pinned_file("data.bin"),))

    built = world.build(environment)

    def distribution(name: str, version: str, digest: str) -> dict[str, JsonValue]:
        source = {"type": "index", "default_index": "https://pypi.org/simple", "extra_indexes": []}
        return {
            "name": name,
            "version": version,
            "sha256": [digest],
            "source": {**source, "find_links": [str(world.wheels)]},
            "marker": "",
            "extras": [],
        }

    payload: JsonValue = {
        "interpreter": "1.1.4",
        "platform": "manylinux_2_35_x86_64",
        "resolved": [
            distribution("fastcore", "1.0", world.fastcore),
            distribution("purepkg", "2.0", world.purepkg),
        ],
        "files": [{"name": "data.bin", "sha256": sha(PINNED)}],
        "freecad": {
            "abi": "cp311",
            "lock_sha256": environment.lock_sha256,
            "addons": [{"url": "https://github.com/shaise/FreeCAD_SheetMetal", "commit": SHEETMETAL[2]}],
        },
    }
    assert built.key.digest == canonical_sha256(payload)
    assert built.launched().target == ("FreeCAD 1.1.4 (cp311)", "manylinux_2_35_x86_64")  # env/lock.txt


def test_the_same_inputs_find_the_ready_environment_and_build_nothing(world: World) -> None:
    data = world.serve(SHEETMETAL)
    environment = world.environment(data)
    first = world.build(environment)
    requests = list(world.server.requests)

    again = world.build(environment)

    assert (again.key, again.path, again.built) == (first.key, first.path, False)
    assert world.server.requests == requests


def test_another_addon_commit_gives_a_new_key_and_a_rebuild(world: World) -> None:
    older = world.build(world.environment(world.serve(SHEETMETAL)))
    moved = (SHEETMETAL[0], SHEETMETAL[1], "6d3b7e4f0a1c2b5d8e9f3a4b7c0d1e2f5a6b8c9d")

    newer = world.build(world.environment(world.serve(moved)))

    assert newer.built is True
    assert newer.key != older.key
    assert (newer.path / "Mod/FreeCAD_SheetMetal/COMMIT").read_text() == moved[2]
    assert (older.path / "Mod/FreeCAD_SheetMetal/COMMIT").read_text() == SHEETMETAL[2]


def test_a_lock_with_another_sha256_and_the_same_packages_gives_a_new_key_and_a_rebuild(world: World) -> None:
    data = world.serve(SHEETMETAL)
    first = world.build(world.environment(data))

    second = world.build(world.environment(data, comment="# locked again\n"))

    assert second.built is True
    assert second.key != first.key


def test_a_pinned_file_renamed_with_equal_bytes_gives_a_new_key_and_a_rebuild(world: World) -> None:
    data = world.serve(SHEETMETAL)
    first = world.build(world.environment(data, files=(world.pinned_file("data.bin"),)))

    second = world.build(world.environment(data, files=(world.pinned_file("renamed.bin"),)))

    assert second.built is True
    assert second.key != first.key
    assert (second.path / "files/renamed.bin").read_bytes() == PINNED


def test_a_failed_addon_is_environment_failed_and_leaves_no_marker_or_folder(world: World) -> None:
    data = world.serve(SHEETMETAL, ASSEMBLY4)
    environment = world.environment(data)
    world.server.serve(ASSEMBLY4, b"not the archive the lock pins")

    with pytest.raises(AddonFailure) as failed:
        world.build(environment)

    assert (failed.value.diagnostic, failed.value.code) == (
        "provider-environment-failed",
        "infra.provider.environment_failed",
    )
    assert failed.value.kind == "freecad.addon_digest_mismatch"
    assert failed.value.commit == ASSEMBLY4[2]
    assert [entry for entry in world.entries() if not entry.endswith(".lock")] == []
    assert list(environments_folder(world.builder.cache).rglob(MARKER_FILE)) == []


def test_a_lock_that_does_not_match_its_sha256_builds_nothing(world: World) -> None:
    data = world.serve(SHEETMETAL)
    environment = replace(world.environment(data), lock_sha256="0" * 64)

    with pytest.raises(EnvironmentBuildFailure) as refused:
        world.build(environment)

    assert refused.value.diagnostic == "provider-environment-failed"
    assert world.server.requests == []
    assert world.entries() == []


def test_a_failed_package_install_is_environment_failed_and_leaves_no_marker(world: World) -> None:
    data = world.serve(SHEETMETAL)
    lock = world.lock(data).replace(world.purepkg.encode(), b"d" * 64)
    environment = replace(world.environment(data), lock=lock, lock_sha256=sha(lock))

    with pytest.raises(EnvironmentBuildFailure) as refused:
        world.build(environment)

    assert refused.value.diagnostic == "provider-environment-failed"
    assert list(environments_folder(world.builder.cache).rglob(MARKER_FILE)) == []
    assert [entry for entry in world.entries() if not entry.endswith(".lock")] == []


@pytest.mark.parametrize("removed", ["user", "Mod/FreeCAD_Assembly4"])
def test_a_ready_environment_without_a_folder_of_its_layout_is_rebuilt_and_never_reused(
    world: World, removed: str
) -> None:
    """A folder whose marker still matches, but that lost ``user/`` or an addon's ``Mod/<addon>``, is refused by
    the builder's cache hit and by the store's lookup, and the next build rebuilds it cold."""
    environment = world.environment(world.serve(SHEETMETAL, ASSEMBLY4))
    first = world.build(environment)
    shutil.rmtree(first.path / removed)
    requests = len(world.server.requests)
    resolved = resolve_freecad_environment(world.builder, environment)

    assert world.builder.found(resolved) is None
    lookup = locate_environment(first.key, (), cache=world.builder.cache, layout=resolved.layout)
    assert lookup.found is None
    assert [refused.reason for refused in lookup.refused] == [f"the environment has no folder {removed}"]

    again = world.build(environment)

    assert (again.key, again.path, again.built) == (first.key, first.path, True)
    assert (again.path / removed).is_dir()
    assert len(world.server.requests) == requests + 2, "both addons fetched again: a cold build"
    assert world.build(environment).built is False


def test_another_glibc_with_the_same_lock_and_cache_misses_and_its_cold_build_refuses_the_newer_wheel(
    world: World, tmp_path: Path
) -> None:
    """The key's platform is the wheel platform the installer targets: a cache built for glibc 2.35 with a lock
    that pins a ``manylinux_2_35`` wheel isn't reused by a FreeCAD on glibc 2.17, whose cold build refuses it."""
    newer = make_wheel(world.wheels, "newcore", "1.0", "cp311-cp311-manylinux_2_35_x86_64")
    environment = world.environment(world.serve(SHEETMETAL), comment=f"newcore==1.0 --hash=sha256:{newer}\n")
    first = world.build(environment)
    older = tmp_path / "glibc-2.17"
    older.mkdir()
    on_older = replace(environment, interpreter=stand_in(older, {**LINUX, "libc": "glibc 2.17"}))

    resolved = resolve_freecad_environment(world.builder, on_older)

    assert resolved.key != first.key
    assert world.builder.found(resolved) is None
    with pytest.raises(LockAbiMismatch) as refused:
        world.build(on_older)
    assert "newcore" in refused.value.message
    assert world.build(environment).built is False, "the glibc 2.35 build stays as it was"


def test_a_candidates_lock_with_no_find_links_builds_from_the_builders_wheelhouse_and_not_without_it(
    world: World,
) -> None:
    """A stamped, installed candidate pins its own wheels by hash with no ``--find-links`` line and no checkout
    wheels: the builder's wheelhouse (``BENCHHAND_WHEELHOUSE``) reaches the FreeCAD installer, and the key is the
    lock's whatever the folder."""
    lock = (
        f"fastcore==1.0 --hash=sha256:{world.fastcore}\npurepkg==2.0 --hash=sha256:{world.purepkg}\n".encode()
    )
    make_wheel(world.wheels, "stray", "1.0", "py3-none-any")
    environment = FreecadEnvironment("fcad", world.interpreter, "1.1.4", lock, sha(lock), (), (), 10.0)
    with pytest.raises(EnvironmentBuildFailure):
        world.build(environment)
    assert world.builder.found(resolve_freecad_environment(world.builder, environment)) is None

    with_house = replace(world.builder, wheelhouse=world.wheels)
    built = build_freecad_environment(with_house, environment)

    assert built.built is True
    assert f"TAG = '{FASTCORE_TAG}'" in (built.path / "site/fastcore/__init__.py").read_text()
    assert "TAG = 'py3-none-any'" in (built.path / "site/purepkg/__init__.py").read_text()
    assert not list(built.path.glob("site/stray*")), "a wheelhouse wheel the lock doesn't pin stays out"
    assert resolve_freecad_environment(world.builder, environment).key == built.key


def test_a_wheelhouse_wheel_of_a_pinned_name_and_version_with_other_bytes_is_refused_and_nothing_is_finished(
    world: World, tmp_path: Path
) -> None:
    """The builder's wheelhouse is one more place to look, not a new pin: a wheel there of purepkg 2.0, for FreeCAD's
    tags, whose bytes aren't the sha256 the lock (with no ``--find-links`` line) pins, is refused, and the build
    leaves no environment and no installed package. The same lock pinning that wheel's own sha256 builds from the same
    wheelhouse, so its digest alone refused it."""
    house = tmp_path / "house"
    house.mkdir()
    other = make_wheel(house, "purepkg", "2.0", "py3-none-any", body="REBUILT = True\n")
    assert other != world.purepkg
    builder = replace(world.builder, wheelhouse=house)

    def lock_of(digest: str) -> FreecadEnvironment:
        lock = f"purepkg==2.0 --hash=sha256:{digest}\n".encode()
        return FreecadEnvironment("fcad", world.interpreter, "1.1.4", lock, sha(lock), (), (), 10.0)

    pinned = lock_of(world.purepkg)
    with pytest.raises(EnvironmentBuildFailure) as refused:
        build_freecad_environment(builder, pinned)
    assert not isinstance(refused.value, LockAbiMismatch)
    assert builder.found(resolve_freecad_environment(builder, pinned)) is None
    envs = environments_folder(builder.cache)
    assert [path.name for path in envs.iterdir() if path.is_dir()] == [], (
        "no partial or finished folder is left"
    )
    assert not list(envs.rglob("purepkg*")), "nothing of it is installed"

    built = build_freecad_environment(builder, lock_of(other))
    assert "REBUILT = True" in (built.path / "site/purepkg/__init__.py").read_text()


def test_two_addons_with_one_mod_folder_are_refused_cold_and_warm(world: World) -> None:
    """Two manifest entries for one addon's commit, one url with a trailing ``/``, name one ``Mod/`` folder and
    one key entry. They are refused before the key is looked up, so a ready environment of that key can't skip the
    check: the cold call and the warm one are both refused, and neither fetches anything."""
    data = world.serve(SHEETMETAL)
    plain = world.environment(data)
    twice = FreecadAddon(url=f"{plain.addons[0].url}/", commit=plain.addons[0].commit)
    colliding = replace(plain, addons=(*plain.addons, twice))

    with pytest.raises(EnvironmentBuildFailure) as cold:
        world.build(colliding)
    assert world.server.requests == []
    world.build(plain)
    requests = list(world.server.requests)
    with pytest.raises(EnvironmentBuildFailure) as warm:
        world.build(colliding)

    for refused in (cold.value, warm.value):
        assert refused.diagnostic == "provider-environment-failed"
        assert "would share the folder Mod/FreeCAD_SheetMetal" in refused.message
    assert world.server.requests == requests


def test_two_concurrent_jobs_with_one_key_get_their_own_folders_and_leave_the_ready_tree_unchanged(
    world: World, tmp_path: Path
) -> None:
    built = world.build(world.environment(world.serve(SHEETMETAL)))
    ready = snapshot(built.path)
    made: dict[str, JobFolders] = {}
    barrier = threading.Barrier(2)

    def job(name: str) -> None:
        folders = job_folders(built.path, tmp_path / name)
        barrier.wait(10)
        for folder in (folders.user, folders.data, folders.temp):
            (folder / "written.txt").write_text(name)
        made[name] = folders

    (tmp_path / "one").mkdir()
    (tmp_path / "two").mkdir()
    threads = [threading.Thread(target=job, args=(name,)) for name in ("one", "two")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    one, two = made["one"], made["two"]
    assert {one.user, one.data, one.temp}.isdisjoint({two.user, two.data, two.temp})
    for name, folders in made.items():
        assert folders.user == tmp_path / name / "user"
        assert [
            (folder / "written.txt").read_text() for folder in (folders.user, folders.data, folders.temp)
        ] == [
            name,
            name,
            name,
        ]
        assert (folders.data / "Mod").readlink() == built.path / "Mod"
        assert (folders.data / "Mod/FreeCAD_SheetMetal/COMMIT").read_text() == SHEETMETAL[2]
        assert folders.variables() == {
            "PYTHONPATH": str(built.path / "site"),
            "FREECAD_USER_HOME": str(tmp_path / name / "user"),
            "FREECAD_USER_DATA": str(tmp_path / name / "data"),
            "FREECAD_USER_TEMP": str(tmp_path / name / "temp"),
        }
    assert snapshot(built.path) == ready


class FoundFreeCAD:
    def __init__(self, interpreter: Path) -> None:
        self.interpreter = interpreter

    def find(self) -> FreeCADInterpreter | FreeCADNotFound:
        return FreeCADInterpreter(self.interpreter, status="supported")


def manifest_of(name: str, kind: str, command: list[str], pinned: PinnedFile | None) -> str:
    lines = [
        f'name = "{name}"',
        'version = "1.0.0"',
        'kinds = ["solver"]',
        f"command = {command!r}".replace("'", '"'),
    ]
    lines += ["", "[protocol]", "min = 1", "max = 1", "", "[[hooks]]", 'kind = "solver"', 'id = "solve"', ""]
    lines += ["[environment]", f'kind = "{kind}"', ""]
    if pinned is not None:
        lines += ["[[environment.files]]", f'name = "{pinned.name}"', f'url = "{pinned.url}"']
        lines += [f'sha256 = "{pinned.sha256}"', ""]
    lines += ["[needs]", "freecad = false", "chromium = false", "network = false", ""]
    return "\n".join(lines)


def test_a_failed_addon_gives_unknown_hooks_for_that_provider_while_another_still_answers(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = world.serve(SHEETMETAL)
    environment = world.environment(data)
    world.server.serve(SHEETMETAL, b"not the archive the lock pins")
    user, project = tmp_path / "user", tmp_path / "project"
    provider = FIXTURES / "built_provider.py"
    for name, kind, command, pinned in (
        ("fcad", "freecad", ["freecadcmd", str(provider), "json"], world.pinned_file("data.bin")),
        ("other", "system", [sys.executable, str(provider), "json"], None),
    ):
        (user / name).mkdir(parents=True)
        (user / name / MANIFEST_FILE).write_text(manifest_of(name, kind, command, pinned))
    project.mkdir()
    listed = ", ".join(f'"{name}/{MANIFEST_FILE}"' for name in ("fcad", "other"))
    (user / "benchhand.toml").write_text(f"[providers]\nmanifests = [{listed}]\n")
    paths = ConfigPaths(
        user_file=user / "benchhand.toml", project_file=project / "benchhand.toml", home=tmp_path
    )
    (tmp_path / "builtin").mkdir()
    host = ProviderHost(
        load_config(paths),
        project_root=project,
        builtin_root=tmp_path / "builtin",
        roots=[],
        freecad=FoundFreeCAD(world.interpreter),
        builder=world.builder,
        input_roots=InputRoots(project=project, user_config=user, package=(tmp_path / "builtin",)),
    )

    def resolve(request: BuildRequest) -> ResolvedBuild:
        from benchhand_core.freecad.environment import resolve_freecad_environment  # noqa: PLC0415

        return resolve_freecad_environment(world.builder, replace(environment, files=request.files))

    monkeypatch.setattr(world.builder, "resolve_files_only", resolve)
    (project / "out").mkdir()
    params = {"projectRoot": str(project), "outDir": str(project / "out"), "input": {}}
    try:
        failed = call_lease(host, "fcad").call("solver/solve", params).result(60)
        answered = call_lease(host, "other").call("solver/solve", params).result(60)
    finally:
        host.close()

    assert failed.coverage == "unknown"
    assert failed.failure is not None
    assert (failed.failure.diagnostic, failed.failure.code) == (
        "provider-environment-failed",
        "infra.provider.environment_failed",
    )
    assert answered.coverage == "pass"
    assert list(environments_folder(world.builder.cache).rglob(MARKER_FILE)) == []
    assert path_of(SHEETMETAL) in world.server.requests
