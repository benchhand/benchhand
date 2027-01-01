# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand serve``'s read API over a saved lamp-fdm with three saved and built versions (design-v8.8-m6 §M6.1; bead
bhn-bn3w.9.1).

The lamp is saved three times and each version is built by the real ``build_version`` on the in-process kernel of
``kernel/test_attach.py`` and attached by the real ``attach``, as ``test_preview_host.py`` does for one. Each test
reads the real host on a free loopback port over HTTP with the standard library's client, so the bodies are those
a browser gets. The default run blocks sockets, so the module opts in."""

from __future__ import annotations

import dataclasses
import hashlib
import http.client
import json
import subprocess
import sys
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.serve.bom_schema import ServeBom
from benchhand_contracts.models.serve.checks_schema import ServeChecks
from benchhand_contracts.models.serve.decisions_schema import ServeDecisions
from benchhand_contracts.models.serve.files_schema import ServeFiles
from benchhand_contracts.models.serve.flow_schema import ServeFlow
from benchhand_contracts.models.serve.interfaces_schema import ServeInterfaces
from benchhand_contracts.models.serve.part_schema import ServePart
from benchhand_contracts.models.serve.parts_index_schema import ServePartsIndex
from benchhand_contracts.models.serve.project_schema import ServeProject
from benchhand_contracts.models.serve.requirements_schema import ServeRequirements
from benchhand_contracts.models.serve.versions_schema import ServeVersions
from benchhand_core.kernel.attach import attach, attached_build, attached_output, build_ref
from benchhand_core.preview import api_build, api_files
from benchhand_core.preview.api_reply import ApiError
from benchhand_core.preview.api_saved import open_saved
from benchhand_core.preview.host import LOOPBACK, PreviewHost, start
from benchhand_core.preview.kept import KeptBuilds
from benchhand_core.project.store import find_store
from kernel.test_attach import _build
from project.save_support import World, saved, world

pytestmark = pytest.mark.enable_socket

SERVE = "https://benchhand.dev/contracts/serve/"
VERSIONS = ("0.1.0", "0.2.0", "0.3.0")
REQUIREMENTS_EDIT = (
    '[REQ-001]\nquantity = "travel"\nlimit = { min = 40, unit = "deg" }\n'
    'verified_by = [{ check = "joint_sweep", subject = "j-003/low" }, { check = "joint_sweep", subject = "j-003/high" }]\n'
)
UNMET_EDIT = (
    '[REQ-002]\nquantity = "travel"\nlimit = { min = 50, unit = "deg" }\n'
    'verified_by = [{ check = "joint_sweep", subject = "j-003/low" }]\n'
)
MET_EDIT = '[REQ-004]\nstatus = "met"\n'


@dataclass
class Answer:
    status: int
    body: bytes
    kind: str
    headers: dict[str, str]

    def json(self) -> Any:
        assert self.kind == "application/json", self.body[:200]
        return json.loads(self.body)


@dataclass
class Lamp:
    project: World
    port: int

    def get(self, path: str, method: str = "GET", headers: dict[str, str] | None = None) -> Answer:
        connection = http.client.HTTPConnection(LOOPBACK, self.port, timeout=30)
        try:
            connection.request(method, path, headers=headers or {})
            response = connection.getresponse()
            headers = {name.lower(): value for name, value in response.getheaders()}
            return Answer(response.status, response.read(), headers.get("content-type", ""), headers)
        finally:
            connection.close()

    def ok(self, path: str) -> Any:
        answer = self.get(path)
        assert answer.status == 200, answer.body[:300]
        return answer.json()


def _built(project: World, version: str) -> None:
    assert attach(project.open(), _build(project, version)) is not None


@pytest.fixture(scope="module")
def lamp(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Lamp]:
    """The lamp saved as 0.1.0, 0.2.0 (requirements that a build measures) and 0.3.0, each built and attached, with
    its host serving in a thread."""
    project = world(tmp_path_factory.mktemp("serve"), lamp=True)
    _built(project, saved(project.save("the lamp", version="0.1.0")).version)
    requirements = project.folder / "requirements.toml"
    text = requirements.read_text()
    for edit in (REQUIREMENTS_EDIT, UNMET_EDIT, MET_EDIT):
        header = edit.split("\n", 1)[0] + "\n"
        text = text.replace(header, edit, 1)
    requirements.write_text(text)
    _built(project, saved(project.save("measured requirements", version="0.2.0")).version)
    spec = project.folder / "spec.md"
    spec.write_text(spec.read_text() + "\nA third version.\n")
    _built(project, saved(project.save("a third version", version="0.3.0")).version)
    host = start(project.folder)
    assert isinstance(host, PreviewHost), host
    thread = threading.Thread(target=host.serve, daemon=True)
    thread.start()
    yield Lamp(project, int(host.url.rsplit(":", 1)[1].rstrip("/")))
    host.stop()
    thread.join(10)
    assert not thread.is_alive()


def _snapshot(folder: Path) -> dict[str, tuple[int, str]]:
    """Every file below ``folder``, links not followed, with its mode and the sha256 of its bytes."""
    found: dict[str, tuple[int, str]] = {}
    for path in sorted(folder.rglob("*")):
        info = path.lstat()
        data = path.read_bytes() if path.is_file() and not path.is_symlink() else b""
        found[str(path)] = (info.st_mode, hashlib.sha256(data).hexdigest())
    return found


ROUTES = [
    ("/api/project", "project", ServeProject),
    ("/api/versions", "versions", ServeVersions),
    ("/api/parts/index", "parts-index", ServePartsIndex),
    ("/api/parts/LMP-0001", "part", ServePart),
    ("/api/checks/0.3.0", "checks", ServeChecks),
    ("/api/flow", "flow", ServeFlow),
    ("/api/decisions", "decisions", ServeDecisions),
    ("/api/requirements", "requirements", ServeRequirements),
    ("/api/interfaces", "interfaces", ServeInterfaces),
    ("/api/bom", "bom", ServeBom),
    ("/api/files/0.3.0", "files", ServeFiles),
]


def _every_route() -> list[str]:
    return [path for path, _, _ in ROUTES] + ["/api/model/0.3.0", "/api/files/0.3.0/spec.md"]


@pytest.mark.parametrize(("path", "stem", "model"), ROUTES, ids=[stem for _, stem, _ in ROUTES])
def test_each_route_s_body_validates_against_its_contract(
    path: str, stem: str, model: type[Any], lamp: Lamp
) -> None:
    """On the lamp with three built versions, each route's body is a 200 JSON document that the published schema of
    its contract and its generated model both accept, and the generated model gives the same document back."""
    answer = lamp.get(path)

    assert (answer.status, answer.kind) == (200, "application/json"), answer.body[:300]
    document = answer.json()
    assert violations(f"{SERVE}{stem}.schema.json", document) == []
    parsed = model.model_validate(document)
    assert json.loads(parsed.model_dump_json(by_alias=True, exclude_unset=True)) == document
    assert answer.headers["cache-control"] == "no-store"


def test_the_flow_body_of_a_stage_whose_conditions_pass_has_no_reason_key(lamp: Lamp) -> None:
    """A condition that passes has no reason, and ``reason: null`` in the flow body failed the companion's validator,
    so the record never loaded at such a stage (bead bhn-6fq7v). With the lamp at ``specify``, ``/api/flow`` is valid
    against its contract and its passing conditions leave ``reason`` out instead of holding a ``null``."""
    settings = lamp.project.folder / "benchhand.toml"
    original = settings.read_bytes()
    settings.write_bytes(original + b'\n[flow]\nstage = "specify"\n')
    try:
        answer = lamp.get("/api/flow")
    finally:
        settings.write_bytes(original)

    assert (answer.status, answer.kind) == (200, "application/json"), answer.body[:300]
    flow = answer.json()
    assert violations(f"{SERVE}flow.schema.json", flow) == []
    assert (flow["current"], [(each["result"], "reason" in each) for each in flow["conditions"]]) == (
        "specify",
        [("pass", False)] * 2,
    )


def test_the_model_route_gives_the_kept_build_s_glb_and_every_error_is_serve_error(lamp: Lamp) -> None:
    """``/api/model/<V>`` is the exact ``viewer/product.glb`` of the attached build, ``model/gltf-binary``; a
    version, route or method it doesn't have is ``serve/error``, which the schema accepts, with its code."""
    store = find_store(lamp.project.folder)
    opened = lamp.project.open()
    repo = pygit2.Repository(str(lamp.project.root))
    commit = repo.revparse_single("v0.3.0").peel(pygit2.Commit).id
    build = attached_build(store, opened.project_id, commit)  # type: ignore[arg-type]
    expected = attached_output(store, opened.project_id, build, "viewer/product.glb", 1 << 30)  # type: ignore[arg-type]

    glb = lamp.get("/api/model/0.3.0")

    assert (glb.status, glb.kind, glb.body) == (200, "model/gltf-binary", expected)
    cases = [
        ("/api/model/9.9.9", 404, "serve.not_found"),
        ("/api/nothing", 404, "serve.not_found"),
        ("/api/parts/LMP-0099", 404, "serve.not_found"),
        ("/api/parts/index?version=9.9.9", 404, "serve.not_found"),
        ("/api/parts/index?color=red", 400, "serve.bad_request"),
        ("/api/parts/index?version=0.1.0&version=0.2.0", 400, "serve.bad_request"),
        ("/api/checks/0.3.0?version=0.1.0", 400, "serve.bad_request"),
        ("/api/parts/%ff", 400, "serve.bad_request"),
    ]
    for path, status, code in cases:
        answer = lamp.get(path)
        assert (answer.status, answer.kind) == (status, "application/json"), path
        body = answer.json()
        assert violations(f"{SERVE}error.schema.json", body) == [], path
        assert (body["status"], body["findings"][0]["code"]) == (status, code), path


