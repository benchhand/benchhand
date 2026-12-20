# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The carried checks a version is meant to hold, from the seal intents that name it (spec 003, FR-060; the seal
intent contract `record/seal-intent`).

`version.verify` re-hashes the check bundles that stand under a version. A carried check whose folder was removed,
or replaced by a file, stands in no listing, so it would drop out of the verification and a pass would be wrong. The
one inventory of what a seal carries is its intent, `staging/<job-id>/seal.json`, `carried[]`: each check by kind and
subject, sealed as `sealed/<kind>/<V>/<S>/`.

`carried_bundles` reads every intent under `staging/` and returns, by label, the project-relative bundle path of each
check the intent lists. The caller verifies each path whether or not anything stands there: a folder that is gone, or
is a file, is `version.file_missing` on its `manifest.json`, never a pass. An intent that can't be read as a seal
intent can't say which label it names or what it carries, so it is one `version.file_changed` finding on the
intent, whatever label is verified. A seal's cleanup removes its intent (FR-060), so a completed seal leaves no
inventory to compare with; nothing is reported for it. Nothing is written.
"""

from __future__ import annotations

import os

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_contracts.models.record.seal_intent_schema import SealIntent
from pydantic import ValidationError

from benchhand_core.storage.inside import read_regular
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.objects import escaped

FILE_CHANGED = "version.file_changed"

_INTENT_CAP = 4 << 20  # bytes; a larger intent is no intent
_STAGING = ".benchhand/staging"


def _unreadable(path: str, why: str) -> Finding:
    fields: dict[str, object] = {
        "code": FILE_CHANGED,
        "severity": Severity.error,
        "subject": escaped(path),
        "message": f"{escaped(path)} {why}, so the checks its seal carries can't be listed and none is assured.",
        "action": "Complete the seal, or remove the staged build once it is sealed.",
    }
    try:
        return Finding.model_validate({**fields, "path": path})
    except (
        ValidationError
    ):  # a name the contract doesn't allow as a path: the finding names the subject alone
        return Finding.model_validate(fields)


def _paths(intent: SealIntent) -> list[str] | None:
    """The sealed folders `intent` lists, None when an entry names no check bundle (a version, or `.` and `..`)."""
    paths: list[str] = []
    for item in intent.carried:
        if item.kind is BundleKind.versions or item.subject in (".", ".."):
            return None
        paths.append(f".benchhand/sealed/{item.kind.value}/{intent.version}/{item.subject}")
    return paths


def _read(layout: ProjectLayout, job: str) -> tuple[str, str, list[str]] | Finding | None:
    """The label, the version digest and the sealed folders of the intent of staged build `job`; a finding when it
    can't be read, None where no intent stands."""
    path = f"{_STAGING}/{job}/seal.json"
    try:
        raw = read_regular(layout.staging / job / "seal.json", _INTENT_CAP)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError:
        return _unreadable(path, "can't be read as a regular file")
    try:
        intent = SealIntent.model_validate_json(raw)
    except ValidationError:
        return _unreadable(path, "doesn't read as a seal intent")
    if (paths := _paths(intent)) is None:
        return _unreadable(path, "lists a carried check that no check bundle can be")
    return intent.version, intent.manifest_sha256, paths


def carried_bundles(
    layout: ProjectLayout,
) -> tuple[dict[str, list[str]], dict[str, set[str]], list[Finding]]:
    """The check bundles each label is meant to carry, by label and in path order, from the seal intents under
    `staging/`; the version digests those intents name, by label (a version manifest with one of them is the one
    the seal published); and a finding for each intent that can't be read. A staging folder that can't be listed
    raises `OSError`; none standing is no intent."""
    try:
        jobs = sorted(os.listdir(layout.staging))
    except (FileNotFoundError, NotADirectoryError):
        return {}, {}, []
    expected: dict[str, list[str]] = {}
    digests: dict[str, set[str]] = {}
    findings: list[Finding] = []
    for job in jobs:
        if job.startswith("."):  # a seal assembly or a removing build: never a staged build
            continue
        read = _read(layout, job)
        if isinstance(read, Finding):
            findings.append(read)
        elif read is not None:
            expected.setdefault(read[0], []).extend(read[2])
            digests.setdefault(read[0], set()).add(read[1])
    return {label: sorted(set(paths)) for label, paths in expected.items()}, digests, findings
