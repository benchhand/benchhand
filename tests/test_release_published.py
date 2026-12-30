# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A project of its own builds the bytes PyPI holds for its version (tools/release/release_gate/published.py,
docs/release/candidates.md, "PyPI").

PyPI is a local server that answers from `tests/fixtures/pypi-json/`, files in the shape of its JSON API: the
live index is never asked. The production command asks only the canonical endpoint (`pypi.JSON_API`); a test points
the command at the server by patching that constant. The build is a stand-in that writes the same wheel and sdist
bytes as `_pypi_tree` gives at the fixed epoch, which the fixtures' sha256 were taken from; one test runs the real
`uv build` (marked `wheel`).
"""

from __future__ import annotations

import http.server
import json
import os
import shutil
import subprocess
import threading
import tomllib
from collections.abc import Iterator
from pathlib import Path

import pytest
from _pypi_tree import CELCHECK_TAGS, project_files, put, tagged_files, write_tree
from release_gate import cli, gate, published, pypi

FIXTURES = Path(__file__).parent / "fixtures" / "pypi-json"
EPOCH = int(published.SOURCE_DATE_EPOCH)
OTHER_EPOCH = EPOCH + 86400
NOT_FOUND = b'{"message": "Not Found"}'
OWN_FOLDERS = [
    "providers/dynamics-mujoco",
    "providers/flatmat",
    "providers/solver-calculix",
    "providers/topopt-scikit",
]


class Server:
    def __init__(self, server: http.server.ThreadingHTTPServer) -> None:
        self.server = server
        self.status = 200
        self.routes: dict[str, tuple[int, bytes]] = {}

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}/pypi"

    def answer(self, path: str) -> tuple[int, bytes]:
        """PyPI's routes under `/pypi`: a project's and a version's JSON. A project or version it lacks is its JSON
        "Not Found"; any other route is a web server's HTML 404."""
        if path in self.routes:
            return self.routes[path]
        if self.status != 200:
            return self.status, b"{}"
        parts = path.split("/")  # "", "pypi", project, [version], "json"
        if parts[:2] != ["", "pypi"] or parts[-1] != "json" or len(parts) not in (4, 5):
            return 404, b"<html>Not Found</html>"
        project = parts[2]
        if len(parts) == 4:
            held = any(FIXTURES.glob(f"{project}-*.json"))
            return (200, json.dumps({"info": {"name": project}}).encode()) if held else (404, NOT_FOUND)
        fixture = FIXTURES / f"{project}-{parts[3]}.json"
        return (200, fixture.read_bytes()) if fixture.is_file() else (404, NOT_FOUND)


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
    celcheck = (
        root / "tools" / "celcheck" / "pyproject.toml"
    )  # build-only here; the per-platform tests release it
    celcheck.write_text(
        celcheck.read_text(encoding="utf-8") + '[tool.benchhand.release]\nbuild-only = "until Phase 7"\n',
        encoding="utf-8",
    )
    return root


def write_build(folder: Path, out: Path, epoch: int) -> None:
    """The wheel and sdist of the project in `folder`, at the version its pyproject.toml gives, stamped `epoch`."""
    document = tomllib.loads((folder / "pyproject.toml").read_text(encoding="utf-8"))
    name, version = document["project"]["name"], document["project"]["version"]
    for path, data in project_files(name, version, epoch=epoch).items():
        (out / path.rsplit("/", 1)[1]).write_bytes(data)


class Builds:
    """A stand-in for `published.build_project`: writes the build of the project in the folder at the fixed epoch, and
    notes the folder."""

    def __init__(self) -> None:
        self.folders: list[str] = []

    def __call__(self, folder: Path, out: Path) -> None:
        self.folders.append(folder.relative_to(folder.parents[1]).as_posix())
        write_build(folder, out, EPOCH)


