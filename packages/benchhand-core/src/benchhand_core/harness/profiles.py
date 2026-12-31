# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The agent profiles of an install: what is planned, refused and published (bead bhn-spbi9).

A profile file is the host's, and a user may have edited it, so the install treats it as the bootstrap skill is
treated (``harness.skill``): it is written by the one-path write, which keeps the bytes it replaces in the agents
folder's ``.benchhand/recovered/``, and a file that changed since planning is left as it is.

What the install replaces is limited by what it wrote. ``.benchhand/profiles.json`` in the agents folder records the
sha256 of each profile the install wrote. A file is replaced without question when it is absent, already holds the
new text, or holds exactly the bytes the record names (an earlier install's, unedited). A file that differs from
that, one an editor changed or one the user made, is ``harness.profile_edited``, a refusal that names the file and
writes nothing, the registration included, unless ``force`` is set: then it is replaced, its old bytes are kept in
the recovery folder, and ``harness.profile_replaced`` says where. A record that can't be read names no bytes, so a
file that differs from the new text is then refused too.

The record is written before the profiles as well as after them. Before, it names the new text of each profile and
the text it named already (a list of two or more sha256 in place of one), so a kill in the middle of the profiles
leaves every file holding bytes that the record names, whichever of the old or the new text it holds. After, it
names the new text alone, which drops the old. A kill between the profiles and that last write leaves the longer
record, and the next install judges the files by it: the user's unedited profiles are replaced and a profile that
the user edited is still refused."""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.harness.install_schema import Change, Harness

from benchhand_core.harness.agents import PROFILES, profile_file, render
from benchhand_core.harness.hosts import file_label
from benchhand_core.harness.install import Refused, publish, read_file, refusal
from benchhand_core.harness.skill import SkillPlan, plan_skill, publish_skill_noting
from benchhand_core.project.faults import fault_point
from benchhand_core.project.onepath import sha256_of

__all__ = ["EDITED", "REPLACED", "ProfilePlans", "plan_profiles", "publish_profiles"]

EDITED = "harness.profile_edited"
REPLACED = "harness.profile_replaced"
RECORD_NAME = "profiles.json"
RECORD_FOLDER = ".benchhand"
_FORMAT = 1
_RECOVERED = f"{RECORD_FOLDER}/recovered"


@dataclass(frozen=True)
class ProfilePlans:
    """The profiles of an install, planned and checked, nothing written: one plan for each role, the plan of the
    record of what was written, and the plans of the files that differ from what the install wrote and that
    ``force`` replaces."""

    plans: tuple[SkillPlan, ...]
    record: SkillPlan
    forced: tuple[SkillPlan, ...]
    folder_label: str
    settled: str
    """The text of the record once the profiles are written: the new text of each profile alone."""
    root: Path
    """The folder the record may be written in."""


def plan_profiles(  # noqa: PLR0913 (where, for whom, what the entry is, and whether to force)
    harness: Harness,
    folder: Path,
    root: Path,
    home: Path | None,
    entry: Mapping[str, object],
    *,
    force: bool,
) -> ProfilePlans:
    """The profiles of ``harness`` in the agents ``folder``, each planned like the skill (a link, or a folder that
    leaves ``root``, is refused). A file that differs from what the install wrote and isn't replaced under ``force``
    is refused (``harness.profile_edited``), the first in role order."""
    recorded = _recorded(folder, home)
    plans: list[SkillPlan] = []
    forced: list[SkillPlan] = []
    written: dict[str, str] = {}
    for profile in PROFILES:
        name = profile_file(harness, profile)
        assert name is not None  # every host with a layout renders profiles
        text = render(harness, profile, entry)
        file = folder / name
        plan = plan_skill(file, file_label(file, home), text, root)
        written[name] = sha256_of(text.encode("utf-8"))
        if plan.change is Change.updated and not _ours(plan, recorded.get(name, frozenset())):
            if not force:
                raise _edited(plan.label)
            forced.append(plan)
        plans.append(plan)
    record_file = folder / RECORD_FOLDER / RECORD_NAME
    record = plan_skill(record_file, file_label(record_file, home), _record_text(written, recorded), root)
    return ProfilePlans(
        tuple(plans), record, tuple(forced), file_label(folder, home), _record_text(written), root
    )


def publish_profiles(planned: ProfilePlans, after: Callable[[Callable[[], Any]], Any]) -> tuple[Finding, ...]:
    """Write the record that names the old and the new text, the profiles, then the record of the new text alone, each
    through ``after``, which words a refusal once the registration is in place; the warnings of the writes, and ``harness.profile_replaced`` for each file that ``force`` replaced and
    that the write confirms it displaced: a file that an editor put back to the new text before the write
    classified it was replaced by nothing, and nothing was kept."""
    warnings: list[Finding] = []
    replaced: list[Finding] = []
    after(lambda: publish(planned.record))
    for plan in planned.plans:
        found, displaced = after(lambda plan=plan: publish_skill_noting(plan))
        warnings.extend(found)
        if displaced and plan in planned.forced:
            replaced.append(_replaced(plan, planned.folder_label))
    fault_point("profiles.written")
    after(lambda: _settle(planned))
    return (*warnings, *replaced)


def _settle(planned: ProfilePlans) -> None:
    """Write the record of the new text alone, planned again over the record the first write left."""
    path = planned.record.path
    publish(plan_skill(path, planned.record.label, planned.settled, planned.root))


def _ours(plan: SkillPlan, recorded: frozenset[str]) -> bool:
    """Whether the file the plan found holds bytes the install recorded for it."""
    return plan.snapshot is not None and sha256_of(plan.snapshot) in recorded


def _recorded(folder: Path, home: Path | None) -> dict[str, frozenset[str]]:
    """The file names and the sha256 of the profiles an earlier install wrote (one text, or the two a kill left), or
    none for a record that is absent, can't be read or isn't what the install writes: an unreadable record names no
    bytes."""
    path = folder / RECORD_FOLDER / RECORD_NAME
    try:
        data = read_file(Path(os.path.realpath(path.parent)) / path.name, file_label(path, home), links=False)
        found = json.loads(data.decode("utf-8")) if data is not None else {}
    except (Refused, ValueError, RecursionError):
        return {}
    profiles = found.get("profiles") if isinstance(found, dict) and found.get("format") == _FORMAT else None
    if not isinstance(profiles, dict):
        return {}
    return {
        name: shas for name, value in profiles.items() if isinstance(name, str) and (shas := _shas(value))
    }


def _shas(value: object) -> frozenset[str]:
    """The sha256 a record entry names: one text, or a list of them; none for anything else."""
    if isinstance(value, str):
        return frozenset((value,))
    if isinstance(value, list) and all(isinstance(each, str) for each in value):
        return frozenset(value)
    return frozenset()


def _record_text(written: Mapping[str, str], before: Mapping[str, frozenset[str]] | None = None) -> str:
    """The record of ``written`` (name to the sha256 of the new text); with ``before``, each name also keeps the
    sha256 the record held for it, as a list led by the new text."""
    before = before or {}
    profiles: dict[str, str | list[str]] = {}
    for name, sha in sorted(written.items()):
        older = sorted(before.get(name, frozenset()) - {sha})
        profiles[name] = [sha, *older] if older else sha
    return json.dumps({"format": _FORMAT, "profiles": profiles}, indent=2) + "\n"


def _edited(label: str) -> Refused:
    return refusal(
        EDITED,
        label,
        f"{label} differs from what benchhand install wrote there, so it was left as it is and nothing was "
        "written.",
        f"Move {label} aside to keep it and run benchhand install again, or run it with --force to replace it; the "
        f"old file is then kept in {_RECOVERED}/ of its folder.",
    )


def _replaced(plan: SkillPlan, folder_label: str) -> Finding:
    return Finding.model_validate(
        {
            "code": REPLACED,
            "severity": Severity.info,
            "subject": plan.label,
            "message": f"{plan.label} differed from what benchhand install wrote, and --force replaced it; its old "
            f"bytes are kept in {folder_label}/{_RECOVERED}/.",
        }
    )
