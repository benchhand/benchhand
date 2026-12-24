# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The build facts of the advisory flow engine through the shipped registry, wiring and chain on the ``mcp`` surface
of a v8 server, with a real job service and the real provider host (design-v8.7 §5 Flow graph and §5 Build; §14
M3.8; bead bhn-ni4ib.9).

A condition of flow.toml that reads ``build`` sees M3.7's results for the newest version: the checks of the latest
``model.build`` job the journal records as succeeded for its commit, read from its job directory once its receipt,
its checks and its outputs hold. A build that is absent, of an older version, not credited by the journal, or whose
evidence is gone leaves ``build`` out, so the condition is ``unknown`` with its reason, never met. The project is
lamp-fdm, saved once, and its kernel the fixture provider of ``api/test_build_tools.py``, whose build gives
``outputs_present`` a ``fail`` (no report or viewer), so every shipped build condition over a credited build reads
``fail`` with no reason, and over no build ``unknown``."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.flow.advisory import read_facts
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.ulid import new_ulid
from benchhand_core.tools.build_facts import build_reader
from kernel.test_build_job import FakeKernel
from project.save_support import World, saved, world

from api.test_build_tools import KNUCKLE, Port, Server, make_server

BUILT = 'build.checks.size() > 0 && build.checks.all(c, c.status == "pass")'
"""The shipped condition out of ``parts`` that reads the newest version's build."""
NO_BUILD = "it reads build, and no build of the newest version {version} is credited: none succeeded with its evidence"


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


def _at(server: Server, stage: str) -> None:
    """Put the project at ``stage`` and bind the server's session to it with ``project.open``."""
    with (server.folder / "benchhand.toml").open("a", encoding="utf-8") as settings:
        settings.write(f'\n[flow]\nstage = "{stage}"\n')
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


def _checks(server: Server, job_id: str) -> list[dict[str, Any]]:
    rows = json.loads((server.job_dir(job_id) / "checks.json").read_bytes())["checks"]
    return [{key: row[key] for key in ("check", "subject", "status")} for row in rows]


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


def test_a_newer_failed_build_of_the_newest_version_leaves_its_latest_succeeded_build_read(
    server: Server,
) -> None:
    """Over 1 s: a build through a provider process; nightly."""
    _built(server)
    failed = server.build({"version": server.version, "kernel": "build123d"})
    assert server.finished(failed)["payload"]["status"] == "failed"
    _at(server, "parts")

    assert _build_condition(server.call("flow.guide", {})) == ("fail", None)


def test_a_build_of_an_older_version_never_stands_in_for_the_newest_version_s(
    server: Server, lamp: World
) -> None:
    """Over 1 s: a build through a provider process and a second save; nightly."""
    _built(server)
    part = lamp.folder / KNUCKLE
    part.write_text(part.read_text().replace("knuckle_r = 9.0", "knuckle_r = 9.5"))
    newest = saved(lamp.save("a larger knuckle")).version
    _at(server, "parts")

    assert _build_condition(server.call("flow.guide", {})) == ("unknown", NO_BUILD.format(version=newest))


def test_a_succeeded_build_whose_evidence_is_gone_is_unknown_never_met(server: Server) -> None:
    """Over 1 s: a build through a provider process; nightly."""
    job_id = _built(server)
    (server.job_dir(job_id) / "step" / "product.step").unlink()
    _at(server, "parts")

    result, reason = _build_condition(server.call("flow.guide", {}))

    assert result == "unknown"
    assert reason == (
        f"it reads build, and no build of the newest version {server.version} is credited: the build job {job_id} "
        "is credited with no build: its output step/product.step isn't the file its receipt names"
    )


def test_a_receipt_the_journal_records_no_succeeded_build_for_is_no_build(server: Server) -> None:
    """A job directory with a whole build that no ``model.build`` job of the journal made, as a crash before the
    journal's final write leaves one: no build is read from it."""
    opened = open_project(server.folder)
    assert isinstance(opened, Opened), opened
    done = build_version(opened, FakeKernel(), BuildCall(server.version, new_ulid()))
    assert isinstance(done, BuildDone) and not done.failed, done
    assert (done.job.folder / "receipt.json").is_file()
    _at(server, "parts")

    assert _build_condition(server.call("flow.guide", {})) == (
        "unknown",
        NO_BUILD.format(version=server.version),
    )


def test_a_build_at_concept_runs_and_no_reply_refuses_anything_for_a_condition(server: Server) -> None:
    """Over 1 s: a build through a provider process; nightly. model.build is never checked against the stage."""
    _at(server, "concept")

    started = server.call("model.build", {"version": server.version})

    assert (started["status"], started.get("findings", [])) == ("pending", [])
    assert server.finished(started["job"]["job_id"])["payload"]["status"] == "succeeded"
    guided = server.call("flow.guide", {})
    assert (guided["status"], guided["payload"]["stage"]) == ("ok", "concept")