def test_a_method_other_than_get_is_405_and_head_is_get_without_a_body(lamp: Lamp) -> None:
    """``POST`` to a route is ``serve/error``'s 405 naming ``GET, HEAD`` and writes nothing; ``HEAD`` answers as
    ``GET`` with the length and no body."""
    posted = lamp.get("/api/project", method="POST")
    head = lamp.get("/api/project", method="HEAD")
    got = lamp.get("/api/project")

    assert (posted.status, posted.headers["allow"]) == (405, "GET, HEAD")
    assert violations(f"{SERVE}error.schema.json", posted.json()) == []
    assert posted.json()["findings"][0]["code"] == "serve.method_not_allowed"
    assert (head.status, head.body, head.kind) == (200, b"", "application/json")
    assert head.headers["content-length"] == str(len(got.body))


@pytest.mark.parametrize("method", ["TRACE", "PROPFIND", "CONNECT"])
def test_a_method_http_server_has_no_handler_for_is_still_serve_error_s_405(method: str, lamp: Lamp) -> None:
    """A method the read API names no handler for is ``serve/error``'s 405, never the standard library's 501 HTML
    page (PR #1439 r1, P2)."""
    refused = lamp.get("/api/project", method=method)

    assert (refused.status, refused.headers["allow"]) == (405, "GET, HEAD")
    assert violations(f"{SERVE}error.schema.json", refused.json()) == []
    assert refused.json()["findings"][0]["code"] == "serve.method_not_allowed"