class FakeUv:
    """A stand-in for the process `build_project` starts: `mise exec -- uv build <folder> --out-dir <out>` writes
    what hatchling would, whose files carry the SOURCE_DATE_EPOCH of the environment it runs in. It notes each run."""

    def __init__(self) -> None:
        self.runs: list[tuple[list[str], dict[str, str], object]] = []

    def __call__(
        self, command: list[str], *, env: dict[str, str], cwd: object, **_: object
    ) -> subprocess.CompletedProcess[str]:
        self.runs.append((command, env, cwd))
        write_build(
            Path(command[command.index("build") + 1]), Path(command[-1]), int(env["SOURCE_DATE_EPOCH"])
        )
        return subprocess.CompletedProcess(command, 0, "", "")


@pytest.fixture
def uv(monkeypatch: pytest.MonkeyPatch) -> FakeUv:
    fake = FakeUv()
    monkeypatch.setattr(published.shutil, "which", lambda name: f"/pinned/{name}")
    monkeypatch.setattr(published.subprocess, "run", fake)
    return fake


@pytest.fixture
def canonical(index: Server, monkeypatch: pytest.MonkeyPatch) -> Server:
    """The test-only seam: the canonical endpoint of the command is the local server."""
    monkeypatch.setattr(pypi, "JSON_API", index.url)
    return index


