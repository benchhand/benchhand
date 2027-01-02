# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The build facts of the advisory flow engine through the shipped registry, wiring and chain on the ``mcp`` surface
of a v8 server, with a real job service and the real provider host (design-v8.7 §5 Flow graph and §5 Build; §14
M3.8; bead bhn-ni4ib.9).

A condition of flow.toml that reads ``build`` sees M3.7's results for the newest version: the ``checks.json`` of the
newest version's most recent ``model.build`` attempt, chosen from the job journal, once its committed row says it
succeeded and its job directory holds its receipt, its checks and its outputs. Anything else leaves ``build`` out, so
the condition is ``unknown`` with a ``flow.condition_unmet`` warning, never met, and an older attempt never stands
in: a newer attempt that failed or whose evidence is gone, a build the journal holds no committed success row for, a
project that moved since the version was saved, a newest attempt with no admission order or of another host, and
evidence that can't be read. Attempts are ordered by the journal's admission ``seq``, never by a clock or a job id.

The project is lamp-fdm, saved once, and its kernel the fixture provider of ``api/test_build_tools.py``, launched as
if in an environment the host built (``launch_support``), so a build of every part is whole and attaches: its
``outputs_present`` passes, and a build whose ``outputs_present`` fails is a failed job, which is never credited
(design-v8.7 §5 Attach). Not every check of a whole build passes, so the shipped build condition over a credited
build reads ``fail``. Most tests give the project a flow of its own, ``parts`` to ``detail`` over ``build.checks.size() > 0``,
which a credited build passes, so each negative case is paired with that passing control."""

from __future__ import annotations

import errno
import fcntl
import hashlib
import json
import os
import shutil
import socket
import sqlite3
import threading
import tomllib
from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.jobs.job_schema import JobSettings
from benchhand_core.checks import outputs
from benchhand_core.flow.advisory import read_facts
from benchhand_core.jobs import JobService, JobSpec, JobStart, WorkSpec, service_journal
from benchhand_core.jobs import service as service_module
from benchhand_core.jobs.errors import JOURNAL_UNAVAILABLE
from benchhand_core.jobs.journal import JobJournal, JournalOffReason
from benchhand_core.jobs.operations import Refused, start_job
from benchhand_core.kernel import build_evidence, build_job
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.jobs import PARENT_KIND
from benchhand_core.project.open import Opened, handle_site, open_project
from benchhand_core.project.ulid import new_ulid
from benchhand_core.storage.lock import STORE_LOCK_FOLDER, STORE_LOCK_SUFFIX
from benchhand_core.tools import build_facts
from benchhand_core.tools.build_facts import build_reader
from job_support import EMPTY_RESULT, python
from kernel.test_build_job import FakeKernel
from launch_support import LOCKED, launch_in
from project.save_support import World, saved, world

from api.test_build_tools import KNUCKLE, WAIT_SECONDS, Port, Server, export_documents, make_server

BUILT = (
    'build.checks.size() > 0 && build.checks.all(c, c.status == "pass" || c.check == "fea.strength" && '
    'c.status == "unknown" && has(c.reason) && c.reason == "fea.strength_regional")'
)
"""The shipped condition out of ``parts`` that reads the newest version's build."""
CREDITED = "build.checks.size() > 0"
"""The own flow's condition: pass over any credited build, unknown over none."""
UNMET = [("warning", "model.build", "detail")]
"""The one ``flow.condition_unmet`` warning of the own flow's condition that isn't met: severity, action, subject."""


@pytest.fixture(autouse=True)
def _locked(monkeypatch: pytest.MonkeyPatch) -> None:
    """The fixture providers launched as if in environments the host built, so a build of every part is whole
    (:func:`launch_support.launch_in`)."""
    launch_in(monkeypatch, LOCKED)


@pytest.fixture
def lamp(tmp_path: Path) -> World:
    return world(tmp_path, lamp=True)


@pytest.fixture
def server(tmp_path: Path, lamp: World) -> Iterator[Server]:
    found = make_server(tmp_path, lamp, saved(lamp.save("the lamp")).version)
    try:
        yield found
    finally:
        found.close()


def _own_flow(folder: Path, cel: str = CREDITED) -> None:
    """A flow of the project's own: ``parts`` to ``detail`` when ``cel`` holds, else ``model.build`` to call."""
    with (folder / "flow.toml").open("a", encoding="utf-8") as flow:
        flow.write(
            "".join(
                f'\n[[stages]]\nid = "{each}"\ntitle = "{each.title()}"\nphase = "develop"\nguides = {{}}\noutputs = []\n'
                for each in ("parts", "detail")
            )
            + '\n[[transitions]]\nfrom = "parts"\nto = "detail"\n'
            + f'\n[[transitions.when]]\ncel = {json.dumps(cel)}\nmessage = "no credited build"\nnext = "model.build"\n'
        )


