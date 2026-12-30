# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The PyPI inventory and what PyPI already holds (tools/release/release_gate/pypi.py, docs/release/candidates.md)."""

from __future__ import annotations

import hashlib
import http.server
import json
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from _pypi_tree import (
    CELCHECK_TAGS,
    OWN_VERSIONS,
    WORKSPACE,
    project_files,
    put,
    release_files,
    tagged_files,
    write_tree,
)
from release_gate import cli, pypi
from release_gate.dist import check_dist, workspace_packages

ROOT = Path(__file__).resolve().parents[1]
VERSION = "0.3.0"
UNRESERVED = "benchhand-gizmo"  # no PyPI project of benchhand has this name


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    return write_tree(tmp_path / "src")


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    put(tmp_path, release_files(VERSION))
    return tmp_path / "dist"


# --- the inventory ---


def test_the_inventory_lists_the_twelve_reserved_projects_and_each_workspace_member_from_its_folder() -> None:
    sources = {source.project: source for source in pypi.inventory(ROOT)}
    assert set(sources) == {*WORKSPACE, *OWN_VERSIONS}
    for name, pyproject in workspace_packages(ROOT).items():
        assert sources[name].kind == pypi.WORKSPACE, name
        assert ROOT / sources[name].folder == pyproject.parent, name


def test_the_inventory_says_where_each_package_comes_from(tree: Path) -> None:
    (tree / "providers/flatmat/pyproject.toml").write_text(
        '[project]\nname = "benchhand-sheet"\nversion = "1.0.0"\n', encoding="utf-8"
    )
    (tree / "tools/celcheck/pyproject.toml").unlink()
    sources = {source.project: source for source in pypi.inventory(tree)}
    assert {name for name, source in sources.items() if source.kind == pypi.WORKSPACE} == set(WORKSPACE)
    assert sources["benchhand-solver-calculix"] == pypi.Source(
        "benchhand-solver-calculix", pypi.OWN, Path("providers/solver-calculix"), "0.1.0"
    )
    assert sources["benchhand-flatmat"].kind == pypi.NONE
    assert "names benchhand-sheet, not benchhand-flatmat" in sources["benchhand-flatmat"].why
    assert sources["benchhand-celcheck"].why == "tools/celcheck/pyproject.toml doesn't exist"


def test_the_celcheck_project_on_this_tree_is_released_with_a_wheel_per_linux_and_apple_silicon_platform() -> (
    None
):
    # bhn-qffyw: every release builds and publishes benchhand-celcheck, one wheel per platform benchhand supports.
    [celcheck] = [source for source in pypi.inventory(ROOT) if source.project == "benchhand-celcheck"]
    assert celcheck.kind == pypi.OWN
    assert celcheck.folder == Path("tools/celcheck")
    # Linux and macOS only, and macOS on Apple silicon only (the owner's rule); the hook tests hold each tag.
    assert list(pypi.WHEEL_PLATFORMS) == ["benchhand-celcheck"]
    platforms = pypi.WHEEL_PLATFORMS["benchhand-celcheck"]
    assert platforms
    assert all(platform.startswith(("linux-", "macosx-")) for platform in platforms)
    assert all(platform.endswith("-arm64") for platform in platforms if platform.startswith("macosx-"))


