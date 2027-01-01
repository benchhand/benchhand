# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``release.approve`` fills ``by`` from the user's configured name, then git's ``user.name``, through the shipped
chain on the ``mcp`` surface (bead ``bhn-41rth``): a configured name, the git fallback, neither (refused, naming both
places) and an explicit ``by`` that overrides both. ``release.prepare`` names the same approver beside the gate view,
outside the digest, so the agent confirms it with the user instead of asking; a call that omits ``by`` echoes that
approver as ``approver``, and is refused, writing nothing, when it doesn't or when the name has changed since.

The bracket's gate view fits whole, so each approval is of a view the session was served. About 5 s: one build."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from typing import Any

import pytest
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig, UserSettings
from benchhand_contracts.models.release.view_schema import ReleaseView
from benchhand_core.envelope.limits import RESULT_BOUND_BYTES
from benchhand_core.release.approve import APPROVAL_MISSING, APPROVER_UNCONFIRMED
from benchhand_core.release.view import Prepared, prepare
from git_support import plain_git
from release.test_release_sheet import _bracket

from api.test_build_tools import HostInputs
from api.test_release_view_bound import Built, _approval, _codes, _pending, _server

pytestmark = pytest.mark.usefixtures(plain_git.__name__)

CONFIGURED = "Ada Lovelace"
FROM_GIT = "Grace Hopper"


@pytest.fixture(scope="module")
def bracket(tmp_path_factory: pytest.TempPathFactory) -> Built:
    tmp_path = tmp_path_factory.mktemp("approver")
    project, version, _ = _bracket(tmp_path, "bracket-coupon")
    return Built(project, version, tmp_path)


def _git_name(built: Built, name: str | None) -> None:
    """Set git's ``user.name`` of the project's repository, or remove it."""
    args = ["--unset-all", "user.name"] if name is None else ["user.name", name]
    done = subprocess.run(
        ["git", "-C", str(built.project.root), "config", "--local", *args],
        capture_output=True,
        check=False,
    )
    assert done.returncode in (0, 5), done.stderr  # 5: there was no name to remove


def _configured(monkeypatch: pytest.MonkeyPatch, name: str | None) -> None:
    """The server's configuration holds ``[user] name = name``, or no user table."""
    user = None if name is None else UserSettings(name=name)
    monkeypatch.setattr(HostInputs, "config", lambda _self: BenchhandConfig(user=user))


def _approved(
    built: Built, *, between: Callable[[], None] | None = None, echo: bool = True, **changed: Any
) -> dict[str, Any]:
    """``release.approve`` of the bracket's view over the chain, with ``by`` left out unless ``changed`` gives it,
    and the approver ``release.prepare`` named echoed unless ``echo`` is False. ``between`` runs after the prepare
    and before the approval, in the same session."""
    expected = prepare(built.project.open(), built.version)
    assert isinstance(expected, Prepared), expected
    with _server(built, RESULT_BOUND_BYTES) as server:
        served = server.call("release.prepare", {"version": built.version})
        assert served["status"] == "ok" and "truncated" not in served, served
        approval = _approval(
            built.version,
            served["payload"]["view_sha256"],
            ReleaseView.model_validate(served["payload"]["view"]),
        )
        del approval["by"]
        if echo and "approver" in served["payload"]:
            approval["approver"] = served["payload"]["approver"]
        if between is not None:
            between()
        return server.call("release.approve", approval | changed)


def _given(answer: dict[str, Any]) -> tuple[str, str]:
    assert (answer["status"], _codes(answer)) == ("ok", []), answer
    given = answer["payload"]["approval"]["approval"]
    return given["by"], given["by_source"]


