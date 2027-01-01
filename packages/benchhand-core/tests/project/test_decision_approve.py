# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``record.approve_decision`` through the installed server's chain, and the status a reader takes from a decision
(design-v8.7 §5 Decisions, step 6 and Reading a status; O18; bead bhn-gp6tx.13) [C-13].

Only the user's approval, bound to the digest ``record.read`` returned and to the status they chose, makes a
decision ``accepted`` or ``rejected``. An edit after it, or a status other than the approved one, reads as
``proposed`` with ``references: warn``, in the save checks and in the entities a save derives."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from benchhand_core.project.checks.run import check_project
from benchhand_core.project.entities import Entities, derive_entities
from benchhand_core.project.ulid import new_ulid
from git_support import git, plain_git

from .decision_support import Inputs, Project, codes, open_project, server, unchanged

pytestmark = pytest.mark.usefixtures(plain_git.__name__)

PATH = "decisions/DR-001-shoulder-pins.md"
FROZEN = "2026-12-23T10:00:00Z"


@pytest.fixture(scope="module")
def run() -> tuple[Inputs, Any]:
    return server()


@pytest.fixture
def project(run: tuple[Inputs, Any], tmp_path: Path) -> Project:
    inputs, chain = run
    project = open_project(inputs, chain, tmp_path)
    project.create("Shoulder pins", body="Pins with a shoulder hold the arm.\n")
    return project


@pytest.fixture(scope="module")
def configured_run() -> tuple[Inputs, Any]:
    """The server of a user whose benchhand.toml says ``[user] name = "Ada Lovelace"``."""
    return server("Ada Lovelace")


@pytest.fixture
def configured(configured_run: tuple[Inputs, Any], tmp_path: Path) -> Project:
    inputs, chain = configured_run
    project = open_project(inputs, chain, tmp_path)
    project.create("Shoulder pins", body="Pins with a shoulder hold the arm.\n")
    return project


def _approval_of(project: Project, digest: str, **arguments: Any) -> dict[str, Any]:
    """Approve DR-001 with no ``by`` unless given, and give the approval the decision's front matter holds."""
    approved = project.approve("DR-001", digest, **{"by": None, **arguments})
    assert approved["status"] == "ok", approved
    return project.front(PATH)["approval"]


def _approved(project: Project, status: str = "accepted") -> dict[str, Any]:
    approved = project.approve("DR-001", project.read(PATH)["decision_sha256"], status=status)
    assert approved["status"] == "ok", approved
    return approved


def _edit(project: Project, old: str, new: str) -> None:
    file = project.folder / PATH
    text = file.read_text(encoding="utf-8")
    assert old in text
    file.write_text(text.replace(old, new, 1), encoding="utf-8")


def _references(project: Project) -> tuple[str, list[str]]:
    """The status of the ``references`` save check and the codes it reports."""
    result = next(found for found in check_project(project.folder) if found.check == "references")
    findings = (result.report or {}).get("findings", [])
    return result.status.value, [finding["code"] for finding in findings]


def _derived_status(project: Project) -> str:
    capture = {
        path.relative_to(project.folder).as_posix(): path.read_bytes()
        for path in [project.folder / "benchhand.toml", *(project.folder / "decisions").iterdir()]
    }
    entities = derive_entities(capture)
    assert isinstance(entities, Entities), entities
    return entities.of_kind("decision")["DR-001"]["status"]


def test_an_approval_with_the_digest_record_read_returned_writes_the_status_and_the_approval(
    project: Project,
) -> None:
    digest = project.read(PATH)["decision_sha256"]

    approved = project.approve("DR-001", digest, by="Sjors", channel="chat", quote="Yes, shoulder pins")

    assert approved["status"] == "ok", approved
    assert (approved["payload"]["status"], approved["payload"]["decision_sha256"]) == ("accepted", digest)
    front = project.front(PATH)
    assert front["status"] == "accepted"
    assert front["approval"] | {"at": FROZEN} == {
        "by": "Sjors",
        "by_source": "call",
        "channel": "chat",
        "quote": "Yes, shoulder pins",
        "at": FROZEN,
        "status": "accepted",
        "decision_sha256": digest,
    }
    assert len(front["approval"]["at"]) == len(FROZEN) and front["approval"]["at"].endswith("Z")
    assert _references(project) == ("pass", [])
    assert _derived_status(project) == "accepted"