def test_the_wheel_platforms_command_prints_each_platform_of_a_project_and_none_of_another(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["wheel-platforms", "benchhand-celcheck"]) == 0
    assert capsys.readouterr().out.split() == list(pypi.WHEEL_PLATFORMS["benchhand-celcheck"])
    assert cli.main(["wheel-platforms", "benchhand-flatmat"]) == 0
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(
    ("marker", "why"),
    [('"until Phase 7"', "until Phase 7"), ("true", "tool.benchhand.release.build-only is set")],
)
def test_a_build_only_project_is_never_released_and_a_complete_check_still_needs_it(
    marker: str, why: str, tmp_path: Path, tree: Path
) -> None:
    pyproject = tree / "tools/celcheck/pyproject.toml"
    pyproject.write_text(
        pyproject.read_text(encoding="utf-8") + f"\n[tool.benchhand.release]\nbuild-only = {marker}\n",
        encoding="utf-8",
    )
    sources = {source.project: source for source in pypi.inventory(tree)}
    assert sources["benchhand-celcheck"] == pypi.Source(
        "benchhand-celcheck", pypi.BUILD_ONLY, Path("tools/celcheck"), OWN_VERSIONS["benchhand-celcheck"], why
    )
    put(tmp_path, release_files(VERSION, without="benchhand-celcheck"))
    assert pypi.check_pypi(tmp_path / "dist", VERSION, tree) == []
    assert pypi.check_pypi(tmp_path / "dist", VERSION, tree, complete=True) == [
        f"benchhand-celcheck: expected one sdist and one wheel for each of linux-x86_64, linux-aarch64, macosx-13.0-arm64, found []: build-only on this tree, {why}"
    ]
    celcheck = project_files("benchhand-celcheck", OWN_VERSIONS["benchhand-celcheck"])
    put(tmp_path, celcheck)
    assert pypi.check_pypi(tmp_path / "dist", VERSION, tree) == [
        f"{name.rsplit('/', 1)[1]}: benchhand-celcheck is build-only on this tree, never released: {why}"
        for name in sorted(celcheck)
    ]


def test_the_inventory_command_prints_each_project_its_kind_and_folder(
    tree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["pypi-inventory", "--root", str(tree)]) == 0
    rows = [line.split() for line in capsys.readouterr().out.splitlines()]
    assert ["benchhand-core", "workspace", "packages/benchhand-core"] in rows
    assert ["benchhand-topopt-scikit", "own", "providers/topopt-scikit"] in rows
    assert ["benchhand-dynamics-mujoco", "own", "providers/dynamics-mujoco"] in rows
    assert len(rows) == len(pypi.PROJECTS)


# --- the check of the built files ---


def test_a_complete_build_of_every_project_passes_the_complete_check(dist: Path, tree: Path) -> None:
    assert pypi.check_pypi(dist, VERSION, tree, complete=True) == []


@pytest.mark.parametrize("missing", ["benchhand-sdk", "benchhand-topopt-scikit"])
def test_the_complete_check_names_a_project_the_build_lacks(missing: str, tmp_path: Path, tree: Path) -> None:
    put(tmp_path, release_files(VERSION, without=missing))
    [problem] = pypi.check_pypi(tmp_path / "dist", VERSION, tree, complete=True)
    assert problem == f"{missing}: expected one sdist and a wheel, found []"
    # A candidate's build checks only that each file it has is of a project, so it passes.
    assert pypi.check_pypi(tmp_path / "dist", VERSION, tree) == []


def test_the_complete_check_names_a_project_with_no_package_on_the_tree(tmp_path: Path) -> None:
    tree = write_tree(tmp_path / "src", without="benchhand-celcheck")
    put(tmp_path, release_files(VERSION, without="benchhand-celcheck"))
    assert pypi.check_pypi(tmp_path / "dist", VERSION, tree, complete=True) == [
        "benchhand-celcheck: expected one sdist and one wheel for each of linux-x86_64, linux-aarch64, macosx-13.0-arm64, found []: no package on this tree, "
        "tools/celcheck/pyproject.toml doesn't exist"
    ]


def test_the_complete_check_needs_one_sdist_and_a_wheel_of_each(dist: Path, tree: Path) -> None:
    (dist / "benchhand_core-0.3.0-py3-none-any.whl").unlink()
    sdist = project_files("benchhand-sdk", VERSION)["dist/benchhand_sdk-0.3.0.tar.gz"]
    put(dist.parent, {"dist/benchhand-sdk-0.3.0.tar.gz": sdist})  # a second sdist, under the older name
    assert pypi.check_pypi(dist, VERSION, tree, complete=True) == [
        "benchhand-core: expected one sdist and a wheel, found ['sdist']",
        "benchhand-sdk: expected one sdist and a wheel, found ['sdist', 'sdist', 'wheel']",
    ]