def test_the_versions_route_counts_each_kept_build_s_results_and_nothing_more(lamp: Lamp) -> None:
    """Oldest first, with the first line of each message and the kept build of each; a build's counts are the tally
    of the statuses of its own ``/api/checks/<V>`` rows, and no count says the build passed."""
    versions = lamp.ok("/api/versions")

    assert [each["version"] for each in versions["versions"]] == list(VERSIONS)
    assert versions["previous"] == "0.3.0"
    assert [each["summary"] for each in versions["versions"]] == [
        "the lamp",
        "measured requirements",
        "a third version",
    ]
    for each in versions["versions"]:
        rows = lamp.ok(f"/api/checks/{each['version']}")["checks"]["checks"]
        tally = {
            name: sum(1 for row in rows if row["status"] == name)
            for name in ("pass", "fail", "warn", "unknown", "not_applicable")
        }
        assert each["build"]["counts"] == tally
        assert sum(tally.values()) == len(rows) and tally["unknown"] > 0
        assert lamp.ok(f"/api/checks/{each['version']}")["build_commit"] == each["build"]["build_commit"]


def test_the_default_version_is_the_newest_and_version_names_another(lamp: Lamp) -> None:
    """A route with no ``<V>`` reads the newest saved version, and ``?version=`` names another."""
    newest = lamp.ok("/api/parts/index")
    older = lamp.ok("/api/parts/index?version=0.1.0")
    bom = lamp.ok("/api/bom?version=0.1.0")

    assert (newest["version"], older["version"], bom["version"]) == ("0.3.0", "0.1.0", "0.1.0")
    assert [each["pn"] for each in newest["parts"]] == [
        "LMP-0001",
        "LMP-0003",
        "LMP-0004",
        "LMP-0008",
        "LMP-0009",
        "LMP-0010",
    ]
    assert lamp.ok("/api/bom")["build_commit"] != bom["build_commit"]


