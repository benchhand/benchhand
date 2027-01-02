# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The agent profiles and entry shapes of Codex, OpenCode and Kiro (bead bhn-spbi9): that each profile is a role the
flow names, and what each host's file format needs of what install writes. The end-to-end cases are
``packages/benchhand/tests/test_cli_install_hosts.py``."""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass
from pathlib import Path

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.flow.guide_schema import GuideRequest
from benchhand_contracts.models.harness.install_schema import Harness
from benchhand_core.guide.fragments import GuidePackage, GuideReader
from benchhand_core.guide.service import NoProject, guide
from benchhand_core.harness.agents import PROFILES, Profile, profile_file, render
from benchhand_core.harness.shapes import shape_of
from benchhand_core.middleware.registry import v8_tool_names

ENTRY = {"command": "/x/benchhand", "args": ["mcp"]}


@dataclass
class NoState:
    def read(self) -> NoProject:
        return NoProject(next_actions=[])


@pytest.mark.parametrize("profile", PROFILES, ids=lambda profile: profile.name)
def test_each_profile_is_a_role_the_shipped_flow_names(profile: Profile) -> None:
    """A role the flow doesn't name is refused by ``flow.guide`` (``guide.role_unknown``), so a profile that
    named one would send its agent to a call that fails."""
    name = profile.name
    envelope = guide(
        GuideRequest(role=name),
        NoState(),
        GuideReader(GuidePackage.shipped(), lambda _: None, v8_tool_names()),
    )

    assert [finding.code for finding in envelope.findings] == []
    assert envelope.status is EnvelopeStatus.ok


def test_a_role_the_flow_does_not_name_is_still_refused_so_the_check_above_can_fail() -> None:
    envelope = guide(
        GuideRequest(role="cad-nobody"),
        NoState(),
        GuideReader(GuidePackage.shipped(), lambda _: None, v8_tool_names()),
    )

    assert [finding.code for finding in envelope.findings] == ["guide.role_unknown"]


def test_the_profiles_are_the_seven_roles_with_unique_names() -> None:
    assert [profile.name for profile in PROFILES] == [
        "cad-analyst",
        "cad-clerk",
        "cad-concept-designer",
        "cad-dfm-reviewer",
        "cad-mech-reviewer",
        "cad-part-designer",
        "cad-sourcing-researcher",
    ]


def test_a_codex_profile_holds_the_three_required_keys_and_a_description_that_needs_escaping() -> None:
    clerk = next(profile for profile in PROFILES if profile.name == "cad-clerk")

    parsed = tomllib.loads(render(Harness.codex, clerk, ENTRY))

    assert parsed["name"] == "cad-clerk"
    assert parsed["description"] == clerk.description
    assert parsed["developer_instructions"].startswith("You are the cad-clerk role of a benchhand project.")
    assert sorted(parsed) == ["description", "developer_instructions", "name"]


def test_an_opencode_description_with_a_quote_and_a_colon_stays_one_yaml_string() -> None:
    odd = Profile("cad-odd", 'Says "no": never edits.')

    text = render(Harness.opencode, odd, ENTRY)

    assert text.splitlines()[1] == 'description: "Says \\"no\\": never edits."'


def test_a_kiro_profile_carries_the_registration_entry_and_the_tools_its_role_may_use() -> None:
    researcher = next(profile for profile in PROFILES if profile.name == "cad-sourcing-researcher")

    parsed = json.loads(render(Harness.kiro, researcher, ENTRY))

    assert parsed["mcpServers"] == {"benchhand": ENTRY}
    assert parsed["tools"] == ["read", "web", "@benchhand"]


def test_file_names_follow_each_hosts_format_and_a_host_with_no_profiles_has_none() -> None:
    clerk = PROFILES[1]

    assert [profile_file(host, clerk) for host in (Harness.codex, Harness.opencode, Harness.kiro)] == [
        "cad-clerk.toml",
        "cad-clerk.md",
        "cad-clerk.json",
    ]
    assert profile_file(Harness.pi, clerk) is None


def test_codex_keeps_a_larger_timeout_and_folds_the_ms_alias_but_never_shortens() -> None:
    shape = shape_of(Harness.codex)
    wanted = shape.desired(Path("/x/benchhand"), None, False)

    assert (wanted["startup_timeout_sec"], wanted["tool_timeout_sec"]) == (120, 120)
    settled = shape.settle(wanted, {"startup_timeout_ms": 250000, "tool_timeout_sec": 300.5})
    assert (settled["startup_timeout_sec"], settled["tool_timeout_sec"]) == (250, 300.5)
    short = shape.settle(wanted, {"startup_timeout_sec": 5, "tool_timeout_sec": True})
    assert (short["startup_timeout_sec"], short["tool_timeout_sec"]) == (120, 120)


def test_each_host_reads_its_own_command_form_back() -> None:
    opencode = shape_of(Harness.opencode)
    entry = opencode.desired(Path("/x/benchhand"), Path("/p"), True)

    assert entry == {"type": "local", "command": ["/x/benchhand", "mcp", "--project", "/p", "--serve"]}
    assert opencode.command(entry) == ("/x/benchhand", ["mcp", "--project", "/p", "--serve"])
    assert opencode.command({"command": "/x/benchhand"}) is None
    assert opencode.command({"command": []}) is None
    assert shape_of(Harness.kiro).command(ENTRY) == ("/x/benchhand", ["mcp"])


@pytest.mark.parametrize(
    ("harness", "entry", "keys"),
    [
        pytest.param(Harness.opencode, {"type": "remote", "url": "u"}, ["type", "url"], id="opencode-remote"),
        pytest.param(Harness.opencode, {"type": "local", "command": ["x"]}, [], id="opencode-local"),
        pytest.param(Harness.kiro, {"url": "u", "oauthScopes": []}, ["url", "oauthScopes"], id="kiro-remote"),
        pytest.param(
            Harness.codex, {"http_headers": {}, "command": "x"}, ["http_headers"], id="codex-remote"
        ),
    ],
)
def test_the_remote_keys_of_each_host(harness: Harness, entry: dict[str, object], keys: list[str]) -> None:
    assert shape_of(harness).remote(entry) == keys


def test_an_off_switch_is_the_one_value_each_host_reads_as_off() -> None:
    assert shape_of(Harness.codex).says_off({"enabled": False})
    assert not shape_of(Harness.codex).says_off({"enabled": True})
    assert not shape_of(Harness.codex).says_off({"disabled": True})
    assert shape_of(Harness.opencode).says_off({"disabled": True})
    assert not shape_of(Harness.opencode).says_off({"disabled": 1})
    assert not shape_of(Harness.kiro).says_off("disabled")
