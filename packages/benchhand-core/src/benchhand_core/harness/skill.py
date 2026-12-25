# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The bootstrap skill ``benchhand install --harness claude-code`` writes beside the registration (spec 008, FR-030;
bead bhn-ubhz).

The file is ``SKILL.md`` in a ``benchhand`` folder of the host's ``skills`` folder (``hosts.skill_file``), with the
text ``guide.bootstrap.render_skill`` makes. The install replaces that one file and nothing else in the ``skills``
folder: a user's other skills stay as they are. It is planned whole before it is written (``plan_skill``), and
written by ``install.publish``, so it has the same guards as the configuration: a link at the file is refused
(``harness.config_linked``), the file is replaced through a temporary file and a rename, and a save made during the
run survives (``harness.config_changed``). A file that already holds the text is ``unchanged`` and isn't written."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts.models.harness.install_schema import Change

from benchhand_core.harness.install import read_file

__all__ = ["SkillPlan", "plan_skill"]


@dataclass(frozen=True)
class SkillPlan:
    """The skill's install worked out and not yet written: the file in its real folder, its label, the bytes it held
    (None for no file), the change, and the bytes to write, None when nothing changes."""

    path: Path
    label: str
    snapshot: bytes | None
    change: Change
    data: bytes | None


def plan_skill(path: Path, label: str, text: str) -> SkillPlan:
    """The write of ``text`` to the skill file ``path``, with nothing written. A link at ``path`` or a file that
    can't be read is refused (``install.read_file``); a link at its folder is followed."""
    target = Path(os.path.realpath(path.parent)) / path.name
    snapshot = read_file(target, label, links=False)
    data = text.encode("utf-8")
    if snapshot == data:
        return SkillPlan(target, label, snapshot, Change.unchanged, None)
    return SkillPlan(target, label, snapshot, Change.created if snapshot is None else Change.updated, data)