def test_a_part_gives_its_part_file_and_its_own_entity_documents_ordered_by_key(lamp: Lamp) -> None:
    """``parts/<PN>`` has the part's ``part.toml`` as the version holds it and the documents of its part, parameters,
    hints and drawing, and none of another part's, by key."""
    part = lamp.ok("/api/parts/LMP-0001")

    assert part["part"]["title"] == "Base plate and pivot boss"
    keys = [(each["schema"], each["key"]) for each in part["entities"]]
    assert keys == sorted(keys, key=lambda each: (each[1], each[0].split("/")[0]))
    assert ("benchhand.part/1", "LMP-0001") in keys
    assert ("benchhand.parameter/1", "LMP-0001/radius") in keys
    assert all(key == "LMP-0001" or key.startswith("LMP-0001/") for _, key in keys)


def test_the_bom_rows_are_the_report_s_and_the_checks_are_the_builds(lamp: Lamp) -> None:
    """The BOM is the ``bom`` of the build's ``report/report.json`` (which ``report/bom.csv`` renders from), one row
    per part number that ships, and the checks body is the build's ``checks.json`` of this very version commit."""
    bom = lamp.ok("/api/bom")
    checks = lamp.ok("/api/checks/0.3.0")

    assert [(row["pn"], row["revision"], row["supply"]) for row in bom["rows"]][:3] == [
        ("LMP-0001", "A", "make"),
        ("LMP-0004", "A", "make"),
        ("LMP-0008", "A", "buy"),
    ]
    assert checks["checks"]["format"] == "benchhand.checks/1"
    repo = pygit2.Repository(str(lamp.project.root))
    assert checks["checks"]["version_commit"] == str(repo.revparse_single("v0.3.0").peel(pygit2.Commit).id)


def test_the_checks_route_carries_each_result_s_measured_value_and_typed_limit_as_the_build_wrote_them(
    lamp: Lamp,
) -> None:
    """bhn-5p7ka: a result whose check judged a limit carries it beside measured, and one with no limit has none."""
    rows = lamp.ok("/api/checks/0.3.0")["checks"]["checks"]
    limited = {(row["check"], row["subject"]): row["limit"] for row in rows if "limit" in row}
    wall = {"quantity": "wall_thickness", "comparison": "at_least", "value": 0.8, "unit": "mm"}
    band = {"quantity": "mass", "comparison": "within", "unit": "g"}

    assert limited == {
        ("mass_target", "LMP-0001"): band | {"lower": 281.7, "upper": 344.3},
        ("mass_target", "LMP-0004"): band | {"lower": 55.8, "upper": 68.2},
        ("fdm.min_feature", "LMP-0001"): wall,
        ("fdm.min_feature", "LMP-0004"): wall,
    }
    minimum = {"quantity": "wall_thickness", "value": 2.5, "unit": "mm"}
    assert [row["measured"] for row in rows if row["check"] == "fdm.min_feature"] == [minimum, minimum]
    # The fields change no status: the 2.5 mm wall clears its limit and is still unknown, never pass.
    assert {row["status"] for row in rows if row["check"] == "fdm.min_feature"} == {"unknown"}


def test_each_requirement_is_credited_only_by_requirements_met_and_joined_by_its_id(lamp: Lamp) -> None:
    """On the version whose requirements a build measures: REQ-001's two sweep pairs pass the limit, so it is credited;
    REQ-002's sweep is outside its limit, so it isn't credited; REQ-004 is the author's ``met`` with nothing measuring
    it, REQ-003 names no quantity and REQ-005 is a ``should``: each unknown. Each evaluation names its own row's id."""
    body = lamp.ok("/api/requirements?version=0.2.0")
    rows = {row["id"]: row for row in body["requirements"]}

    assert body["build_commit"] is not None
    assert [row["id"] for row in body["requirements"]] == sorted(rows)
    assert rows["REQ-001"]["outcome"]["credit"] == "credited"
    assert [pair["result"]["status"] for pair in rows["REQ-001"]["pairs"]] == ["pass", "pass"]
    assert rows["REQ-002"]["outcome"]["credit"] == "not_credited"
    assert rows["REQ-002"]["outcome"]["evaluation"]["reason"] == "requirement.not_met"
    assert rows["REQ-003"]["outcome"]["reason"] == "requirement.not_measured"
    assert (rows["REQ-004"]["requirement"]["status"], rows["REQ-004"]["outcome"]["credit"]) == (
        "met",
        "unknown",
    )
    assert rows["REQ-005"]["outcome"]["reason"] == "requirement.not_evaluated"
    for id_, row in rows.items():
        evaluation = row["outcome"].get("evaluation")
        assert evaluation is None or evaluation["subject"] == id_
    assert {row["outcome"]["credit"] for row in rows.values()} == {"credited", "not_credited", "unknown"}