def _at(server: Server, stage: str, own: str | None = None) -> None:
    """Put the project at ``stage``, with a flow of its own over ``own`` when given, and bind the server's session to
    it with ``project.open``."""
    if own is not None:
        _own_flow(server.folder, own)
    with (server.folder / "benchhand.toml").open("a", encoding="utf-8") as settings:
        settings.write(f'\n[flow]\nstage = "{stage}"\n')
    _bind(server)


def _bind(server: Server) -> None:
    opened = server.call("project.open", {"folder": str(server.folder)})
    assert opened["status"] == "ok", opened


def _built(server: Server, arguments: dict[str, Any] | None = None) -> str:
    job_id = server.build(arguments or {"version": server.version})
    assert server.finished(job_id)["payload"]["status"] == "succeeded"
    return job_id


def _build_condition(answer: dict[str, Any]) -> tuple[str, str | None]:
    assert answer["status"] == "ok", answer
    found = [each for each in answer["payload"]["conditions"] if each["cel"] == BUILT]
    assert len(found) == 1, answer["payload"]["conditions"]
    return found[0]["result"], found[0].get("reason")


def _own(answer: dict[str, Any], cel: str = CREDITED) -> tuple[str, list[tuple[str, str, str]]]:
    """The own flow's condition result in an ``ok`` reply, and its ``flow.condition_unmet`` warnings."""
    assert answer["status"] == "ok", answer
    (found,) = [each for each in answer["payload"]["conditions"] if each["cel"] == cel]
    unmet = [
        (each["severity"], each["action"], each["subject"])
        for each in answer.get("findings", [])
        if each["code"] == "flow.condition_unmet"
    ]
    return found["result"], unmet


def _guided(server: Server, cel: str = CREDITED) -> tuple[str, list[tuple[str, str, str]]]:
    return _own(server.call("flow.guide", {}), cel)


def _stage(folder: Path) -> str | None:
    settings = tomllib.loads((folder / "benchhand.toml").read_text(encoding="utf-8"))
    return settings.get("flow", {}).get("stage")


def _unknown_on_both(server: Server) -> None:
    """flow.guide and flow.advance both answer ``ok`` with the own condition unknown and its warning, and the
    stage still moves."""
    assert _guided(server) == ("unknown", UNMET)
    assert _own(server.call("flow.advance", {"op_id": new_ulid(), "to": "detail"})) == ("unknown", UNMET)
    assert _stage(server.folder) == "detail"


def _checks(server: Server, job_id: str) -> list[dict[str, Any]]:
    rows = json.loads((server.job_dir(job_id) / "checks.json").read_bytes())["checks"]
    return [
        {key: row[key] for key in ("check", "subject", "status", "reason") if row.get(key) is not None}
        for row in rows
    ]


def test_a_condition_over_build_sees_the_checks_of_the_newest_version_s_latest_succeeded_build(
    server: Server,
) -> None:
    """Over 1 s: a build through a provider process. PR-justified: it is the one run of the build facts through
    model.build's job, the journal and the flow tools together (M3.8's acceptance), and a break credits or hides a
    build in every guide."""
    job_id = _built(server)
    _at(server, "parts")

    guided = server.call("flow.guide", {})
    advanced = server.call("flow.advance", {"op_id": new_ulid(), "to": "detail"})

    assert _build_condition(guided) == ("fail", None)
    assert _build_condition(advanced) == ("fail", None)
    opened = open_project(server.folder)
    assert isinstance(opened, Opened), opened
    assert server.service is not None
    facts = read_facts(
        server.folder, opened.project_id, opened.project_path, "parts", build_reader(Port(server.service))
    )
    assert not isinstance(facts, list), facts
    assert facts.activation["build"] == {"checks": _checks(server, job_id)}
    assert "build" not in facts.unknown


def _failed_newer(server: Server) -> None:
    failed = server.build({"version": server.version, "kernel": "build123d"})
    assert server.finished(failed)["payload"]["status"] == "failed"


def _output_gone(server: Server) -> None:
    (server.job_dir(_built(server)) / "step" / "product.step").unlink()


def _job_dir_gone(server: Server) -> None:
    shutil.rmtree(server.job_dir(_built(server)))


@pytest.mark.parametrize(
    "newer",
    [_failed_newer, _output_gone, _job_dir_gone],
    ids=[
        "a newer failed build",
        "a newer build whose output is gone",
        "a newer build whose job directory is gone",
    ],
)
def test_a_newer_attempt_that_isn_t_credited_never_falls_back_to_an_older_credited_build(
    server: Server, newer: Callable[[Server], None]
) -> None:
    """Over 1 s: two builds through a provider process; nightly. The first build is left intact (review r1 P1 1)."""
    _at(server, "parts", CREDITED)
    _built(server)
    assert _guided(server) == ("pass", [])

    newer(server)

    _unknown_on_both(server)


def test_a_build_of_an_older_version_never_stands_in_for_the_newest_version_s(
    server: Server, lamp: World
) -> None:
    """Over 1 s: a build through a provider process and a second save; nightly."""
    _at(server, "parts", CREDITED)
    _built(server)
    assert _guided(server) == ("pass", [])
    part = lamp.folder / KNUCKLE
    part.write_text(part.read_text().replace("knuckle_r = 9.0", "knuckle_r = 9.5"))
    saved(lamp.save("a larger knuckle"))

    _unknown_on_both(server)


