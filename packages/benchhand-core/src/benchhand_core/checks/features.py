# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``features_present`` result: each feature the record names is in its part's ``features.json``
(design-v8.7 §2 Features, §14 M3.6; ``project/interfaces`` ``ProjectInterfaceEnd.feature``).

The record names a feature wherever an interface end says where two parts meet: ``feature`` is "a feature the part's
``drawing_features`` emits", on an end that names an occurrence by its id or every occurrence of a part by its number.
The check resolves each end to its part and looks the feature up in that part's features document, as the build
verified it:

- ``fail`` when a part's document is read and holds no such feature, naming each one missing. It is never turned
  into an ``unknown`` by another feature that can't be looked up (C-09);
- ``unknown`` with ``features.unread`` when a named feature can't be looked up: the end names no part of the record,
  or its part has no verified features document, or one the contract refuses;
- ``pass`` only when every named feature is found.

A record whose interfaces file is refused names features no one can list, so the check is ``unknown`` with
``features.unread`` and the file's findings (:func:`interfaces_refused`), never ``not_applicable``. A record that names
no feature has nothing to find: the registry declares the check inapplicable to it
(:data:`NONE_NAMED`), so it is ``not_applicable`` there and never a pass. The other checks that read features, the
load cases', the protected features' and the drawing's, judge their own ids and are not read here."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from benchhand_contracts import Finding
from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_contracts.models.project.assembly_schema import AssemblyFile
from benchhand_contracts.models.project.interfaces_schema import ProjectInterface
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.store.features_schema import PartFeatures

__all__ = [
    "CHECK",
    "FEATURE_MISSING",
    "FEATURES_UNREAD",
    "NONE_NAMED",
    "Named",
    "features_result",
    "interfaces_refused",
    "named_features",
]

CHECK: Final = "features_present"
FEATURE_MISSING: Final = "features.missing"
FEATURES_UNREAD: Final = "features.unread"
NONE_NAMED: Final = "features.none_named"
"""The reason the registry declares ``features_present`` inapplicable to a record that names no feature."""

Documents = Mapping[str, PartFeatures | str]
"""Each part's features, by part number, or the reason it has none that can be read."""


@dataclass(frozen=True)
class Named:
    """A feature an interface end names: the interface, the occurrence or part number it gives, the part it resolves
    to (None when the record has none by that name) and the feature id."""

    interface: str
    occ: str
    pn: str | None
    feature: str


def _part_of(occ: str, assembly: AssemblyFile | None, parts: Mapping[str, PartFile]) -> str | None:
    placed = (assembly.occurrence or {}).get(occ) if assembly is not None else None
    pn = getattr(placed, "pn", None)
    if pn is not None:
        return str(pn)
    return occ if occ in parts else None


def named_features(
    interfaces: Mapping[str, ProjectInterface], assembly: AssemblyFile | None, parts: Mapping[str, PartFile]
) -> list[Named]:
    """Each feature the ``interfaces`` name, in interface id order and end ``a`` before ``b``, with the part its end
    resolves to."""
    return [
        Named(ident, end.occ, _part_of(end.occ, assembly, parts), end.feature)
        for ident in sorted(interfaces)
        for end in (interfaces[ident].a, interfaces[ident].b)
    ]


def _status(each: Named, documents: Documents) -> str:
    document = documents.get(each.pn) if each.pn is not None else None
    if not isinstance(document, PartFeatures):
        return "unread"
    return "present" if each.feature in document.features else "missing"


def _line(each: Named) -> str:
    return f"{each.feature} of {each.pn or each.occ} ({each.interface})"


def features_result(named: Sequence[Named], documents: Documents) -> CheckResult:
    """The one ``features_present`` result of the project, over the features ``named`` and each part's
    ``documents``. Given no feature it is ``unknown``: the registry's inapplicability, not this, speaks for a record
    that names none."""
    rows = [(each, _status(each, documents)) for each in named]
    report: dict[str, Any] = {
        "features": [
            {
                "interface": each.interface,
                "occ": each.occ,
                "pn": each.pn,
                "feature": each.feature,
                "status": status,
            }
            for each, status in rows
        ]
    }
    missing = [_line(each) for each, status in rows if status == "missing"]
    unread = [_line(each) for each, status in rows if status == "unread"]
    if missing:
        message = f"the part's features.json lacks {'; '.join(missing)}"
        return _result(CheckResultStatus.fail, FEATURE_MISSING, message, report)
    if unread or not rows:
        why = ", ".join(unread) if unread else "no feature is named"
        message = f"{why} can't be looked up in a verified features.json, so no feature is credited"
        return _result(CheckResultStatus.unknown, FEATURES_UNREAD, message, report)
    message = f"each of the {len(rows)} feature(s) the interfaces name is in its part's features.json"
    return _result(CheckResultStatus.pass_, None, message, report)


def interfaces_refused(findings: Sequence[Finding]) -> CheckResult:
    """The one ``features_present`` result of a project whose interfaces file is refused: ``unknown``, with the
    file's ``findings``, as the features its ends name can't be listed."""
    shown = "; ".join(f"{each.code}: {each.message}" for each in findings[:3]) or "it has no model"
    message = f"the interfaces file is refused ({shown}), so no feature it names can be looked up"
    report = {
        "interfaces": [{"code": each.code, "path": each.path, "message": each.message} for each in findings]
    }
    return _result(CheckResultStatus.unknown, FEATURES_UNREAD, message, report)


def _result(status: CheckResultStatus, code: str | None, message: str, report: dict[str, Any]) -> CheckResult:
    return CheckResult(
        milestone=CheckResultMilestone.build,
        check=CHECK,
        subject="project",
        status=status,
        reason=code,
        message=message,
        report=report,
    )
