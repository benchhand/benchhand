# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A project of its own builds the bytes PyPI holds for its version (tools/release/release_gate/published.py,
docs/release/candidates.md, "PyPI").

PyPI is a local server that answers from `tests/fixtures/pypi-json/`, files in the shape of its JSON API: the
live index is never asked. The build is a stand-in that writes the same wheel and sdist bytes as `_pypi_tree`
gives, which the fixtures' sha256 were taken from, so no test runs `uv build`.
"""

from __future__ import annotations

import http.server
import threading
import tomllib
from collections.abc import Iterator
from pathlib import Path

import pytest
from _pypi_tree import project_files, write_tree
from release_gate import cli, published, pypi

FIXTURES = Path(__file__).parent / "fixtures" / "pypi-json"
OWN_FOLDERS = [
    "providers/dynamics-mujoco",
    "providers/sheet-flatmat",
    "providers/solver-calculix",
    "providers/topopt-scikit",
]


class Server:
    def __init__(self, server: http.server.ThreadingHTTPServer) -> None:
        self.server = server
        self.status = 200

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}/pypi"

    def answer(self, path: str) -> tuple[int, bytes]:
        if self.status != 200:
            return self.status, b"{}"
        _, _, project, version, _ = path.split("/")
        fixture = FIXTURES / f"{project}-{version}.json"
        return (200, fixture.read_bytes()) if fixture.is_file() else (404, b"{}")


@pytest.fixture
def index(socket_enabled: None) -> Iterator[Server]:
    holder: list[Server] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            status, body = holder[0].answer(self.path)
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            return None

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    holder.append(Server(server))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield holder[0]
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    root = write_tree(tmp_path / "src")
    celcheck = root / "tools" / "celcheck" / "pyproject.toml"  # build-only on the real tree
    celcheck.write_text(
        celcheck.read_text(encoding="utf-8") + '[tool.benchhand.release]\nbuild-only = "until Phase 7"\n',
        encoding="utf-8",
    )
    return root


class Builds:
    """A stand-in for `uv build`: writes the wheel and the sdist of the project in the folder, at the version its
    pyproject.toml gives, and notes the folder."""

    def __init__(self) -> None:
        self.folders: list[str] = []

    def __call__(self, folder: Path, out: Path) -> None:
        document = tomllib.loads((folder / "pyproject.toml").read_text(encoding="utf-8"))
        name, version = document["project"]["name"], document["project"]["version"]
        self.folders.append(folder.relative_to(folder.parents[1]).as_posix())
        for path, data in project_files(name, version).items():
            (out / path.rsplit("/", 1)[1]).write_bytes(data)


def bump(tree: Path, folder: str, old: str, new: str) -> None:
    pyproject = tree / folder / "pyproject.toml"
    pyproject.write_text(pyproject.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")


def test_a_project_whose_built_files_differ_from_the_ones_pypi_holds_is_named_with_the_bump_it_needs(
    tree: Path, index: Server
) -> None:
    checked, problems = published.check(tree, pypi.json_api(index.url), Builds())
    assert checked == 4
    assert problems == [
        "benchhand-flatmat 1.1.0: PyPI holds benchhand_flatmat-1.1.0.tar.gz with sha256 "
        + "b" * 64
        + ", and this build's is b6942884907fa051b6946c280b9b6da25c8d924497f19321a79f8d29f77fae88. "
        "PyPI holds that version: raise the version in providers/sheet-flatmat/pyproject.toml, for example to 1.1.1",
        "benchhand-topopt-scikit 1.0.0: PyPI holds benchhand_topopt_scikit-1.0.0-py3-none-any.whl with sha256 "
        + "a" * 64
        + ", and this build's is 6c04d5539fb64c222b06889ae621c9ee54ca70359e2295739654d5dc5c1938b6. "
        "PyPI holds that version: raise the version in providers/topopt-scikit/pyproject.toml, for example to 1.0.1",
    ]


def test_a_project_that_builds_the_bytes_pypi_holds_and_one_pypi_lacks_pass(
    tree: Path, index: Server
) -> None:
    # solver-calculix 0.1.0 is on PyPI with the built bytes; dynamics-mujoco 1.0.0 isn't on PyPI at all.
    _, problems = published.check(tree, pypi.json_api(index.url), Builds())
    assert [problem.split(" ")[0] for problem in problems] == ["benchhand-flatmat", "benchhand-topopt-scikit"]


def test_a_bumped_version_has_nothing_on_pypi_to_conflict_with(tree: Path, index: Server) -> None:
    bump(tree, "providers/sheet-flatmat", "1.1.0", "1.1.1")
    bump(tree, "providers/topopt-scikit", "1.0.0", "1.0.1")
    assert published.check(tree, pypi.json_api(index.url), Builds()) == (4, [])


def test_only_the_projects_built_from_a_folder_of_their_own_are_built(tree: Path, index: Server) -> None:
    builds = Builds()
    published.check(tree, pypi.json_api(index.url), builds)
    assert sorted(builds.folders) == OWN_FOLDERS  # no workspace member, and not the build-only celcheck


def test_a_build_without_its_wheel_is_a_problem(tree: Path, index: Server) -> None:
    def only_the_sdist(folder: Path, out: Path) -> None:
        Builds()(folder, out)
        next(out.glob("*.whl")).unlink()

    problems = published.check(tree, pypi.json_api(index.url), only_the_sdist)[1]
    assert "expected one sdist and one wheel, built ['sdist']" in problems[0]


def test_a_build_of_another_project_or_version_is_a_problem(tree: Path, index: Server) -> None:
    def wrong_version(folder: Path, out: Path) -> None:
        for path, data in project_files("benchhand-flatmat", "9.9.9").items():
            (out / path.rsplit("/", 1)[1]).write_bytes(data)

    problems = published.check(tree, pypi.json_api(index.url), wrong_version)[1]
    assert len(problems) == 4
    assert "benchhand_flatmat-9.9.9.tar.gz is of benchhand-flatmat 9.9.9" in problems[0]


def test_pypi_that_cannot_be_asked_is_never_a_pass(tree: Path, index: Server) -> None:
    index.status = 503
    with pytest.raises(RuntimeError, match="HTTP 503"):
        published.check(tree, pypi.json_api(index.url), Builds())
    assert cli.main(["check-published", "--root", str(tree), "--index", index.url]) == 1


def test_a_failed_build_is_never_a_pass(tree: Path, index: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(folder: Path, out: Path) -> None:
        raise RuntimeError(f"{folder}: uv build failed (2): boom")

    monkeypatch.setattr(published, "build_project", broken)
    assert cli.main(["check-published", "--root", str(tree), "--index", index.url]) == 1


def test_the_command_exits_1_for_a_changed_provider_and_0_once_it_is_bumped(
    tree: Path, index: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(published, "build_project", Builds())
    arguments = ["check-published", "--root", str(tree), "--index", index.url]
    assert cli.main(arguments) == 1
    bump(tree, "providers/sheet-flatmat", "1.1.0", "1.1.1")
    bump(tree, "providers/topopt-scikit", "1.0.0", "1.0.1")
    assert cli.main(arguments) == 0


def test_the_real_build_needs_uv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(RuntimeError, match="uv is not on PATH"):
        published.build_project(tmp_path, tmp_path)


@pytest.mark.parametrize(
    ("version", "after"),
    [("1.1.0", "1.1.1"), ("0.1.9", "0.1.10"), ("2", "3"), ("1.0.0rc1", None), ("", None)],
)
def test_the_suggested_bump_raises_the_last_number(version: str, after: str | None) -> None:
    assert published.next_version(version) == after