def test_a_succeeded_build_of_some_parts_of_the_newest_version_never_counts_as_its_build(
    server: Server,
) -> None:
    """Over 1 s: two builds through a provider process; nightly. A build of one part succeeds and keeps checks of
    that part alone, so crediting it would let ``build.checks.all(...)`` pass on one part's checks: the newest
    attempt is not a build of the whole version, so ``build`` is unknown until one is (bead bhn-fv377)."""
    _at(server, "parts", CREDITED)
    _built(server, {"version": server.version, "parts": ["LMP-0003"]})

    assert _guided(server) == ("unknown", UNMET)

    _built(server)
    assert _guided(server) == ("pass", [])
    _built(server, {"version": server.version, "parts": ["LMP-0003"]})

    _unknown_on_both(server)


def _database(server: Server) -> Path:
    return server.folder / ".benchhand" / "jobs.sqlite"


def test_a_build_whose_committed_success_row_is_gone_is_unknown_on_a_live_service(server: Server) -> None:
    """Over 1 s: a build through a provider process; nightly. The service that ran the build still holds it in memory,
    and its files are intact (review r1 P1 2)."""
    _at(server, "parts", CREDITED)
    job_id = _built(server)
    assert _guided(server) == ("pass", [])
    with sqlite3.connect(_database(server)) as journal:
        assert journal.execute("DELETE FROM jobs WHERE job_id = ?", (job_id,)).rowcount == 1

    _unknown_on_both(server)


def test_a_service_with_an_unreadable_journal_refuses_its_build_so_none_is_credited(server: Server) -> None:
    """Over 1 s: a restart; nightly. An unkeyed build would run in memory only while the journal is off, and no
    reader sees it (review r1 P1 2), so it is refused with ``jobs.journal_unavailable`` and runs nothing
    (bhn-0yt90)."""
    _at(server, "parts", CREDITED)
    server.close()
    for suffix in ("", "-wal", "-shm"):
        Path(f"{_database(server)}{suffix}").unlink(missing_ok=True)
    with sqlite3.connect(_database(server)) as journal:
        journal.execute(
            "CREATE TABLE jobs (job_id TEXT PRIMARY KEY)"
        )  # a schema mismatch turns the journal off
    server.start()
    _bind(server)
    assert server.service is not None and server.service.journal_off_reason is not None
    refused = server.call("model.build", {"version": server.version})
    assert refused["status"] == "refused", refused
    assert [each["code"] for each in refused["findings"]] == [JOURNAL_UNAVAILABLE]
    assert not (server.folder / ".benchhand" / "tmp").exists() or not any(
        (server.folder / ".benchhand" / "tmp").glob("job-*")
    )

    _unknown_on_both(server)


def _held_at_finish(monkeypatch: pytest.MonkeyPatch) -> tuple[threading.Event, threading.Event]:
    """Hold the first build that reaches its checks and receipt there: the events it sets on arriving and waits on."""
    arrived, release = threading.Event(), threading.Event()
    real = build_job._finish

    def finish(*args: Any, **kwargs: Any) -> Any:
        if not arrived.is_set():
            arrived.set()
            assert release.wait(WAIT_SECONDS)
        return real(*args, **kwargs)

    monkeypatch.setattr(build_job, "_finish", finish)
    return arrived, release


def _rows(server: Server) -> set[str]:
    with sqlite3.connect(_database(server)) as journal:
        return {job_id for (job_id,) in journal.execute("SELECT job_id FROM jobs")}


