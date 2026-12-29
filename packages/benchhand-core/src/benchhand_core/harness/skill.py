# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The bootstrap skill ``benchhand install --harness claude-code`` writes beside the registration (spec 008, FR-030;
bead bhn-ubhz).

The file is ``SKILL.md`` in a ``benchhand`` folder of the host's ``skills`` folder (``hosts.skill_file``), with the
text ``guide.bootstrap.render_skill`` makes. The install replaces that one file and nothing else in the ``skills``
folder: a user's other skills stay as they are. It is planned whole before anything is written (``plan_skill``): a
link at the file is refused (``harness.config_linked``), and so is a folder on the way, such as a linked ``.claude``
or ``skills``, that leads out of the folder the install may write in, the project for a project install and the
user's ``skills`` folder for ``--user``. A file that already holds the text is ``unchanged`` and isn't written.

``publish_skill`` writes it by the one-path write (``project.onepath``, ADR-0026), under a lock on the ``benchhand``
folder, with the plan and its slots in that folder's ``.benchhand/tmp/`` and ``.benchhand/recovered/``: a save
made after planning is ``harness.config_changed`` and stays, a save made while the file is moved aside stays in its
slot (``write.recovered``), and the file replaced is kept in a slot too. A write a kill interrupted is settled by the
next install's publication, even one that has nothing to write because the file already holds the text. Nothing is
removed afterwards: the files a write displaced or kept stay in the folder's ``.benchhand/recovered/``, as they do
for every one-path write, because only the editor that saved them can say they hold nothing of the user's."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.harness.install_schema import Change

from benchhand_core.harness.install import (
    CONFIG_CHANGED,
    CONFIG_LINKED,
    CONFIG_UNWRITABLE,
    MAX_BYTES,
    Refused,
    read_file,
    refusal,
)
from benchhand_core.project.onepath import (
    OnePathResult,
    OnePathWrite,
    pending_paths,
    recover_one_path_writes,
    sha256_of,
    write_one_path,
)
from benchhand_core.project.slots import PROJECT
from benchhand_core.storage.atomic import make_dirs
from benchhand_core.storage.lock import StorageBusyError, hold_folder_lock

__all__ = ["SkillPlan", "plan_skill", "publish_skill", "publish_skill_noting"]

_CONFLICT = "write.conflict"


@dataclass(frozen=True)
class SkillPlan:
    """The skill's install worked out and not yet written: the file in its real folder, its label, the bytes it held
    (None for no file), the change, and the bytes to write, None when nothing changes."""

    path: Path
    label: str
    snapshot: bytes | None
    change: Change
    data: bytes | None


def plan_skill(path: Path, label: str, text: str, root: Path) -> SkillPlan:
    """The write of ``text`` to the skill file ``path``, with nothing written. A link at ``path``, a folder on the
    way that leads out of ``root`` once links are followed, or a file that can't be read is refused
    (``install.read_file``); a link at a folder that stays inside ``root`` is followed."""
    folder = Path(os.path.realpath(path.parent))
    allowed = Path(os.path.realpath(root))
    if not folder.is_relative_to(allowed):
        raise refusal(
            CONFIG_LINKED,
            label,
            f"A folder on the way to {label} is a link that leads out of {allowed}, so install doesn't write "
            "it or what it points to, and nothing was written.",
            "Replace the link with a real folder, or register by hand, then run benchhand install again.",
        )
    target = folder / path.name
    snapshot = read_file(target, label, links=False)
    data = text.encode("utf-8")
    if snapshot == data:
        return SkillPlan(target, label, snapshot, Change.unchanged, None)
    return SkillPlan(target, label, snapshot, Change.created if snapshot is None else Change.updated, data)


def publish_skill(plan: SkillPlan) -> tuple[Finding, ...]:
    """The warnings of :func:`publish_skill_noting`."""
    return publish_skill_noting(plan)[0]


def publish_skill_noting(plan: SkillPlan) -> tuple[tuple[Finding, ...], bool]:
    """Write ``plan``'s bytes by the one-path write, from the bytes planning read; the warnings of the write, such
    as a slot that kept a save made while it ran. A file that changed since planning is ``harness.config_changed``,
    and its bytes stay; any other failure is a refusal naming the file. A plan with nothing to write writes
    nothing, but a write a kill left in the folder is still settled, so a retry after a kill that came just after the
    file was published finishes it. The settling puts nothing over a newer edit, by the checks the write makes.
    The flag says the write moved a file aside and kept its bytes in a slot: false when the file already held the
    new text by the time the write classified it, though the plan found other bytes."""
    folder = plan.path.parent
    if plan.data is None and not pending_paths(folder):
        return (), False
    write = None if plan.data is None else _one_path_write(plan, plan.data)
    try:
        if write is not None:
            make_dirs(folder)
        with hold_folder_lock(folder):
            settled = recover_one_path_writes(folder, PROJECT)
            if isinstance(settled, Finding):
                raise Refused(_relabelled(settled, plan.label))
            result = None if write is None else write_one_path(folder, write, PROJECT)
    except StorageBusyError as error:
        raise _unwritable(plan.label, "another benchhand install is writing it; try again") from error
    except OSError as error:
        raise _unwritable(plan.label, f"{type(error).__name__}") from error
    written = () if result is None else _outcome(result, plan.label)
    displaced = result is not None and result.displaced
    return (*(_relabelled(finding, plan.label) for finding in settled), *written), displaced


def _one_path_write(plan: SkillPlan, data: bytes) -> OnePathWrite:
    return OnePathWrite(
        plan.path.name,
        None if plan.snapshot is None else sha256_of(plan.snapshot),
        data,
        limit=MAX_BYTES,
        existing=plan.snapshot is not None,
    )


def _outcome(result: OnePathResult, label: str) -> tuple[Finding, ...]:
    """The warnings of a write that installed its file; a refusal for one that didn't."""
    if result.written:
        return tuple(_relabelled(finding, label) for finding in result.findings)
    if result.missing or any(finding.code == _CONFLICT for finding in result.findings):
        raise refusal(
            CONFIG_CHANGED,
            label,
            f"{label} changed while install was editing it, so it was left as it is.",
            "Run benchhand install again.",
        )
    if result.findings:
        raise Refused(_relabelled(result.findings[0], label))
    raise _unwritable(label, "the write installed nothing")


def _relabelled(finding: Finding, label: str) -> Finding:
    """``finding`` of the one-path write in the skill's folder, named by the skill's label: its ``path`` is relative
    to that folder, not to a project, so it moves into the message."""
    folder = label.rpartition("/")[0] or label
    where = f" ({finding.path} in {folder})" if finding.path else f" (in {folder})"
    return finding.model_copy(update={"path": None, "subject": label, "message": f"{finding.message}{where}"})


def _unwritable(label: str, why: str) -> Refused:
    return refusal(
        CONFIG_UNWRITABLE,
        label,
        f"{label} can't be written: {why}.",
        f"Check that {label} can be written, then run benchhand install again.",
    )
