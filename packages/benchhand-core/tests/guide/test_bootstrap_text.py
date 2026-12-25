# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The shipped server instructions text: the FR-029 message, whole inside the 512 characters a host reads (SC-008)."""

from __future__ import annotations

from importlib.resources import files

from benchhand_core.guide.bootstrap import SERVER_INSTRUCTIONS

# FR-029, word for word.
MESSAGE = (
    "This project uses benchhand. Call `flow.guide` before starting and whenever unsure; "
    "follow its next action; ask the user at gates as instructed."
)
HOST_READS = 512


def _shipped() -> str:
    return (files("benchhand_core") / "guide" / "bootstrap" / "instructions.md").read_text(encoding="utf-8")


def test_the_first_512_characters_of_the_instructions_hold_the_whole_message() -> None:
    assert MESSAGE in _shipped()[:HOST_READS]


def test_the_instructions_file_is_the_message_and_nothing_else() -> None:
    assert _shipped().strip() == MESSAGE


def test_the_file_and_the_constant_the_server_delivers_say_the_same_thing() -> None:
    assert _shipped().strip() == SERVER_INSTRUCTIONS