def test_the_row_cap_never_prunes_a_newer_failed_build_while_an_older_success_stays(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: two builds through a provider process and a fresh service; nightly. Build A starts first and finishes
    last, so the cap of one final row, which prunes by finish time, would delete the newer failed B and leave A as
    the version's newest attempt (fix1 review P0 1)."""
    monkeypatch.setattr(
        service_module, "JobJournal", partial(JobJournal, settings=JobSettings(journal_max_rows=1))
    )
    server.restart()
    _at(server, "parts", CREDITED)
    arrived, release = _held_at_finish(monkeypatch)
    older = server.build({"version": server.version})
    assert arrived.wait(WAIT_SECONDS)
    newer = server.build({"version": server.version, "kernel": "build123d"})
    assert server.finished(newer)["payload"]["status"] == "failed"
    release.set()
    assert server.finished(older)["payload"]["status"] == "succeeded"

    server.restart()
    _bind(server)

    _unknown_on_both(server)
    assert {older, newer} <= _rows(server)
    assert (server.job_dir(older) / "receipt.json").is_file()


def test_a_build_another_host_ran_is_unknown_as_jobs_result_refuses_it(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: a build through a provider process and a fresh service; nightly. The same intact files, read after
    the host's name changed, as a synced project or a renamed machine shows them (fix1 review P0 4)."""
    _at(server, "parts", CREDITED)
    job_id = _built(server)
    assert _guided(server) == ("pass", [])
    name = socket.gethostname()
    monkeypatch.setattr(socket, "gethostname", lambda: f"{name}-renamed")
    server.restart()
    _bind(server)

    result = server.call("jobs.result", {"job_id": job_id})

    assert (result["status"], [each["code"] for each in result.get("findings", [])]) == (
        "error",
        ["jobs.unverifiable"],
    ), result
    _unknown_on_both(server)


def test_a_journal_an_earlier_build_wrote_opens_and_its_rows_have_no_order_until_a_new_build(
    server: Server,
) -> None:
    """Over 1 s: two builds through a provider process; nightly. A journal with no admission table, as an earlier
    build or the handoff from the state database leaves one, still opens; its build has no admission order, so it is
    unknown, and a new build is ordered after it (bhn-ni4ib.9 fix2)."""
    _at(server, "parts", CREDITED)
    _built(server)
    assert _guided(server) == ("pass", [])
    server.close()
    with sqlite3.connect(_database(server)) as journal:
        journal.execute("DROP TABLE job_admissions")
    server.start()
    _bind(server)
    assert server.service is not None and server.service.journal_off_reason is None

    assert _guided(server) == ("unknown", UNMET)
    _built(server)
    assert _guided(server) == ("pass", [])


def test_a_project_moved_since_its_version_was_saved_reads_no_build_from_before_the_move(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: a save, a build through a provider process and a second server; nightly. The project's .benchhand
    moves with it, so its journal and job directories do too (review r1 P1 3). The project is named, so its build
    is whole only with its FreeCAD document, which is exported as ``api/test_build_tools.py`` exports it."""
    export_documents(monkeypatch)
    project = world(tmp_path, subfolder="hw/lamp-fdm", lamp=True)  # the name the exported document is under
    version = saved(project.save("the lamp")).version
    first = make_server(tmp_path, project, version, wrong="measured")
    try:
        _at(first, "parts", CREDITED)
        _built(first)
        assert _guided(first) == ("pass", [])
    finally:
        first.close()
    moved = project.folder.parent / "moved"
    os.rename(project.folder, moved)
    relocated = open_project(moved, relocate=True)
    assert isinstance(relocated, Opened) and relocated.project_path == "hw/moved", relocated
    fresh = Server(tmp_path, moved, version).start()
    try:
        _bind(fresh)
        assert fresh.service is not None
        facts = read_facts(
            moved, relocated.project_id, relocated.project_path, "parts", build_reader(Port(fresh.service))
        )

        assert not isinstance(facts, list), facts
        assert facts.activation["version"]["name"] == version
        assert "build" not in facts.activation and "build" in facts.unknown
        _unknown_on_both(fresh)
    finally:
        fresh.close()


def _rewrite_checks(server: Server, job_id: str, change: Callable[[dict[str, Any]], None]) -> None:
    """Change the build's ``checks.json`` with ``change``, and its receipt's ``checks_sha256`` to match, so its
    evidence still holds."""
    folder = server.job_dir(job_id)
    document = json.loads((folder / "checks.json").read_bytes())
    change(document)
    data = json.dumps(document).encode()
    (folder / "checks.json").write_bytes(data)
    receipt = json.loads((folder / "receipt.json").read_bytes())
    receipt["checks_sha256"] = hashlib.sha256(data).hexdigest()
    (folder / "receipt.json").write_text(json.dumps(receipt))


def _outputs_fail(document: dict[str, Any]) -> None:
    for row in document["checks"]:
        if row["check"] == "outputs_present":
            row["status"] = "fail"


_LEGACY_STRENGTH = {
    "milestone": "build",
    "check": "fea.strength",
    "subject": "BEAM-0001/tip",
    "status": "pass",
    "measured": {"quantity": "safety_factor", "value": 4.0, "unit": "dimensionless"},
    "message": "BEAM-0001/tip: safety factor 4, 40 MPa over the largest von Mises stress 10 MPa",
}
"""The whole-part strength pass a build before bead bhn-1n1pz published."""
_LEGACY_PASS = (
    'build.checks.exists(c, c.check == "fea.strength" && c.subject == "BEAM-0001/tip" && c.status == "pass")'
)


def _legacy_strength(document: dict[str, Any]) -> None:
    document["checks"].append(dict(_LEGACY_STRENGTH))


def test_a_whole_part_strength_pass_an_older_build_published_reads_as_unknown_never_pass(
    server: Server,
) -> None:
    """Over 1 s: a build through a provider process. The review's P0 (bead bhn-1n1pz, r1): the newest build's
    receipted checks hold an old ``fea.strength`` pass of 4.0; the build fact keeps the row, as ``unknown``, and a
    condition asking for that pass is unmet. The receipted bytes stay as they were."""
    job_id = _built(server)
    _rewrite_checks(server, job_id, _legacy_strength)
    stored = (server.job_dir(job_id) / "checks.json").read_bytes()
    _at(server, "parts", _LEGACY_PASS)

    guided = server.call("flow.guide", {})
    assert _own(guided, _LEGACY_PASS) == ("fail", UNMET)
    # The guide names the limitation as info, with no action: no rebuild clears regional strength only.
    regional = [each for each in guided["findings"] if each["code"] == "fea.strength_regional"]
    assert [(each["severity"], each["subject"], "action" in each) for each in regional] == [
        ("info", "BEAM-0001/tip", False)
    ]
    assert regional[0]["message"].startswith(
        "the analysis judges strength only away from the held and loaded faces"
    )
    opened = open_project(server.folder)
    assert isinstance(opened, Opened), opened
    assert server.service is not None
    facts = read_facts(
        server.folder, opened.project_id, opened.project_path, "parts", build_reader(Port(server.service))
    )
    assert not isinstance(facts, list), facts
    rows = [each for each in facts.activation["build"]["checks"] if each["subject"] == "BEAM-0001/tip"]
    assert rows == [
        {
            "check": "fea.strength",
            "subject": "BEAM-0001/tip",
            "status": "unknown",
            "reason": "fea.strength_regional",
        }
    ]
    # Regional strength only is a stated limitation, so the guide gives it as info with no rebuild to clear it.
    held = [each for each in facts.limitations if each.subject == "BEAM-0001/tip"]
    assert [(each.code, each.severity.value, each.action) for each in held] == [
        ("fea.strength_regional", "info", None)
    ]
    assert (server.job_dir(job_id) / "checks.json").read_bytes() == stored


_HEAD, _LINK = "LMP-0004", "LMP-0003"
"""The lamp's head, an FDM part whose record states no infill, and its upper link, an existing aluminium part."""


def _legacy_bounds(document: dict[str, Any]) -> None:
    """The rows a build before PR #1817 published: an unbounded stiffness pass and a mass pass on the head's nominal
    solid mass, beside a bounded stiffness pass and the solid link's mass pass."""
    dropped = {("mass_target", _HEAD), ("mass_target", _LINK)}
    rows = [each for each in document["checks"] if (each["check"], each["subject"]) not in dropped]
    stiffness = {
        "milestone": "build",
        "check": "fea.stiffness",
        "status": "pass",
        "message": "stiffness passed",
    }
    bounded = {
        "limit": {"quantity": "displacement", "comparison": "at_most", "value": 5, "unit": "mm"},
        "measured": {"quantity": "displacement", "value": 1.5, "unit": "mm"},
    }
    mass = {"milestone": "build", "check": "mass_target", "status": "pass", "message": "mass passed"}
    document["checks"] = [
        *rows,
        {**stiffness, "subject": f"{_HEAD}/drop"},
        {**stiffness, **bounded, "subject": f"{_LINK}/drop"},
        {**mass, "subject": _HEAD, "measured": {"quantity": "mass", "value": 58.2, "unit": "g"}},
        {**mass, "subject": _LINK, "measured": {"quantity": "mass", "value": 138, "unit": "g"}},
    ]


def test_an_older_build_s_unbounded_passes_read_as_unknown_in_the_build_facts(server: Server) -> None:
    """Over 1 s: a build through a provider process. The review's P1 (PR #1817 r1): the build facts read a kept
    build through the credit policy ``release.prepare`` and the saved preview use, judged against the version's
    ``part.toml`` files: an unbounded stiffness pass is ``limit.missing`` and a mass pass on a part that doesn't print
    solid is ``mass.upper_bound``, while the bounded pass and the solid part's pass stay passes."""
    job_id = _built(server)
    _rewrite_checks(server, job_id, _legacy_bounds)
    _bind(server)
    opened = open_project(server.folder)
    assert isinstance(opened, Opened), opened
    assert server.service is not None
    facts = read_facts(
        server.folder, opened.project_id, opened.project_path, "parts", build_reader(Port(server.service))
    )
    assert not isinstance(facts, list), facts
    rows = {
        (each["check"], each["subject"]): (each["status"], each.get("reason"))
        for each in facts.activation["build"]["checks"]
    }
    assert rows[("fea.stiffness", f"{_HEAD}/drop")] == ("unknown", "limit.missing")
    assert rows[("mass_target", _HEAD)] == ("unknown", "mass.upper_bound")
    assert rows[("fea.stiffness", f"{_LINK}/drop")] == ("pass", None)
    assert rows[("mass_target", _LINK)] == ("pass", None)


_LINK_MASS_UNKNOWN = (
    f'build.checks.exists(c, c.check == "mass_target" && c.subject == "{_LINK}" && c.status == "unknown" && '
    'has(c.reason) && c.reason == "mass.record_missing")'
)
"""An own condition that holds only when the solid link's mass pass is withheld for want of its part record."""


def test_a_mass_pass_with_no_part_record_to_judge_it_reads_unknown_in_the_guide(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: a build through a provider process. Bead bhn-aal4t: when the version commit a kept build names can't
    be resolved to its part records, a mass_target pass can't be told to be no upper bound, so flow.guide reads it
    ``unknown`` with ``mass.record_missing``, never a pass."""
    _at(server, "parts", _LINK_MASS_UNKNOWN)
    job_id = _built(server)
    _rewrite_checks(server, job_id, _legacy_bounds)
    monkeypatch.setattr(build_evidence, "committed_version", lambda _root, _commit: None)

    assert _guided(server, _LINK_MASS_UNKNOWN) == ("pass", [])


def _made_once(job_id: str) -> Callable[[], str]:
    """The next parent job's id ``job_id``; every later id, its children's, is a real one."""
    real = service_journal.new_ulid
    taken: list[str] = []

    def made_id() -> str:
        if taken:
            return real()
        taken.append(job_id)
        return job_id

    return made_id


_PASSES = 'build.checks.exists(c, c.check == "outputs_present" && c.status == "pass")'
"""A condition only the older build's rewritten checks pass."""


def test_two_builds_started_in_the_same_millisecond_are_ordered_by_their_admission(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: two builds through a provider process; nightly. The older build's id sorts above the newer's within
    their millisecond, and the older's checks are rewritten to fail the condition, so only the newer's pass it: the
    newer, admitted last, is the one read (review r1 P1 4, fix1 review P0 2). Both are whole builds, whose
    ``outputs_present`` passes (PR #1381)."""
    made = new_ulid()[:10]
    _at(server, "parts", _PASSES)
    monkeypatch.setattr(service_journal, "new_ulid", _made_once(f"{made}{'Z' * 16}"))
    older = _built(server)
    monkeypatch.setattr(service_journal, "new_ulid", _made_once(f"{made}{'0' * 16}"))
    newer = _built(server)
    assert (older, newer) == (f"{made}{'Z' * 16}", f"{made}{'0' * 16}")
    _rewrite_checks(server, older, _outputs_fail)

    assert _guided(server, _PASSES) == ("pass", [])


def test_a_later_failed_build_with_an_earlier_clock_than_the_passing_one_is_never_passed_over(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: two builds through a provider process; nightly. A clock stepped back between them gives the later
    build, which fails, an id of an earlier millisecond than the passing build's (fix1 review P0 2)."""
    made = new_ulid()[:9]
    _at(server, "parts", _PASSES)
    monkeypatch.setattr(service_journal, "new_ulid", _made_once(f"{made}Z{'0' * 16}"))
    _built(server)
    assert _guided(server, _PASSES) == ("pass", [])
    monkeypatch.setattr(service_journal, "new_ulid", _made_once(f"{made}0{'0' * 16}"))
    _failed_newer(server)

    assert _guided(server, _PASSES) == ("unknown", UNMET)


def _two_outputs(server: Server, job_id: str) -> tuple[Path, Path]:
    receipt = json.loads((server.job_dir(job_id) / "receipt.json").read_bytes())
    first, second = (server.job_dir(job_id) / row["role"] for row in receipt["outputs"][:2])
    return first, second


def _raced[T](monkeypatch: pytest.MonkeyPatch, first: Path, second: Path) -> Callable[[Callable[[], T]], T]:
    """Set ``second`` aside, and make a read of ``first`` unlink it and put ``second`` back exactly, so the two
    receipt-listed outputs never stand together. Returns the runner of one call in that scene, which sets it again
    once the call returned."""
    aside, kept = second.with_name("second-aside"), first.with_name("first-kept")
    os.rename(second, aside)
    real = outputs._digest

    def digest(fd: int, limit: int) -> tuple[str, int]:
        if aside.exists() and first.exists() and os.fstat(fd).st_ino == first.stat().st_ino:
            os.link(first, kept)
            first.unlink()
            os.rename(aside, second)
        return real(fd, limit)

    def run(call: Callable[[], T]) -> T:
        try:
            return call()
        finally:
            if kept.exists():
                os.rename(kept, first)
            if second.exists():
                os.rename(second, aside)

    monkeypatch.setattr(outputs, "_digest", digest)
    return run


def test_outputs_that_never_stood_together_give_no_credit(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: a build through a provider process; nightly. An ordinary concurrent restore removes the first output
    once it is opened and restores the second before it is: the shared check measures each one as its receipt names
    it, and still gives no credit (review r1 P1 5)."""
    _at(server, "parts", CREDITED)
    job_id = _built(server)
    assert _guided(server) == ("pass", [])
    run = _raced(monkeypatch, *_two_outputs(server, job_id))

    result = run(lambda: server.call("jobs.result", {"job_id": job_id}))
    guided = run(lambda: _guided(server))

    assert (result["status"], [each["code"] for each in result.get("findings", [])]) == (
        "error",
        ["build.evidence_missing"],
    ), result
    assert guided == ("unknown", UNMET)


def _swapped[T](
    monkeypatch: pytest.MonkeyPatch, first: Path, document: Path, replacement: bytes | None
) -> Callable[[Callable[[], T]], T]:
    """Make the read of the receipt-listed output ``first`` replace ``document`` atomically with ``replacement``, or
    remove it for None, once per call. Returns the runner of one call in that scene, which puts ``document`` back
    as it was once the call returned."""
    kept, staged = document.with_name(f"{document.name}-kept"), document.with_name(f"{document.name}-new")
    armed: list[bool] = []
    real = outputs._digest

    def digest(fd: int, limit: int) -> tuple[str, int]:
        if armed and os.fstat(fd).st_ino == first.stat().st_ino:
            armed.clear()
            if replacement is None:
                document.unlink()
            else:
                staged.write_bytes(replacement)
                os.replace(staged, document)
        return real(fd, limit)

    def run(call: Callable[[], T]) -> T:
        os.link(document, kept)
        armed.append(True)
        try:
            return call()
        finally:
            armed.clear()
            os.replace(kept, document)

    monkeypatch.setattr(outputs, "_digest", digest)
    return run


def _outputs_pass(document: dict[str, Any]) -> None:
    for row in document["checks"]:
        if row["check"] == "outputs_present":
            row["status"] = "pass"
            row.pop("findings", None)


def _other_checks(folder: Path) -> bytes:
    document = json.loads((folder / "checks.json").read_bytes())
    _outputs_pass(document)
    return json.dumps(document).encode()


@pytest.mark.parametrize(
    ("name", "replacement"),
    [("receipt.json", None), ("checks.json", _other_checks)],
    ids=["a receipt withdrawn", "a checks.json replaced"],
)
def test_a_receipt_or_checks_changed_while_the_outputs_are_read_give_no_credit(
    server: Server, monkeypatch: pytest.MonkeyPatch, name: str, replacement: Callable[[Path], bytes] | None
) -> None:
    """Over 1 s: a build through a provider process; nightly. The receipt and the checks document are part of the
    shared recheck with the outputs: one withdrawn, as a build's own rollback does, or replaced once it was read
    and before the outputs are, gives no credit on jobs.result or a condition (bhn-0yt90, #1195 fix1 review P0 5)."""
    _at(server, "parts", CREDITED)
    job_id = _built(server)
    assert _guided(server) == ("pass", [])
    folder = server.job_dir(job_id)
    first, _ = _two_outputs(server, job_id)
    run = _swapped(monkeypatch, first, folder / name, None if replacement is None else replacement(folder))

    result = run(lambda: server.call("jobs.result", {"job_id": job_id}))
    guided = run(lambda: _guided(server))

    assert (result["status"], [each["code"] for each in result.get("findings", [])]) == (
        "error",
        ["build.evidence_missing"],
    ), result
    assert guided == ("unknown", UNMET)
    assert _guided(server) == ("pass", [])  # the files put back, the same build is credited again


def test_a_build_another_service_admits_while_the_evidence_is_read_is_the_newest(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: a build through a provider process; nightly. Once the credited build's evidence holds, the attempt
    is selected again: another service's build of the version, admitted meanwhile and still running, is the newest,
    so the older build is no longer read (bhn-0yt90, #1195 fix1 review P0 6)."""
    _at(server, "parts", CREDITED)
    _built(server)
    assert _guided(server) == ("pass", [])
    other = JobService(server.folder, grace_seconds=0.2)
    started: list[str] = []
    real = build_facts.credited_checks

    def credited(*args: Any) -> Any:
        found = real(*args)
        if not started:
            start = JobStart(
                tool="model.build",
                arguments={"version": server.version},
                spec=JobSpec(PARENT_KIND, python("import time; time.sleep(600)")),
                finaliser=EMPTY_RESULT,
            )
            started.append(other.start(start).job_id)
        return found

    monkeypatch.setattr(build_facts, "credited_checks", credited)
    try:
        assert _guided(server) == ("unknown", UNMET)
        assert len(started) == 1
    finally:
        for job_id in started:
            other.cancel(job_id)
        other.close()


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes a read-only file")
def test_a_build_a_session_with_its_journal_off_would_launch_is_refused_and_the_older_build_stays_credited(
    server: Server,
) -> None:
    """Over 1 s: a build through a provider process; nightly. Session R credits build A. Session W opens while the
    jobs database is read-only, so its journal is off for good, even once the cause clears. W's unkeyed build of the
    version would run with no admission any reader orders by, so R would still credit A while it ran: it is
    refused with ``jobs.journal_unavailable`` before anything launches, and no row exists for it (bhn-0yt90, #1377
    r1 P0)."""
    _at(server, "parts", CREDITED)
    _built(server)
    assert _guided(server) == ("pass", [])
    database = _database(server)
    rows_before = sqlite3.connect(database).execute("SELECT job_id FROM jobs").fetchall()
    database.chmod(0o444)
    launched: list[str] = []

    def launcher(launch: Any) -> Any:
        launched.append(launch.job_id)
        raise RuntimeError("a build this test never runs")

    build = JobStart(
        tool="model.build",
        arguments={"version": server.version},
        spec=WorkSpec(kind=PARENT_KIND, launcher=launcher),
        finaliser=EMPTY_RESULT,
    )
    try:
        writer = JobService(server.folder, grace_seconds=0.2)
    finally:
        database.chmod(0o644)  # the cause clears, and the writer's journal stays off
    with writer:
        assert writer.journal_off_reason is JournalOffReason.read_only
        outcome = start_job(writer, build)

    assert isinstance(outcome, Refused), outcome
    assert (outcome.status.value, outcome.code) == ("refused", JOURNAL_UNAVAILABLE)
    assert launched == []
    assert sqlite3.connect(database).execute("SELECT job_id FROM jobs").fetchall() == rows_before
    assert _guided(server) == ("pass", [])  # no build of the version ran, so A is still the newest


def test_a_kept_result_nested_past_the_decoder_s_limit_is_unknown_never_an_error(server: Server) -> None:
    """Over 1 s: a build through a provider process; nightly. The kept result is under its byte cap (review r1 P1
    6)."""
    _at(server, "parts", CREDITED)
    job_id = _built(server)
    assert _guided(server) == ("pass", [])
    kept = server.folder / ".benchhand" / "logs" / "jobs" / f"{job_id}.result.json"
    kept.write_bytes(b'{"payload":' + b"[" * 200_000 + b"]" * 200_000 + b"}")

    _unknown_on_both(server)


def test_a_project_folder_gone_at_the_evidence_read_is_unknown_never_an_error(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: a build through a provider process; nightly. The folder is inspected as a project, then its open for
    the job directory finds it gone (review r1 P1 6)."""
    _at(server, "parts", CREDITED)
    _built(server)
    assert _guided(server) == ("pass", [])
    real_open, real_folder = os.open, build_evidence._job_folder

    def gone(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if kwargs.get("dir_fd") is None and Path(path) == server.folder:
            raise FileNotFoundError(errno.ENOENT, "gone")
        return real_open(path, flags, *args, **kwargs)

    def job_folder(root: Path, job_id: str) -> int:
        monkeypatch.setattr(os, "open", gone)
        try:
            return real_folder(root, job_id)
        finally:
            monkeypatch.setattr(os, "open", real_open)

    monkeypatch.setattr(build_evidence, "_job_folder", job_folder)

    assert _guided(server) == ("unknown", UNMET)


def test_a_succeeded_build_whose_evidence_is_gone_is_unknown_never_met(server: Server) -> None:
    """Over 1 s: a build through a provider process; nightly."""
    _at(server, "parts", CREDITED)
    job_id = _built(server)
    assert _guided(server) == ("pass", [])
    (server.job_dir(job_id) / "step" / "product.step").unlink()

    assert _guided(server) == ("unknown", UNMET)


def test_a_receipt_the_journal_records_no_succeeded_build_for_is_no_build(server: Server) -> None:
    """Over 1 s: a direct build; nightly. A job directory with a whole build that no ``model.build`` job of the
    journal made, as a crash before the journal's final write leaves one: no build is read from it."""
    opened = open_project(server.folder)
    assert isinstance(opened, Opened), opened
    done = build_version(opened, FakeKernel(), BuildCall(server.version, new_ulid()))
    assert isinstance(done, BuildDone) and not done.failed, done
    assert (done.job.folder / "receipt.json").is_file()
    _at(server, "parts", CREDITED)

    assert _guided(server) == ("unknown", UNMET)
    _built(server)
    assert _guided(server) == ("pass", [])


def _store_lock(server: Server) -> Path:
    opened = open_project(server.folder)
    assert isinstance(opened, Opened), opened
    site = handle_site(opened)
    assert not isinstance(site, Finding), site
    return site.store.common_dir / STORE_LOCK_FOLDER / f"{opened.project_id}{STORE_LOCK_SUFFIX}"


def test_flow_advance_starts_the_job_service_before_it_takes_the_store_lock(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lazily started job service may take the store lock at its start, to remove a stale job directory, so
    flow.advance reaches it before the move takes that lock, never inside it (review r1 P2 7)."""
    _at(server, "parts", CREDITED)
    lock = _store_lock(server)
    free: list[bool] = []
    real = Port.run

    def run[T](self: Port, operation: Callable[[Any], T], /) -> T:
        if not free:
            with lock.open("a+b") as handle:
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    free.append(False)
                else:
                    fcntl.flock(handle, fcntl.LOCK_UN)
                    free.append(True)
        return real(self, operation)

    monkeypatch.setattr(Port, "run", run)

    advanced = server.call("flow.advance", {"op_id": new_ulid(), "to": "detail"})

    assert advanced["status"] == "ok", advanced
    assert free == [True]


def test_a_build_at_concept_runs_and_no_reply_refuses_anything_for_a_condition(server: Server) -> None:
    """Over 1 s: a build through a provider process; nightly. model.build is never checked against the stage."""
    _at(server, "concept")

    started = server.call("model.build", {"version": server.version})

    assert (started["status"], started.get("findings", [])) == ("pending", [])
    assert server.finished(started["job"]["job_id"])["payload"]["status"] == "succeeded"
    guided = server.call("flow.guide", {})
    assert (guided["status"], guided["payload"]["stage"]) == ("ok", "concept")