def test_the_check_refuses_a_project_benchhand_has_not_reserved(dist: Path, tree: Path) -> None:
    put(dist.parent, project_files(UNRESERVED, VERSION))
    problems = pypi.check_pypi(dist, VERSION, tree)
    assert problems == [
        f"benchhand_gizmo-0.3.0-py3-none-any.whl: {UNRESERVED} is not a PyPI project of benchhand "
        f"({', '.join(pypi.PROJECTS)})",
        f"benchhand_gizmo-0.3.0.tar.gz: {UNRESERVED} is not a PyPI project of benchhand ({', '.join(pypi.PROJECTS)})",
    ]
    assert pypi.check_pypi(dist, VERSION, tree, complete=True) == problems


def test_the_check_holds_each_project_to_its_version(tmp_path: Path, tree: Path) -> None:
    # A workspace member is at the release version, a project of its own at its pyproject's.
    put(tmp_path, project_files("benchhand-sdk", "0.3.1") | project_files("benchhand-flatmat", VERSION))
    assert pypi.check_pypi(tmp_path / "dist", VERSION, tree) == [
        "benchhand_flatmat-0.3.0-py3-none-any.whl: version 0.3.0, not 1.1.0",
        "benchhand_flatmat-0.3.0.tar.gz: version 0.3.0, not 1.1.0",
        "benchhand_sdk-0.3.1-py3-none-any.whl: version 0.3.1, not 0.3.0",
        "benchhand_sdk-0.3.1.tar.gz: version 0.3.1, not 0.3.0",
    ]


def test_the_check_refuses_a_file_of_a_project_with_no_package_on_the_tree(tmp_path: Path) -> None:
    tree = write_tree(tmp_path / "src", without="benchhand-flatmat")
    put(tmp_path, project_files("benchhand-flatmat", "1.1.0"))
    assert pypi.check_pypi(tmp_path / "dist", VERSION, tree) == [
        "benchhand_flatmat-1.1.0-py3-none-any.whl: benchhand-flatmat has no package on this tree",
        "benchhand_flatmat-1.1.0.tar.gz: benchhand-flatmat has no package on this tree",
    ]


def test_the_check_refuses_a_stray_file_and_an_unreadable_wheel(tmp_path: Path, tree: Path) -> None:
    put(tmp_path, {"dist/SHA256SUMS": b"", "dist/benchhand_kernel-0.3.0-py3-none-any.whl": b"not a zip"})
    assert pypi.check_pypi(tmp_path / "dist", VERSION, tree) == [
        "SHA256SUMS: neither a wheel nor an sdist",
        "benchhand_kernel-0.3.0-py3-none-any.whl: unreadable (File is not a zip file)",
    ]


def test_the_check_refuses_an_empty_directory(tmp_path: Path, tree: Path) -> None:
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / ".gitignore").write_text("*\n", encoding="utf-8")
    assert pypi.check_pypi(tmp_path / "dist", VERSION, tree) == [
        f"{tmp_path / 'dist'}: no wheel or sdist to upload"
    ]
    assert len(pypi.check_pypi(tmp_path / "dist", VERSION, tree, complete=True)) == len(pypi.PROJECTS)


# --- what PyPI holds: a stand-in for its JSON API ---


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


NOT_FOUND = b'{"message": "Not Found"}'