def bump(tree: Path, folder: str, old: str, new: str) -> None:
    pyproject = tree / folder / "pyproject.toml"
    pyproject.write_text(pyproject.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")


def test_a_project_whose_built_files_differ_from_the_ones_pypi_holds_is_named_with_the_bump_it_needs(
    tree: Path, index: Server
) -> None:
    checked, problems = published.check(tree, pypi.json_api(index.url), Builds())
    assert checked == 4
    assert [problem.split(" ")[0] for problem in problems] == ["benchhand-flatmat", "benchhand-topopt-scikit"]
    assert "PyPI holds benchhand_flatmat-1.1.0.tar.gz with sha256 " + "b" * 64 in problems[0]
    assert problems[0].endswith(
        "PyPI holds that version: raise the version in providers/flatmat/pyproject.toml, for example to 1.1.1"
    )
    assert "PyPI holds benchhand_topopt_scikit-1.0.0-py3-none-any.whl with sha256 " + "a" * 64 in problems[1]
    assert problems[1].endswith(
        "PyPI holds that version: raise the version in providers/topopt-scikit/pyproject.toml, for example to 1.0.1"
    )


def test_a_project_that_builds_the_bytes_pypi_holds_and_one_pypi_lacks_pass(
    tree: Path, index: Server
) -> None:
    # solver-calculix 0.1.0 is on PyPI with the built bytes; dynamics-mujoco 1.0.0 isn't on PyPI at all, and its
    # project has no release, which PyPI answers with its "Not Found" for the project route too.
    _, problems = published.check(tree, pypi.json_api(index.url), Builds())
    assert all("solver-calculix" not in problem and "dynamics-mujoco" not in problem for problem in problems)


def test_a_bumped_version_has_nothing_on_pypi_to_conflict_with(tree: Path, index: Server) -> None:
    bump(tree, "providers/flatmat", "1.1.0", "1.1.1")
    bump(tree, "providers/topopt-scikit", "1.0.0", "1.0.1")
    assert published.check(tree, pypi.json_api(index.url), Builds()) == (4, [])


def test_only_the_projects_built_from_a_folder_of_their_own_are_built(tree: Path, index: Server) -> None:
    builds = Builds()
    published.check(tree, pypi.json_api(index.url), builds)
    assert sorted(builds.folders) == OWN_FOLDERS  # no workspace member, and not the build-only celcheck


def test_a_relative_root_builds_the_folder_of_that_root_whatever_cwd_the_builder_uses(
    tree: Path, index: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The real builder runs uv with cwd=gate.REPO_ROOT, so a folder handed over relative to --root . would resolve
    # in the checkout holding the tool, not the one checked (GPT delta review of #1540 fix1).
    seen: list[Path] = []

    def build(folder: Path, out: Path) -> None:
        seen.append(folder)
        write_build(folder, out, EPOCH)

    monkeypatch.chdir(tree)
    published.check(Path("."), pypi.json_api(index.url), build)
    assert seen
    assert all(folder.is_absolute() and folder.is_relative_to(tree.resolve()) for folder in seen)


def test_a_build_without_its_wheel_is_a_problem_of_the_build_not_of_pypi(tree: Path, index: Server) -> None:
    def only_the_sdist(folder: Path, out: Path) -> None:
        Builds()(folder, out)
        next(out.glob("*.whl")).unlink()

    problems = published.check(tree, pypi.json_api(index.url), only_the_sdist)[1]
    assert "expected one sdist and one wheel, built ['sdist']" in problems[0]
    assert all("PyPI holds that version" not in problem for problem in problems)


def test_a_build_of_another_project_or_version_is_a_problem_of_the_build_not_of_pypi(
    tree: Path, index: Server
) -> None:
    def wrong_version(folder: Path, out: Path) -> None:
        for path, data in project_files("benchhand-flatmat", "9.9.9").items():
            (out / path.rsplit("/", 1)[1]).write_bytes(data)

    problems = published.check(tree, pypi.json_api(index.url), wrong_version)[1]
    assert len(problems) == 4
    assert "benchhand_flatmat-9.9.9.tar.gz is of benchhand-flatmat 9.9.9" in problems[0]
    assert all("PyPI holds that version" not in problem for problem in problems)
    assert all("the build is not the project at its version" in problem for problem in problems)


# --- the build inputs: what a tag build uses ---


def test_the_own_providers_of_the_repository_pin_their_build_backend() -> None:
    own = [source for source in pypi.inventory(gate.REPO_ROOT) if source.kind == pypi.OWN]
    assert own
    for source in own:
        assert published._unpinned_requires(gate.REPO_ROOT / source.folder) == [], source.project  # noqa: SLF001
    pinned = {
        tomllib.loads((gate.REPO_ROOT / source.folder / "pyproject.toml").read_text(encoding="utf-8"))[
            "build-system"
        ]["requires"][0]
        for source in own
    }
    assert len(pinned) == 1  # one backend version for every provider, so a preflight and a tag build agree


@pytest.mark.parametrize(
    "requires", ['"hatchling>=1.27"', '"hatchling"', '"hatchling==1.*"', '"hatchling<2"']
)
def test_a_project_whose_build_backend_is_open_is_a_problem_and_is_not_built(
    tree: Path, index: Server, requires: str
) -> None:
    bump(tree, "providers/flatmat", '"hatchling==1.33.0"', requires)
    builds = Builds()
    problems = published.check(tree, pypi.json_api(index.url), builds)[1]
    assert "providers/flatmat" not in builds.folders
    assert "not one exact version" in next(problem for problem in problems if "flatmat" in problem)


def test_a_project_with_no_build_system_is_a_problem(tree: Path, index: Server) -> None:
    pyproject = tree / "providers/solver-calculix/pyproject.toml"
    pyproject.write_text(pyproject.read_text(encoding="utf-8").split("[build-system]")[0], encoding="utf-8")
    problems = published.check(tree, pypi.json_api(index.url), Builds())[1]
    assert any(
        "solver-calculix" in problem and "no [build-system] requires" in problem for problem in problems
    )


def test_the_build_runs_the_uv_that_mise_pins_with_the_fixed_epoch_whatever_the_environment_says(
    tree: Path, uv: FakeUv, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1")
    folder = tree / "providers/flatmat"
    published.build_project(folder, tmp_path)
    [(command, env, cwd)] = uv.runs
    assert command == ["/pinned/mise", "exec", "--", "uv", "build", str(folder), "--out-dir", str(tmp_path)]
    assert env["SOURCE_DATE_EPOCH"] == published.SOURCE_DATE_EPOCH == "1580601600"
    assert cwd == gate.REPO_ROOT  # where mise.toml pins uv


@pytest.mark.parametrize("epoch", [EPOCH, OTHER_EPOCH])
def test_the_preflight_passes_exactly_when_the_tag_build_passes_pypi_plan(
    tree: Path, index: Server, uv: FakeUv, monkeypatch: pytest.MonkeyPatch, epoch: int
) -> None:
    """The review's case: PyPI holds the build made at the fixed epoch. A tag build that sets another epoch writes other
    bytes, which pypi-plan refuses; a preflight that doesn't build the same bytes would pass anyway."""
    fetch = pypi.json_api(index.url)
    source = next(s for s in pypi.inventory(tree) if s.project == "benchhand-solver-calculix")
    tag_dist = tree / "tag-dist"
    tag_dist.mkdir()
    write_build(tree / source.folder, tag_dist, epoch)
    plan_ok = not pypi.plan(tag_dist, fetch).problems
    monkeypatch.setattr(
        published, "SOURCE_DATE_EPOCH", str(epoch)
    )  # the release build sets what the preflight does
    assert (published.check_project(source, tree, fetch, published.build_project) is None) == plan_ok
    assert plan_ok == (epoch == EPOCH)


def test_two_builds_with_different_epochs_do_not_both_match_the_fixture(tree: Path, index: Server) -> None:
    fetch = pypi.json_api(index.url)
    source = next(s for s in pypi.inventory(tree) if s.project == "benchhand-solver-calculix")

    def at(epoch: int) -> str | None:
        return published.check_project(
            source, tree, fetch, lambda folder, out: write_build(folder, out, epoch)
        )

    assert at(EPOCH) is None
    assert at(OTHER_EPOCH) is not None


def test_the_preflight_with_the_fixed_epoch_matches_the_fixture_through_the_real_build_function(
    tree: Path, index: Server, uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SOURCE_DATE_EPOCH", str(OTHER_EPOCH))
    problems = published.check(tree, pypi.json_api(index.url), published.build_project)[1]
    assert [problem.split(" ")[0] for problem in problems] == ["benchhand-flatmat", "benchhand-topopt-scikit"]
    assert {env["SOURCE_DATE_EPOCH"] for _, env, _ in uv.runs} == {published.SOURCE_DATE_EPOCH}


def test_a_project_of_wheel_platforms_builds_its_sdist_then_one_wheel_per_platform_as_the_tag_build_does(
    tree: Path, uv: FakeUv, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # bhn-qffyw: release.yml's build runs the same uv builds for benchhand-celcheck, so a rebuild here compares every
    # wheel PyPI holds, not only the building host's.
    monkeypatch.setenv(pypi.WHEEL_PLATFORM_ENV, "linux-x86_64")  # an inherited value never picks the sdist's
    folder = tree / "tools/celcheck"
    published.build_project(folder, tmp_path)
    head = ["/pinned/mise", "exec", "--", "uv", "build", str(folder)]
    platforms = pypi.WHEEL_PLATFORMS["benchhand-celcheck"]
    assert [command for command, _, _ in uv.runs] == [
        [*head, flag, "--out-dir", str(tmp_path)] for flag in ["--sdist", *["--wheel"] * len(platforms)]
    ]
    assert [env.get(pypi.WHEEL_PLATFORM_ENV) for _, env, _ in uv.runs] == [None, *platforms]
    assert {env["SOURCE_DATE_EPOCH"] for _, env, _ in uv.runs} == {published.SOURCE_DATE_EPOCH}


def test_a_build_of_a_wheel_platforms_project_needs_a_wheel_per_platform(tree: Path, index: Server) -> None:
    pyproject = tree / "tools/celcheck/pyproject.toml"
    pyproject.write_text(
        pyproject.read_text(encoding="utf-8").split("[tool.benchhand.release]")[0], encoding="utf-8"
    )
    source = next(s for s in pypi.inventory(tree) if s.project == "benchhand-celcheck")
    assert source.kind == pypi.OWN

    def one_wheel_short(folder: Path, out: Path) -> None:
        write_build(folder, out, EPOCH)
        next(out.glob("*.whl")).unlink()

    problem = published.check_project(source, tree, pypi.json_api(index.url), one_wheel_short)
    assert problem is not None
    assert (
        "expected one sdist and one wheel for each of linux-x86_64, linux-aarch64, macosx-13.0-arm64"
        in problem
    )


def test_a_missing_mise_is_never_a_pass_and_the_uv_on_path_is_not_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other_uv = tmp_path / "uv"
    other_uv.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    other_uv.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(RuntimeError, match="mise is not on PATH"):
        published.build_project(tmp_path, tmp_path)


@pytest.mark.wheel
@pytest.mark.skipif(shutil.which("mise") is None, reason="needs mise and its uv")
def test_the_real_build_writes_other_bytes_for_another_epoch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What the fixed epoch is for: hatchling stamps its files with SOURCE_DATE_EPOCH, and the same inputs and epoch
    give the same bytes."""
    project = tmp_path / "demo"
    (project / "src" / "demo").mkdir(parents=True)
    (project / "src" / "demo" / "__init__.py").write_text("X = 1\n", encoding="utf-8")
    (project / "pyproject.toml").write_text(
        '[project]\nname = "demo"\nversion = "1.0.0"\n\n'
        '[build-system]\nrequires = ["hatchling==1.33.0"]\nbuild-backend = "hatchling.build"\n'
        '\n[tool.hatch.build.targets.wheel]\npackages = ["src/demo"]\n',
        encoding="utf-8",
    )

    def built(epoch: str, name: str) -> dict[str, bytes]:
        monkeypatch.setattr(published, "SOURCE_DATE_EPOCH", epoch)
        out = tmp_path / name
        out.mkdir()
        published.build_project(project, out)
        return {path.name: path.read_bytes() for path in out.iterdir()}

    fixed = built(published.SOURCE_DATE_EPOCH, "a")
    assert built(published.SOURCE_DATE_EPOCH, "b") == fixed
    assert built(str(OTHER_EPOCH), "c") != fixed
    assert os.environ.get("SOURCE_DATE_EPOCH") != str(OTHER_EPOCH)


# --- PyPI that can't be asked, and a wrong endpoint ---


def test_pypi_that_cannot_be_asked_is_never_a_pass(
    tree: Path, canonical: Server, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    canonical.status = 503
    with pytest.raises(RuntimeError, match="HTTP 503"):
        published.check(tree, pypi.json_api(), Builds())
    monkeypatch.setattr(published, "build_project", Builds())
    assert cli.main(["check-published", "--root", str(tree)]) == 1
    assert "HTTP 503" in capsys.readouterr().err


def test_a_failed_build_is_never_a_pass(
    tree: Path, canonical: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(folder: Path, out: Path) -> None:
        raise RuntimeError(f"{folder}: uv build failed (2): boom")

    monkeypatch.setattr(published, "build_project", broken)
    assert cli.main(["check-published", "--root", str(tree)]) == 1


def test_the_command_exits_1_for_a_changed_provider_and_0_once_it_is_bumped(
    tree: Path, canonical: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(published, "build_project", Builds())
    arguments = ["check-published", "--root", str(tree)]
    assert cli.main(arguments) == 1
    bump(tree, "providers/flatmat", "1.1.0", "1.1.1")
    bump(tree, "providers/topopt-scikit", "1.0.0", "1.0.1")
    assert cli.main(arguments) == 0


def test_the_command_takes_no_endpoint_option(tree: Path, index: Server) -> None:
    with pytest.raises(SystemExit):
        cli.main(["check-published", "--root", str(tree), "--index", index.url])


def test_the_production_endpoint_is_the_canonical_pypi_one() -> None:
    assert pypi.JSON_API == "https://pypi.org/pypi"
    assert pypi.json_api.__defaults__ == (
        None,
    )  # no base given: the canonical one, read when the call is made


def test_a_wrong_endpoint_that_answers_404_everywhere_never_reads_as_nothing_published(
    tree: Path, index: Server, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every project is bumped, so the right endpoint finds nothing to conflict with and exits 0. The same server under
    a mistyped prefix answers 404 to each route, which must fail."""
    monkeypatch.setattr(published, "build_project", Builds())
    bump(tree, "providers/flatmat", "1.1.0", "1.1.1")
    bump(tree, "providers/topopt-scikit", "1.0.0", "1.0.1")
    arguments = ["check-published", "--root", str(tree)]
    monkeypatch.setattr(pypi, "JSON_API", index.url)
    assert cli.main(arguments) == 0
    # Unbumped, the right endpoint holds a conflicting file: a wrong one must not hide it behind a 404.
    bump(tree, "providers/solver-calculix", "0.1.0", "0.1.1")
    monkeypatch.setattr(pypi, "JSON_API", index.url.replace("/pypi", "/pyp"))
    capsys.readouterr()
    assert cli.main(arguments) == 1
    assert "is not PyPI's answer for a missing version" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("version_route", "project_route"),
    [
        ((404, b"<html></html>"), (404, NOT_FOUND)),  # a web server's 404, not PyPI's
        ((404, b"{}"), (200, b'{"info": {}}')),  # a JSON 404 that isn't PyPI's message
        ((404, NOT_FOUND), (404, b"<html></html>")),  # the version route is PyPI's, the project route isn't
        ((404, NOT_FOUND), (200, b"<html></html>")),  # a project route that answers 200 and isn't PyPI's
        ((404, NOT_FOUND), (500, b"{}")),
    ],
)
def test_a_404_for_the_version_is_nothing_published_only_when_the_project_route_answers_as_pypi(
    version_route: tuple[int, bytes], project_route: tuple[int, bytes], index: Server
) -> None:
    index.routes = {
        "/pypi/benchhand-sdk/1.0.0/json": version_route,
        "/pypi/benchhand-sdk/json": project_route,
    }
    with pytest.raises(RuntimeError, match=r"HTTP (404|500)"):
        pypi.json_api(index.url)("benchhand-sdk", "1.0.0")


def test_pypis_own_404s_for_a_version_of_a_project_that_exists_or_has_no_release_are_nothing_published(
    index: Server,
) -> None:
    fetch = pypi.json_api(index.url)
    assert fetch("benchhand-flatmat", "0.0.1") is None  # the project answers 200
    assert (
        fetch("benchhand-dynamics-mujoco", "1.0.0") is None
    )  # the project has no release: PyPI's "Not Found"


@pytest.mark.parametrize(
    ("version", "after"),
    [("1.1.0", "1.1.1"), ("0.1.9", "0.1.10"), ("2", "3"), ("1.0.0rc1", None), ("", None)],
)
def test_the_suggested_bump_raises_the_last_number(version: str, after: str | None) -> None:
    assert published.next_version(version) == after


@pytest.mark.parametrize(
    "tails",
    [
        [CELCHECK_TAGS[0], CELCHECK_TAGS[1], f"1-{CELCHECK_TAGS[0]}"],
        [*CELCHECK_TAGS, f"1-{CELCHECK_TAGS[0]}"],
    ],
    ids=["substituted", "extra"],
)
def test_a_celcheck_build_needs_exactly_one_wheel_per_platform_before_pypi_is_asked(
    tails: list[str], tree: Path, index: Server
) -> None:
    pyproject = tree / "tools/celcheck/pyproject.toml"
    pyproject.write_text(
        pyproject.read_text(encoding="utf-8").split("[tool.benchhand.release]")[0], encoding="utf-8"
    )
    source = next(s for s in pypi.inventory(tree) if s.project == "benchhand-celcheck")

    def build(folder: Path, out: Path) -> None:
        del folder
        put(out, tagged_files("benchhand-celcheck", source.version or "", tails, folder="."))

    problem = published.check_project(source, tree, pypi.json_api(index.url), build)
    assert problem is not None
    assert "the build is not the project at its version" in problem
