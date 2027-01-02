# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The bootstrap texts (spec 008, B9; FR-029, FR-030, SC-008; research R17).

The server instructions and the bootstrap skill point the agent at ``flow.guide``; the instructions then give the agent
map in brief (bead bhn-4nv94), which tests/api/test_walkthrough_guides.py checks through the server. Both start
from ``BOOTSTRAP_MESSAGE``: the instructions open with the constant, and the skill is made from it by
``render_skill``. Writing the skill into a host is ``harness.install`` (tests/test_cli_install.py).
"""

from __future__ import annotations

import re

import yaml
from benchhand_core.guide.bootstrap import BOOTSTRAP_MESSAGE, render_skill, server_instructions

MESSAGE = (
    "This project uses benchhand. Call `flow.guide` before starting and whenever unsure; follow its next action; "
    "ask the user at gates as instructed."
)
"""FR-029's message, written out here so that a change to the constant fails the tests."""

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


def test_the_message_is_fr_029s_text() -> None:
    assert BOOTSTRAP_MESSAGE == MESSAGE


def test_the_instructions_open_with_the_whole_message_within_512_characters() -> None:
    assert server_instructions(()).startswith(MESSAGE)
    assert len(MESSAGE) <= 512


def test_the_skill_carries_the_message_once() -> None:
    assert frontmatter(render_skill())[1].count(MESSAGE) == 1


def test_the_skill_is_at_most_25_lines() -> None:
    assert len(render_skill().splitlines()) <= 25


def test_the_skill_header_holds_only_a_name_and_a_description() -> None:
    header, _ = frontmatter(render_skill())

    assert set(header) == {"name", "description"}
    assert header["name"] == "benchhand"


def test_the_skill_holds_no_process_steps() -> None:
    body = frontmatter(render_skill())[1].replace(MESSAGE, "")

    assert ORDERED_LIST.findall(body) == []
    assert PROCESS_WORDS.findall(body) == []


def test_the_skill_names_no_host() -> None:
    assert re.findall(HOST_TERMS, render_skill()) == []