class Index:
    """PyPI's JSON API as a local server: `held[(project, version)]` lists the files it holds, by name with their
    bytes; any other version answers PyPI's JSON 404, as does a project it holds no file of (any other route, a
    web server's HTML 404). `status` makes every answer that HTTP status instead."""

    def __init__(self, server: http.server.ThreadingHTTPServer) -> None:
        self.server = server
        self.held: dict[tuple[str, str], dict[str, bytes]] = {}
        self.asked: list[str] = []
        self.status = 200
        self.body: bytes | None = None
        self.repeats: dict[str, tuple[bytes, str]] = {}
        """By file name: other bytes the answer lists that file with a second time, "before" or "after" its own."""

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}/pypi"

    def hold(self, files: dict[str, bytes]) -> None:
        """PyPI now holds `files` (as from project_files), each under the project version its name gives."""
        for path, data in files.items():
            name = path.rsplit("/", 1)[-1]
            stem, version = name.removesuffix(".tar.gz").split("-")[:2]
            self.held.setdefault((stem.replace("_", "-"), version), {})[name] = data

    def answer(self, path: str) -> tuple[int, bytes]:
        self.asked.append(path)
        if self.status != 200 or self.body is not None:
            return self.status, self.body or b"{}"
        parts = path.split("/")  # "", "pypi", project, [version], "json"
        if parts[:2] != ["", "pypi"] or parts[-1] != "json" or len(parts) not in (4, 5):
            return 404, b"<html>Not Found</html>"
        project = parts[2]
        if len(parts) == 4:  # the project's own route
            held = any(name == project for name, _ in self.held)
            return (200, json.dumps({"info": {"name": project}}).encode()) if held else (404, NOT_FOUND)
        version = parts[3]
        files = self.held.get((project, version))
        if files is None:
            return 404, NOT_FOUND
        urls = []
        for name, data in files.items():
            entry = {"filename": name, "digests": {"sha256": digest(data)}}
            other, where = self.repeats.get(name, (None, ""))
            again = [] if other is None else [{"filename": name, "digests": {"sha256": digest(other)}}]
            urls += [*again, entry] if where == "before" else [entry, *again]
        return 200, json.dumps({"info": {"name": project}, "urls": urls}).encode()


@pytest.fixture
def index(socket_enabled: None) -> Iterator[Index]:
    holder: list[Index] = []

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
    holder.append(Index(server))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield holder[0]
    finally:
        server.shutdown()
        server.server_close()


def names(paths: list[Path]) -> list[str]:
    return [path.name for path in paths]


def test_the_json_api_answers_the_files_of_a_version_and_none_for_a_version_pypi_lacks(index: Index) -> None:
    index.hold(project_files("benchhand-sdk", VERSION))
    fetch = pypi.json_api(index.url)
    wheel = project_files("benchhand-sdk", VERSION)["dist/benchhand_sdk-0.3.0-py3-none-any.whl"]
    sdist = project_files("benchhand-sdk", VERSION)["dist/benchhand_sdk-0.3.0.tar.gz"]
    assert fetch("benchhand-sdk", VERSION) == {
        "benchhand_sdk-0.3.0-py3-none-any.whl": digest(wheel),
        "benchhand_sdk-0.3.0.tar.gz": digest(sdist),
    }
    assert fetch("benchhand-sdk", "0.3.1") is None
    assert (
        index.asked
        == [
            "/pypi/benchhand-sdk/0.3.0/json",
            "/pypi/benchhand-sdk/0.3.1/json",
            "/pypi/benchhand-sdk/json",  # PyPI's 404 for a version counts only once the project's own route answers
        ]
    )


@pytest.mark.parametrize(
    ("status", "body", "says"),
    [
        (503, None, "HTTP 503"),
        (200, b"not json", "Expecting value"),
        (200, b'{"urls": [{"filename": "a.whl"}]}', "a file without a name and a sha256"),
        (
            200,
            b'{"urls": [{"filename": "a.whl", "digests": {"sha256": "12"}}]}',
            "a file without a name and a sha256",
        ),
        (200, b'{"info": {}}', "the answer has no list of files"),
    ],
)
def test_an_answer_the_json_api_cannot_give_is_never_nothing_there(
    index: Index, status: int, body: bytes | None, says: str
) -> None:
    index.status, index.body = status, body
    with pytest.raises(RuntimeError, match=says):
        pypi.json_api(index.url)("benchhand", VERSION)