def test_a_version_the_build_never_measured_credits_no_requirement(lamp: Lamp) -> None:
    """On 0.1.0, whose requirements name no pair, no outcome is credited, whatever the author's status says."""
    body = lamp.ok("/api/requirements?version=0.1.0")

    assert "credited" not in {row["outcome"]["credit"] for row in body["requirements"]}
    assert all(pair["result"] is None for row in body["requirements"] for pair in row["pairs"])


def test_a_saved_version_with_no_kept_build_is_not_built_and_credits_nothing(tmp_path: Path) -> None:
    """A version saved and never built: ``build`` is null in the versions, every build route is 404
    ``serve.not_built``, and the requirements have a null ``build_commit``, a null result in every pair and an
    ``unknown`` outcome with ``serve.not_built`` for each."""
    project = world(tmp_path, lamp=True)
    first = saved(project.save("the lamp", version="0.1.0"))
    host = start(project.folder)
    assert isinstance(host, PreviewHost), host
    thread = threading.Thread(target=host.serve, daemon=True)
    thread.start()
    unbuilt = Lamp(project, int(host.url.rsplit(":", 1)[1].rstrip("/")))
    try:
        versions = unbuilt.ok("/api/versions")
        requirements = unbuilt.ok("/api/requirements")
        missing = [
            unbuilt.get(f"/api/{route}") for route in (f"checks/{first.version}", "bom", "model/0.1.0")
        ]
    finally:
        host.stop()
        thread.join(10)

    assert violations(f"{SERVE}requirements.schema.json", requirements) == []
    assert versions["versions"][0]["build"] is None
    assert requirements["build_commit"] is None
    assert {row["outcome"]["reason"] for row in requirements["requirements"]} == {"serve.not_built"}
    assert all(pair["result"] is None for row in requirements["requirements"] for pair in row["pairs"])
    for answer in missing:
        assert answer.status == 404, answer.body
        assert answer.json()["findings"][0]["code"] == "serve.not_built"


def test_serving_every_route_writes_nothing_in_the_project_or_the_repository(lamp: Lamp) -> None:
    """The mode and sha256 of every file of the project folder and of the repository, ``.git`` included, are as they
    were before and after every route is read, so nothing under the project or ``.git`` changed."""
    before = _snapshot(lamp.project.root)

    answers = [lamp.get(path).status for path in _every_route()]

    assert answers == [200] * len(_every_route())
    assert _snapshot(lamp.project.root) == before


_HOLD = """
import sys
from pathlib import Path
from benchhand_core.project.store import find_store
from benchhand_core.storage.lock import ProjectLock, hold_store_lock
folder, project_id = Path(sys.argv[1]), sys.argv[2]
store = find_store(folder)
with ProjectLock.hold(folder), hold_store_lock(store.common_dir, project_id):
    print("held", flush=True)
    sys.stdin.read()
"""


