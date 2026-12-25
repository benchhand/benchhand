# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The bootstrap texts (spec 008, B9; FR-029 to FR-031, SC-008; research R17).

The server instructions, the bootstrap skill and the agent profile body are three texts that point the agent at
``flow.guide`` and hold nothing else. The instructions are a constant, the skill and the profile template are files
beside it. Installing them into each host is the Phase 6 harness install (spec 41), not this module.
"""

from __future__ import annotations

import re
from importlib.resources import files

import pytest
import yaml
from benchhand_core.guide.bootstrap import BOOTSTRAP_MESSAGE, SERVER_INSTRUCTIONS

MESSAGE = (
    "This project uses benchhand. Call `flow.guide` before starting and whenever unsure; follow its next action; "
    "ask the user at gates as instructed."
)
"""FR-029's message, written out here so that a change to the constant fails the tests."""

BOOTSTRAP = files("benchhand_core") / "guide" / "bootstrap"
SKILL = (BOOTSTRAP / "SKILL.md").read_text(encoding="utf-8")
PROFILE = (BOOTSTRAP / "agent-profile.md").read_text(encoding="utf-8")

# The host and tracker names the prototype's generator test (reference/harness/test_generate.py:75) keeps out of a
# neutral source. A neutral text names no host, so each host's install can use it unchanged.
HOST_TERMS = r"(?i)\bOMP\b|skill://|xd://|\bBeads\b|autoloadSkills|@task|@reviewer|\.omp-plugin|PI_SESSION_ID"

# What makes a text a procedure: a numbered or lettered list, or a word that orders actions.
ORDERED_LIST = re.compile(r"(?m)^\s*(?:\d+|[a-z])[.)]\s")
PROCESS_WORDS = re.compile(r"(?i)\b(?:step|steps|then|afterwards|finally|first|second|third)\b")


def frontmatter(text: str) -> tuple[dict[str, str], str]:
    """The skill's YAML header and the body after it."""
    _, header, body = text.split("---\n", 2)
    return yaml.safe_load(header), body


def render_profile(role: str) -> str:
    """The profile body for ``role``. The harness install fills ``<unit>`` per call, so it stays."""
    return PROFILE.replace("<role>", role)


def test_the_message_is_fr_029s_text() -> None:
    assert BOOTSTRAP_MESSAGE == MESSAGE


def test_the_first_512_characters_of_the_instructions_hold_the_whole_message() -> None:
    assert MESSAGE in SERVER_INSTRUCTIONS[:512]


def test_the_skill_carries_the_message() -> None:
    assert MESSAGE in frontmatter(SKILL)[1]


def test_the_skill_is_at_most_25_lines() -> None:
    assert len(SKILL.splitlines()) <= 25


def test_the_skill_header_holds_only_a_name_and_a_description() -> None:
    header, _ = frontmatter(SKILL)

    assert set(header) == {"name", "description"}
    assert header["name"] == "benchhand"


def test_the_skill_holds_no_process_steps() -> None:
    body = frontmatter(SKILL)[1].replace(MESSAGE, "")

    assert ORDERED_LIST.findall(body) == []
    assert PROCESS_WORDS.findall(body) == []


@pytest.mark.parametrize("text", [SKILL, PROFILE], ids=["skill", "profile"])
def test_neutral_texts_name_no_host(text: str) -> None:
    assert re.findall(HOST_TERMS, text) == []


def test_a_rendered_profile_states_its_role_and_the_guide_call_and_nothing_else() -> None:
    assert render_profile("cad-concept-designer") == (
        "You are the cad-concept-designer agent on this benchhand project.\n"
        "\n"
        "Call `flow.guide(role=cad-concept-designer, unit=<unit>)` with your role and the unit you were given.\n"
    )