def test_an_answer_over_the_cap_is_refused(index: Index, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pypi, "FETCH_CAP", 10)
    index.hold(project_files("benchhand", VERSION))
    with pytest.raises(RuntimeError, match="over 10 bytes"):
        pypi.json_api(index.url)("benchhand", VERSION)


# --- the plan: upload only what PyPI lacks, and nothing when a file conflicts ---


def plan_into(dist: Path, index: Index, out: Path) -> int:
    return cli.main(["pypi-plan", str(dist), str(out), "--index", index.url])


def test_a_first_upload_sends_every_file(dist: Path, index: Index, tmp_path: Path) -> None:
    assert plan_into(dist, index, tmp_path / "upload") == 0
    assert sorted(p.name for p in (tmp_path / "upload").iterdir()) == sorted(p.name for p in dist.iterdir())


def test_a_file_pypi_holds_with_another_sha256_stops_the_whole_upload(
    dist: Path, index: Index, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The last file in the plan's order conflicts: no file goes up, the ones before it included.
    last = sorted(dist.iterdir())[-1]
    index.held[("benchhand-topopt-scikit", "1.0.0")] = {last.name: b"other bytes"}
    assert plan_into(dist, index, tmp_path / "upload") == 1
    assert not (tmp_path / "upload").exists()
    err = capsys.readouterr().err
    assert f"PyPI holds {last.name} with sha256 {digest(b'other bytes')}, and this build's is" in err
    assert "nothing goes to PyPI" in err


def test_a_file_pypi_holds_of_a_version_this_build_lacks_stops_the_upload(dist: Path, index: Index) -> None:
    index.hold(project_files("benchhand", VERSION))
    index.held[("benchhand", VERSION)]["benchhand-0.3.0-py3-none-win_amd64.whl"] = b"another wheel"
    found = pypi.plan(dist, pypi.json_api(index.url))
    assert found.problems == [
        "PyPI holds benchhand-0.3.0-py3-none-win_amd64.whl of benchhand 0.3.0, which this build doesn't have"
    ]


def test_pypi_that_cannot_be_asked_stops_the_upload(
    dist: Path, index: Index, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    index.status = 500
    assert plan_into(dist, index, tmp_path / "upload") == 1
    assert not (tmp_path / "upload").exists()
    assert "HTTP 500; nothing goes to PyPI" in capsys.readouterr().err


@pytest.mark.parametrize("where", ["before", "after"])
def test_an_answer_that_lists_a_file_twice_gets_no_credit_and_stops_the_upload(
    dist: Path, index: Index, tmp_path: Path, where: str, capsys: pytest.CaptureFixture[str]
) -> None:
    # PyPI holds every built file, but lists one of them a second time with other bytes: which sha256 is its own
    # can't be told, so the plan stages nothing and the confirmation fails, whichever entry comes first.
    index.hold(release_files(VERSION))
    index.repeats["benchhand-0.3.0.tar.gz"] = (b"other bytes", where)
    assert plan_into(dist, index, tmp_path / "upload") == 1
    assert not (tmp_path / "upload").exists()
    assert cli.main(["pypi-confirm", str(dist), "--index", index.url]) == 1
    err = capsys.readouterr().err
    assert err.count("benchhand-0.3.0.tar.gz is listed more than once") == 2


def test_a_rerun_after_a_partial_upload_sends_only_the_missing_files_and_ends_with_exactly_the_built_ones(
    dist: Path, index: Index, tmp_path: Path
) -> None:
    built = {f"dist/{p.name}": p.read_bytes() for p in dist.iterdir()}
    # The first run's uploader sent one file, then stopped.
    first = sorted(built)[0]
    index.hold({first: built[first]})
    assert pypi.confirm(dist, pypi.json_api(index.url), attempts=1) == [
        f"PyPI doesn't hold {p.rsplit('/', 1)[1]} yet" for p in sorted(built)[1:]
    ]
    assert plan_into(dist, index, tmp_path / "upload") == 0
    sent = sorted(p.name for p in (tmp_path / "upload").iterdir())
    assert sent == [p.rsplit("/", 1)[1] for p in sorted(built)[1:]]
    index.hold({f"upload/{name}": (tmp_path / "upload" / name).read_bytes() for name in sent})
    assert cli.main(["pypi-confirm", str(dist), "--index", index.url]) == 0
    held = {name: digest(data) for files in index.held.values() for name, data in files.items()}
    assert held == {p.rsplit("/", 1)[1]: digest(data) for p, data in built.items()}


def test_confirm_asks_again_for_a_file_pypi_does_not_list_yet(
    dist: Path, index: Index, monkeypatch: pytest.MonkeyPatch
) -> None:
    built = {f"dist/{p.name}": p.read_bytes() for p in dist.iterdir()}
    waits: list[float] = []
    fetch = pypi.json_api(index.url)

    def wait(seconds: float) -> None:
        waits.append(seconds)
        index.hold(built)  # PyPI's answer catches up with the upload

    monkeypatch.setattr(pypi.time, "sleep", wait)
    assert pypi.confirm(dist, fetch, attempts=3, wait_s=10) == []
    assert waits == [10]


def test_confirm_fails_at_once_on_a_file_with_another_sha256(
    dist: Path, index: Index, monkeypatch: pytest.MonkeyPatch
) -> None:
    def sleep(_: float) -> None:
        pytest.fail("no second ask for a conflicting file")

    monkeypatch.setattr(pypi.time, "sleep", sleep)
    index.hold(release_files(VERSION))
    index.held[("benchhand", VERSION)]["benchhand-0.3.0.tar.gz"] = b"other"
    [problem] = pypi.confirm(dist, pypi.json_api(index.url))
    assert problem.startswith("PyPI holds benchhand-0.3.0.tar.gz with sha256")


def test_an_empty_build_is_never_confirmed(tmp_path: Path, index: Index) -> None:
    (tmp_path / "dist").mkdir()
    problem = f"{tmp_path / 'dist'}: no wheel or sdist to upload"
    assert pypi.plan(tmp_path / "dist", pypi.json_api(index.url)).problems == [problem]
    assert pypi.confirm(tmp_path / "dist", pypi.json_api(index.url)) == [problem]
    assert index.asked == []


X86, ARM, MAC = CELCHECK_TAGS
CELCHECK_WHEELS = {
    "exact": [X86, ARM, MAC],
    # macOS's wheel replaced by a second x86-64 one with a build tag: the count is right, a platform is missing.
    "substituted": [X86, ARM, f"1-{X86}"],
    "extra": [X86, ARM, MAC, f"1-{X86}"],
    "renamed-platform": [X86, ARM, "py3-none-macosx_12_0_arm64"],
}


@pytest.mark.parametrize("case", sorted(CELCHECK_WHEELS))
def test_the_dist_and_complete_checks_need_exactly_one_celcheck_wheel_per_platform(
    case: str, tmp_path: Path
) -> None:
    # bhn-qffyw review: each gate holds celcheck's wheels to the platforms of WHEEL_PLATFORMS, not to their count.
    version = OWN_VERSIONS["benchhand-celcheck"]
    celcheck = tagged_files("benchhand-celcheck", version, CELCHECK_WHEELS[case])
    tree = write_tree(tmp_path / "src")
    put(tmp_path, release_files(VERSION, without="benchhand-celcheck") | celcheck)
    put(tmp_path / "alone", celcheck)
    complete = pypi.check_pypi(tmp_path / "dist", VERSION, tree, complete=True)
    built = check_dist(
        tmp_path / "alone" / "dist", VERSION, set(), {"benchhand-celcheck": version}, pypi.WHEEL_PLATFORMS
    )
    if case == "exact":
        assert (complete, built) == ([], [])
    else:
        assert [problem for problem in complete if problem.startswith("benchhand-celcheck:")] != [], complete
        assert [problem for problem in built if problem.startswith("benchhand-celcheck:")] != [], built