@pytest.mark.parametrize(
    ("change", "pointer"),
    [
        pytest.param({"by": "  "}, "/by", id="a-blank-by"),
        pytest.param({"quote": ""}, "/quote", id="a-blank-quote"),
        pytest.param({"channel": "auto"}, "/channel", id="the-channel-auto"),
    ],
)
def test_an_approval_that_names_no_person_is_refused_and_writes_nothing(
    project: Project, change: dict[str, str], pointer: str
) -> None:
    before = unchanged(project.folder)

    refused = project.approve("DR-001", project.read(PATH)["decision_sha256"], **change)

    assert (refused["status"], codes(refused)) == ("error", ["chain.validation.argument_invalid"])
    assert refused["findings"][0]["argument"]["pointer"] == pointer
    assert unchanged(project.folder) == before


def test_a_call_with_no_by_takes_the_configured_name_and_records_it_as_config(
    configured: Project,
) -> None:
    digest = configured.read(PATH)["decision_sha256"]

    approval = _approval_of(configured, digest)

    assert (approval["by"], approval["by_source"]) == ("Ada Lovelace", "config")
    assert _derived_status(configured) == "accepted"


def test_the_configured_name_wins_over_gits_user_name(configured: Project) -> None:
    git(configured.folder, "config", "user.name", "Grace Hopper")

    approval = _approval_of(configured, configured.read(PATH)["decision_sha256"])

    assert (approval["by"], approval["by_source"]) == ("Ada Lovelace", "config")


def test_a_call_with_no_by_and_no_configured_name_takes_gits_user_name_and_records_it_as_git(
    project: Project,
) -> None:
    git(project.folder, "config", "user.name", "Grace Hopper")

    approval = _approval_of(project, project.read(PATH)["decision_sha256"])

    assert (approval["by"], approval["by_source"]) == ("Grace Hopper", "git")
    assert _derived_status(project) == "accepted"


def test_a_call_with_no_by_and_no_name_anywhere_is_refused_naming_both_places_and_writes_nothing(
    project: Project,
) -> None:
    before = unchanged(project.folder)

    refused = project.approve("DR-001", project.read(PATH)["decision_sha256"], by=None)

    assert (refused["status"], codes(refused)) == ("refused", ["decision.approval_missing"])
    message = refused["findings"][0]["message"]
    assert "[user]" in message and "git config user.name" in message
    assert unchanged(project.folder) == before


def test_a_blank_git_user_name_is_no_name(project: Project) -> None:
    git(project.folder, "config", "user.name", " ")

    refused = project.approve("DR-001", project.read(PATH)["decision_sha256"], by=None)

    assert codes(refused) == ["decision.approval_missing"]


def test_an_explicit_by_overrides_the_configured_name_and_gits(configured: Project) -> None:
    git(configured.folder, "config", "user.name", "Grace Hopper")

    approval = _approval_of(configured, configured.read(PATH)["decision_sha256"], by="Sjors")

    assert (approval["by"], approval["by_source"]) == ("Sjors", "call")


def test_a_retry_of_a_stored_approval_returns_its_reply_though_no_name_is_set_now(project: Project) -> None:
    digest = project.read(PATH)["decision_sha256"]
    op_id = new_ulid()
    git(project.folder, "config", "user.name", "Grace Hopper")
    first = project.approve("DR-001", digest, op_id, by=None)
    git(project.folder, "config", "--unset", "user.name")

    again = project.approve("DR-001", digest, op_id, by=None)

    assert again["status"] == "ok" and again["payload"] == first["payload"]