def test_every_route_still_answers_while_another_process_holds_the_project_lock(lamp: Lamp) -> None:
    """A second process holds both the project lock and the store lock for the whole run: each route gives the very
    body it gave before, and none waits for the lock."""
    opened = lamp.project.open()
    before = {path: lamp.get(path) for path in _every_route()}
    holder = subprocess.Popen(
        [sys.executable, "-c", _HOLD, str(lamp.project.folder), opened.project_id],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
        during = {path: lamp.get(path) for path in _every_route()}
    finally:
        holder.communicate("", timeout=30)

    assert holder.returncode == 0
    assert {path: answer.status for path, answer in during.items()} == dict.fromkeys(before, 200)
    assert {path: answer.body for path, answer in during.items()} == {
        path: answer.body for path, answer in before.items()
    }


@pytest.mark.parametrize(
    "path",
    [
        "/api/files/0.3.0/../../secret.txt",
        "/api/files/0.3.0/%2e%2e/%2e%2e/secret.txt",
        "/api/files/0.3.0/parts%2F..%2F..%2Fsecret.txt",
        "/api/files/0.3.0/%2Fetc%2Fhosts",
        "/api/files/0.3.0//etc/hosts",
        "/api/files/0.3.0/.cad/x.png",
        "/api/files/0.3.0/.benchhand/version/manifest.json",
        "/api/files/0.3.0/.git/config",
        "/api/files/0.3.0/parts/.hidden/part.toml",
        "/api/files/0.3.0/spec.md%00.png",
        "/api/files/0.3.0/parts%5C..%5Cspec.md",
        "/api/files/0.3.0/link.txt",
        "/api/files/0.3.0/linkdir/secret.txt",
        "/api/files/0.3.0/",
        "/api/files/9.9.9/spec.md",
        "/api/files/0.3.0/parts",
        "/api/files/0.3.0/nothing.png",
    ],
)
def test_the_file_route_refuses_traversal_hidden_folders_and_links_the_tree_never_held(
    path: str, lamp: Lamp
) -> None:
    """Ported from the prototype gallery's file route (``reference/skills/cad-viewer/tests/test_gallery.py``):
    ``..`` plain and encoded, an absolute path, a hidden folder, a backslash, a NUL, a link on disk that leads out of
    the project and a path that isn't a file are each 404 ``serve/error``, and none gives the secret's bytes."""
    secret = lamp.project.root.parent / "secret.txt"
    secret.write_text("the secret")
    (lamp.project.folder / "link.txt").unlink(missing_ok=True)
    (lamp.project.folder / "link.txt").symlink_to(secret)
    (lamp.project.folder / "linkdir").unlink(missing_ok=True)
    (lamp.project.folder / "linkdir").symlink_to(secret.parent)
    hidden = lamp.project.folder / ".cad"
    hidden.mkdir(exist_ok=True)
    (hidden / "x.png").write_text("hidden-bytes")

    answer = lamp.get(path)

    assert answer.status == 404, answer.body
    assert violations(f"{SERVE}error.schema.json", answer.json()) == []
    assert b"the secret" not in answer.body and b"hidden-bytes" not in answer.body


def test_a_request_aimed_at_another_site_is_refused_and_a_tree_file_is_served_exactly(lamp: Lamp) -> None:
    """Ported from ``reference/skills/cad-viewer/tests/test_gallery.py:330-331``: a valid file request with a foreign
    ``Origin``, or with a foreign ``Host``, is refused as ``serve/error`` with none of the file's bytes, and so is one
    whose target names another site (an absolute URI). A regular file of the version's tree is its exact bytes, as
    git holds them, not the live folder's."""
    route = "/api/files/0.3.0/spec.md"
    foreign = [
        lamp.get(route, headers={"Origin": "http://evil.example"}),
        lamp.get(route, headers={"Host": f"evil.example:{lamp.port}"}),
        lamp.get(route, headers={"Origin": f"http://{LOOPBACK}:{lamp.port + 1}"}),
    ]
    other = lamp.get("http://other.example/api/files/0.3.0/spec.md")
    page = lamp.get("/", headers={"Host": f"evil.example:{lamp.port}"})
    same = lamp.get(
        route, headers={"Origin": f"http://localhost:{lamp.port}", "Host": f"localhost:{lamp.port}"}
    )
    repo = pygit2.Repository(str(lamp.project.root))
    blob = repo.revparse_single("v0.3.0").peel(pygit2.Tree)["spec.md"]
    assert isinstance(blob, pygit2.Blob)
    (lamp.project.folder / "spec.md").write_text(
        (lamp.project.folder / "spec.md").read_text() + "edited later\n"
    )

    served = lamp.get(route)
    listed = {each["path"]: each["size"] for each in lamp.ok("/api/files/0.3.0")["files"]}

    for refused in foreign:
        assert refused.status == 400 and blob.data not in refused.body
        assert violations(f"{SERVE}error.schema.json", refused.json()) == []
        assert refused.json()["findings"][0]["code"] == "serve.other_site"
    assert other.status == 400
    assert page.status == 400 and b"<table>" not in page.body
    assert (same.status, same.body) == (200, blob.data)
    assert (served.status, served.body) == (200, blob.data)
    assert served.headers["x-content-type-options"] == "nosniff"
    assert listed["spec.md"] == len(served.body)
    assert not any(path.startswith(".") or "/." in path for path in listed)
    assert "link.txt" not in listed and "linkdir/secret.txt" not in listed


def test_a_link_or_a_hidden_entry_in_a_version_s_tree_is_neither_listed_nor_served(lamp: Lamp) -> None:
    """A tree that holds a git link, a hidden folder and a top-level name with a drive letter (``C:notes.md``, which
    ``ProjectPath`` refuses), as a hand-made commit could, lists none of them and serves none, and the listing still
    validates against the published schema; a regular file beside them, and a drive-letter name below a folder, are
    both listed and served."""
    kept = KeptBuilds(lamp.project.open())
    version = open_saved(kept, "0.3.0")
    repo = version.store.repo
    builder = repo.TreeBuilder(version.tree)
    builder.insert("evil.png", repo.create_blob(b"/etc/hosts"), pygit2.GIT_FILEMODE_LINK)
    builder.insert("C:notes.md", repo.create_blob(b"drive"), pygit2.GIT_FILEMODE_BLOB)
    inner = repo.TreeBuilder()
    inner.insert("x.png", repo.create_blob(b"hidden"), pygit2.GIT_FILEMODE_BLOB)
    builder.insert(".cad", inner.write(), pygit2.GIT_FILEMODE_TREE)
    below = repo.TreeBuilder()
    below.insert("C:notes.md", repo.create_blob(b"below"), pygit2.GIT_FILEMODE_BLOB)
    builder.insert("notes", below.write(), pygit2.GIT_FILEMODE_TREE)
    doctored = dataclasses.replace(version, tree=repo[builder.write()].peel(pygit2.Tree))

    document = json.loads(api_files.listing(doctored).body)
    paths = [each["path"] for each in document["files"]]
    refused = []
    for name in ("evil.png", ".cad/x.png", "C:notes.md"):
        with pytest.raises(ApiError) as caught:
            api_files.file_bytes(doctored, tuple(name.split("/")))
        refused.append(caught.value.status)

    assert violations(f"{SERVE}files.schema.json", document) == []
    assert "spec.md" in paths and "notes/C:notes.md" in paths
    assert not {"evil.png", ".cad/x.png", "C:notes.md"} & set(paths)
    assert refused == [404, 404, 404]
    assert api_files.file_bytes(doctored, ("spec.md",)).status == 200
    assert b"".join(api_files.file_bytes(doctored, ("notes", "C:notes.md")).stream or ()) == b"below"


def test_an_empty_file_in_a_version_s_tree_is_given_whole_without_starting_git(
    lamp: Lamp, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A save never commits an empty file, but a hand-made commit can hold one. Its header says blob of no bytes, so the
    route answers it whole from the header, and starts no git child whose failure could come after the answer."""
    version = open_saved(KeptBuilds(lamp.project.open()), "0.3.0")
    repo = version.store.repo
    builder = repo.TreeBuilder(version.tree)
    builder.insert("empty.md", repo.create_blob(b""), pygit2.GIT_FILEMODE_BLOB)
    doctored = dataclasses.replace(version, tree=repo[builder.write()].peel(pygit2.Tree))
    monkeypatch.setenv("PATH", "")

    reply = api_files.file_bytes(doctored, ("empty.md",))

    assert (reply.status, reply.body, reply.stream, reply.content_length) == (200, b"", None, 0)


def test_the_listing_stops_at_its_caps_while_it_walks(lamp: Lamp, monkeypatch: pytest.MonkeyPatch) -> None:
    """A tree past the entry budget is refused before one entry of the folder that passes it is looked at, and one
    past the file cap is refused at the first file over it, never after the rest of its folder (PR #1439 r1, P2)."""
    version = open_saved(KeptBuilds(lamp.project.open()), "0.3.0")
    visited: list[str] = []
    visit = api_files._visit  # noqa: SLF001  (the walk's own step, counted)

    def counted(*args: Any) -> None:
        visited.append(args[2].name)
        visit(*args)

    monkeypatch.setattr(api_files, "_visit", counted)
    monkeypatch.setattr(api_files, "_MOST_ENTRIES", len(version.tree) - 1)
    with pytest.raises(ApiError) as entries:
        api_files.listing(version)
    looked_at_entries = len(visited)
    visited.clear()
    monkeypatch.setattr(api_files, "_MOST_ENTRIES", 1_000_000)
    monkeypatch.setattr(api_files, "MOST_FILES", 1)
    with pytest.raises(ApiError) as files:
        api_files.listing(version)

    assert (entries.value.status, entries.value.findings[0].code) == (500, "serve.read_failed")
    assert looked_at_entries == 0
    assert (files.value.status, files.value.findings[0].code) == (500, "serve.read_failed")
    assert "1 files" in files.value.findings[0].message
    assert len(visited) < len(version.tree)


def test_a_file_of_the_cap_is_served_through_the_route_and_one_byte_more_is_not_found(
    lamp: Lamp, monkeypatch: pytest.MonkeyPatch
) -> None:
    """At the cap the route gives every byte of a file, and past it answers ``serve.not_found`` naming the cap, though
    the listing still shows the file (bead bhn-uj4xf). The cap is set to the size of ``spec.md`` and one less, so the
    file stays small; the route's real cap is the companion's fetch cap for a file, which the zip download never
    passes."""
    route = "/api/files/0.3.0/spec.md"
    size = len(lamp.get(route).body)
    assert size > 1
    monkeypatch.setattr(api_files, "FILE_MAX_BYTES", size)
    at_cap = lamp.get(route)
    monkeypatch.setattr(api_files, "FILE_MAX_BYTES", size - 1)
    past_cap = lamp.get(route)
    listed = {each["path"]: each["size"] for each in lamp.ok("/api/files/0.3.0")["files"]}

    assert (at_cap.status, len(at_cap.body)) == (200, size)
    assert past_cap.status == 404
    assert past_cap.json()["findings"][0]["code"] == "serve.not_found"
    assert str(size - 1) in past_cap.json()["findings"][0]["message"]
    assert listed["spec.md"] == size


def test_a_file_past_64_mib_is_listed_and_linked_with_the_default_cap_and_not_found_past_a_lower_cap(
    lamp: Lamp, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cap is the route's own: a blob the store reports at 64 MiB and one byte is listed and linked, and is not
    found once the cap is below it (bead bhn-uj4xf). The size is the storage boundary's and the bytes stay small, so the
    route only refuses here; ``test_serve_file_stream`` gives a real file of that size in full."""
    route = "/api/files/0.3.0/spec.md"
    expected = lamp.get(route).body
    header = api_files.object_header
    big = 64 * 1024 * 1024 + 1

    def reported(repo: Any, oid: Any, **kwargs: Any) -> Any:
        kind, size = header(repo, oid, **kwargs)
        return (kind, big) if size == len(expected) else (kind, size)

    monkeypatch.setattr(api_files, "object_header", reported)
    listed = {each["path"]: each["size"] for each in lamp.ok("/api/files/0.3.0")["files"]}
    linked = api_files.served_file(open_saved(KeptBuilds(lamp.project.open()), "0.3.0"), "spec.md")
    monkeypatch.setattr(api_files, "FILE_MAX_BYTES", big - 1)
    refused = lamp.get(route)
    linked_past_cap = api_files.served_file(open_saved(KeptBuilds(lamp.project.open()), "0.3.0"), "spec.md")

    assert listed["spec.md"] == big
    assert linked
    assert refused.status == 404
    assert not linked_past_cap


def test_the_bom_of_a_report_from_before_steps_is_still_read(
    lamp: Lamp, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kept build whose ``report/report.json`` holds no ``steps``, as a report of a build before #1424 does, still
    gives its BOM rows, which its ``report/bom.csv`` renders (PR #1439 r1, P2)."""
    rows = lamp.ok("/api/bom?version=0.3.0")["rows"]
    output = api_build.output

    def older(saved: Any, build: Any, role: str) -> bytes:
        data = output(saved, build, role)
        if role != "report/report.json":
            return data
        document = json.loads(data)
        del document["steps"]
        return json.dumps(document).encode()

    monkeypatch.setattr(api_build, "output", older)
    reply = api_build.bom(open_saved(KeptBuilds(lamp.project.open()), "0.3.0"))

    assert reply.status == 200
    assert rows and json.loads(reply.body)["rows"] == rows


def test_the_flow_route_names_the_current_stage_and_the_conditions_out_of_it(lamp: Lamp) -> None:
    """The flow in force, in order, the project's current stage and each condition out of it as ``flow.guide``
    evaluates it; a condition that isn't met is never shown as met."""
    flow = lamp.ok("/api/flow")

    stages = [each["id"] for each in flow["stages"]]
    assert flow["current"] in stages and stages[0] == "ground"
    assert {each["from"] for each in flow["transitions"]} <= set(stages)
    assert all(each["result"] in ("pass", "fail", "unknown") for each in flow["conditions"])


def test_the_project_route_names_the_open_project_and_its_identity(lamp: Lamp) -> None:
    """The project id and folder of the open, millimetres, and the identity of ``benchhand.toml`` ``[project]``, with
    no field it leaves out."""
    project = lamp.ok("/api/project")
    opened = lamp.project.open()

    assert project["project_id"] == opened.project_id
    assert project["root"] == str(opened.folder) and project["units"] == "mm"
    assert project["identity"] == {"title": "Lamp arm"}


def test_build_ref_names_the_attached_build_the_routes_read(lamp: Lamp) -> None:
    """The build commit of ``/api/versions`` is the one ``<P>/builds/<version commit>`` names."""
    opened = lamp.project.open()
    repo = pygit2.Repository(str(lamp.project.root))
    commit = repo.revparse_single("v0.3.0").peel(pygit2.Commit).id
    ref = repo.references[build_ref(opened.project_id, commit)]

    built = {each["version"]: each["build"] for each in lamp.ok("/api/versions")["versions"]}

    assert built["0.3.0"]["build_commit"] == str(ref.target)