def test_a_call_with_no_by_takes_the_configured_name_over_gits(
    bracket: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configured(monkeypatch, CONFIGURED)
    _git_name(bracket, FROM_GIT)

    assert _given(_approved(bracket)) == (CONFIGURED, "config")


def test_a_call_with_no_by_and_no_configured_name_takes_gits_user_name(
    bracket: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configured(monkeypatch, None)
    _git_name(bracket, FROM_GIT)

    assert _given(_approved(bracket)) == (FROM_GIT, "git")


def test_a_call_with_no_by_and_no_name_anywhere_is_refused_naming_both_places_and_writes_nothing(
    bracket: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configured(monkeypatch, None)
    _git_name(bracket, None)
    before = _pending(bracket)

    refused = _approved(bracket)

    assert (refused["status"], _codes(refused)) == ("refused", [APPROVAL_MISSING]), refused
    message = refused["findings"][0]["message"]
    assert "[user]" in message and "git config user.name" in message
    assert "payload" not in refused and _pending(bracket) == before


def test_an_explicit_by_overrides_the_configured_name_and_gits(
    bracket: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configured(monkeypatch, CONFIGURED)
    _git_name(bracket, FROM_GIT)

    assert _given(_approved(bracket, by="Sjors")) == ("Sjors", "call")


def test_the_approved_manifest_records_where_the_name_came_from(
    bracket: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configured(monkeypatch, CONFIGURED)
    approved = _approved(bracket)

    assert _given(approved) == (CONFIGURED, "config")
    stored = subprocess.run(
        [
            "git",
            "-C",
            str(bracket.project.root),
            "show",
            f"{approved['payload']['pending_commit']}:manifest.json",
        ],
        capture_output=True,
        check=True,
        text=True,
    ).stdout
    given = json.loads(stored)["approval"]
    assert (given["by"], given["by_source"]) == (CONFIGURED, "config")


def test_a_call_with_no_by_that_doesn_t_echo_the_approver_is_refused_and_writes_nothing(
    bracket: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configured(monkeypatch, CONFIGURED)
    before = _pending(bracket)

    refused = _approved(bracket, echo=False)

    assert (refused["status"], _codes(refused)) == ("refused", [APPROVER_UNCONFIRMED]), refused
    assert "payload" not in refused and _pending(bracket) == before


def test_a_name_that_changed_after_the_prepare_is_refused_until_the_user_confirms_the_new_one(
    bracket: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configured(monkeypatch, None)
    _git_name(bracket, "Ada")
    before = _pending(bracket)

    refused = _approved(bracket, between=lambda: _git_name(bracket, "Grace"))

    assert (refused["status"], _codes(refused)) == ("refused", [APPROVER_UNCONFIRMED]), refused
    assert "payload" not in refused and _pending(bracket) == before
    message = refused["findings"][0]["message"]
    assert "Grace" in message and "git" in message  # names the approver now in force, for the re-confirmation

    assert _given(_approved(bracket)) == ("Grace", "git")


@pytest.mark.parametrize(
    ("configured", "git_name", "shown"),
    [
        pytest.param(CONFIGURED, FROM_GIT, {"name": CONFIGURED, "source": "config"}, id="configured"),
        pytest.param(None, FROM_GIT, {"name": FROM_GIT, "source": "git"}, id="git"),
        pytest.param(None, None, None, id="neither"),
    ],
)
def test_release_prepare_shows_the_approver_beside_a_view_its_digest_doesn_t_cover(
    bracket: Built,
    monkeypatch: pytest.MonkeyPatch,
    configured: str | None,
    git_name: str | None,
    shown: dict[str, str] | None,
) -> None:
    _configured(monkeypatch, configured)
    _git_name(bracket, git_name)
    expected = prepare(bracket.project.open(), bracket.version)
    assert isinstance(expected, Prepared), expected

    with _server(bracket, RESULT_BOUND_BYTES) as server:
        answer = server.call("release.prepare", {"version": bracket.version})

    assert answer["status"] == "ok", answer
    assert answer["payload"].get("approver") == shown
    assert answer["payload"]["view_sha256"] == expected.view_sha256