def test_a_digest_taken_before_an_edit_is_decision_stale_and_writes_nothing(project: Project) -> None:
    digest = project.read(PATH)["decision_sha256"]
    _edit(project, "hold the arm", "hold the arm firmly")
    before = unchanged(project.folder)

    refused = project.approve("DR-001", digest)

    assert (refused["status"], codes(refused)) == ("refused", ["decision.stale"])
    assert unchanged(project.folder) == before


def test_a_hand_edit_of_an_accepted_decisions_body_reads_as_proposed_with_approval_stale(
    project: Project,
) -> None:
    """The release and design-freeze guides tell the agent to require both statuses `accepted` and the stored
    approval digest equal to the one `record.read` returns: the raw text alone still says `accepted`."""
    approved = _approved(project)

    _edit(project, "hold the arm", "hold the arm firmly")

    assert _references(project) == ("warn", ["decision.approval_stale"])
    assert _derived_status(project) == "proposed"
    front = project.front(PATH)
    assert (front["status"], front["approval"]["status"]) == ("accepted", "accepted")
    stored = front["approval"]["decision_sha256"]
    assert stored == approved["payload"]["decision_sha256"]
    assert project.read(PATH)["decision_sha256"] != stored


def test_a_hand_typed_accepted_with_no_approval_reads_as_proposed_with_approval_missing(
    project: Project,
) -> None:
    _edit(project, 'status = "proposed"', 'status = "accepted"')

    assert _references(project) == ("warn", ["decision.approval_missing"])
    assert _derived_status(project) == "proposed"


@pytest.mark.parametrize(("approved", "typed"), [("rejected", "accepted"), ("accepted", "rejected")])
def test_a_status_edited_away_from_the_approved_one_reads_as_proposed_with_approval_stale(
    project: Project, approved: str, typed: str
) -> None:
    _approved(project, approved)

    _edit(project, f'status = "{approved}"\ndate', f'status = "{typed}"\ndate')

    assert _references(project) == ("warn", ["decision.approval_stale"])
    assert _derived_status(project) == "proposed"


def test_a_retry_of_an_approval_returns_the_first_reply_and_writes_nothing(project: Project) -> None:
    digest = project.read(PATH)["decision_sha256"]
    op_id = new_ulid()
    first = project.approve("DR-001", digest, op_id)
    before = unchanged(project.folder)

    again = project.approve("DR-001", digest, op_id)

    assert again["payload"] == first["payload"]
    assert unchanged(project.folder) == before


def test_record_read_gives_no_decision_digest_for_a_file_that_is_no_decision(project: Project) -> None:
    read = project.read("benchhand.toml")

    assert "decision_sha256" not in read and len(read["sha256"]) == 64


@pytest.mark.parametrize(
    ("old", "new"),
    [
        pytest.param('by = "Sjors"\n', "", id="no-by"),
        pytest.param('quote = "Yes, go with it"\n', "", id="no-quote"),
        pytest.param('channel = "chat"', 'channel = "auto"', id="the-channel-auto"),
    ],
)
def test_an_approval_its_contract_refuses_earns_no_credit_though_its_digest_and_status_bind(
    project: Project, old: str, new: str
) -> None:
    """A hand edit of the [approval] table alone leaves the content digest and the status as approved: the
    approval breaks its contract, so the decision reads as proposed with references: warn."""
    _approved(project)

    _edit(project, old, new)

    assert _references(project) == ("warn", ["decision.approval_missing"])
    assert _derived_status(project) == "proposed"


def test_a_status_that_is_no_string_reads_as_invalid_input_without_raising(project: Project) -> None:
    _edit(project, 'status = "proposed"', "status = []")
    capture = {
        path.relative_to(project.folder).as_posix(): path.read_bytes()
        for path in [project.folder / "benchhand.toml", *(project.folder / "decisions").iterdir()]
    }

    derived = derive_entities(capture)
    checked = {found.check: found for found in check_project(project.folder)}

    findings = derived.findings
    assert any(finding.code == "record.schema" and finding.path == PATH for finding in findings), findings
    assert checked["schema"].status.value == "fail"
    assert _references(project) == ("pass", [])
