# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The build routes of the read API: a saved version's kept build, its checks, BOM, model and requirements
(design-v8.8-m6 §M6.1; bead bhn-bn3w.9.1).

The kept build is the attached ``builds/<V>`` (:mod:`~benchhand_core.preview.api_saved`). Its documents are read as
they are, held to the receipt row of each (:func:`~benchhand_core.kernel.attach.attached_output`), and a route
gives them as its contract holds them, never counting or judging more than the build does:

- ``checks`` is the build's ``checks.json``. The body holds no counts, and no result is added or dropped.
- ``bom`` is the ``bom`` of ``report/report.json``, read alone and held to the report contract's row, which must be
  the very rows ``report/bom.csv`` renders from: a build whose two files disagree is ``serve.read_failed``, never a
  BOM of one of them.
- ``model`` is ``viewer/product.glb``, as ``model/gltf-binary``.
- ``requirements`` gives each requirement its ``verified_by`` pairs and the kept build's result for each, and the
  outcome ``requirements_met`` (:mod:`~benchhand_core.release.requirements`) gives it: ``credited`` only for its
  ``pass``, ``not_credited`` for its ``fail``, and ``unknown`` for any other result, for a requirement it doesn't
  judge, and for a version with no kept build. The result is counted as the release gate counts it, under the
  version's saved ``flow.toml`` ``[release]`` list: when the list leaves ``requirements_met`` out, a result that
  doesn't fail is ``unknown`` with ``check.excluded`` and no measured credit, as in the release. An outcome is joined
  to its row by the requirement's id, never by position, and the author's ``status = "met"`` gives no credit. A
  release waiver isn't read yet, so a waived unknown shows as unknown here, never as credit."""

from __future__ import annotations

import json
from http import HTTPStatus
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.process.check_result_schema import CheckResult, CheckResultMilestone
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.project.requirements_schema import ProjectRequirement, RequirementsFile
from benchhand_contracts.models.release.view_schema import ReleaseCheckId, ReleaseResult
from benchhand_contracts.models.report.report_schema import ReportBomRow
from benchhand_contracts.models.serve.bom_schema import ServeBom
from benchhand_contracts.models.serve.checks_schema import ServeChecks
from benchhand_contracts.models.serve.requirements_schema import ServeRequirements
from pydantic import TypeAdapter

from benchhand_core.kernel.attach import AttachedBuild, attached_output
from benchhand_core.preview.api_record import optional_file
from benchhand_core.preview.api_reply import (
    NOT_BUILT,
    NOT_FOUND,
    READ_FAILED,
    ApiError,
    Reply,
    json_reply,
)
from benchhand_core.preview.api_saved import (
    RECORD_MAX_BYTES,
    Saved,
    attached,
    build_checks,
    find_attached,
)
from benchhand_core.project.committed import load_committed
from benchhand_core.project.load import FLOW, FLOW_FILE, PART, REQUIREMENTS, REQUIREMENTS_FILE, part_file
from benchhand_core.record.finding import error
from benchhand_core.release.checks import as_listed
from benchhand_core.release.requirements import by_pair, capped, requirements_met, worst
from benchhand_core.report import BOM_PATH, JSON_PATH, bom_csv

__all__ = ["bom", "checks", "model", "requirements"]

MODEL_ROLE = "viewer/product.glb"
MODEL_TYPE = "model/gltf-binary"
NOT_EVALUATED = "requirement.not_evaluated"
_DUMP = {"mode": "json", "by_alias": True, "exclude_unset": True}
_BOM_ROWS: TypeAdapter[list[ReportBomRow]] = TypeAdapter(list[ReportBomRow])


def checks(saved: Saved) -> Reply:
    """``GET /api/checks/<V>``: the kept build's ``checks.json``."""
    build = attached(saved)
    document = build_checks(saved, build).model_dump(**_DUMP)
    body = {"version": saved.version, "build_commit": str(build.commit), "checks": document}
    return json_reply(ServeChecks.model_validate(body))


def output(saved: Saved, build: AttachedBuild, role: str) -> bytes:
    """The bytes of the output ``role`` of ``build``: ``serve.not_found`` when its receipt lists none, and
    ``serve.read_failed`` when the bytes aren't the receipt row's."""
    if role not in build.outputs:
        message = f"the kept build of version {saved.version} lists no {role}"
        raise ApiError.api_refusal(HTTPStatus.NOT_FOUND, NOT_FOUND, message, saved.version)
    data = attached_output(saved.store, saved.project_id, build, role, RECORD_MAX_BYTES)
    if isinstance(data, Finding):
        raise ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, [data])
    return data


def model(saved: Saved) -> Reply:
    """``GET /api/model/<V>``: the kept build's GLB."""
    data = output(saved, attached(saved), MODEL_ROLE)
    return Reply(HTTPStatus.OK, data, MODEL_TYPE)


def bom(saved: Saved) -> Reply:
    """``GET /api/bom``: the BOM rows of the kept build's report, which its ``bom.csv`` must render."""
    build = attached(saved)
    rows = _bom_rows(saved, output(saved, build, JSON_PATH))
    if bom_csv(rows) != output(saved, build, BOM_PATH):
        message = f"the report/bom.csv of version {saved.version} isn't the BOM of its report/report.json"
        raise ApiError.api_refusal(HTTPStatus.INTERNAL_SERVER_ERROR, READ_FAILED, message, saved.version)
    dumped = [row.model_dump(**_DUMP) for row in rows]
    body = {"version": saved.version, "build_commit": str(build.commit), "rows": dumped}
    return json_reply(ServeBom.model_validate(body))


def _bom_rows(saved: Saved, data: bytes) -> list[ReportBomRow]:
    """The ``bom`` rows of the report ``data``, held to the report contract's row; the rest of the report isn't read,
    so a report of an older shape, such as one from before ``steps``, still gives its BOM."""
    document = json.loads(data)
    if not isinstance(document, dict) or "bom" not in document:
        message = f"the report/report.json of version {saved.version} holds no bom"
        raise ApiError.api_refusal(HTTPStatus.INTERNAL_SERVER_ERROR, READ_FAILED, message, saved.version)
    return _BOM_ROWS.validate_python(document["bom"])


def requirements(saved: Saved) -> Reply:
    """``GET /api/requirements``: each requirement with its pairs, their results and its outcome."""
    loaded = optional_file(load_committed(saved.tree, REQUIREMENTS_FILE, REQUIREMENTS))
    file = RequirementsFile({}) if loaded is None else loaded
    build = find_attached(saved)
    results = _results(saved, build)
    judged = _judged(saved, file, results)
    rows = [_row(saved, id_, file.root[id_], results, judged.get(id_)) for id_ in sorted(file.root)]
    commit = None if results is None or isinstance(build, Finding) else str(build.commit)
    body = {"version": saved.version, "build_commit": commit, "requirements": rows}
    return json_reply(ServeRequirements.model_validate(body))


def _results(saved: Saved, build: AttachedBuild | Finding) -> dict[tuple[str, str], list[CheckResult]] | None:
    """The kept build's build-milestone results by (check, subject); None with no kept build."""
    if isinstance(build, Finding):
        return None
    built = [
        each for each in build_checks(saved, build).checks if each.milestone is CheckResultMilestone.build
    ]
    return by_pair(built)


def _judged(
    saved: Saved, file: RequirementsFile, results: dict[tuple[str, str], list[CheckResult]] | None
) -> dict[str, ReleaseResult]:
    """``requirements_met``'s result of each requirement it judges, by the requirement's id, as the release gate
    counts it under the version's ``flow.toml`` ``[release]`` list (:func:`~benchhand_core.release.checks.as_listed`)."""
    if results is None:
        return {}
    parts: dict[str, PartFile] = {}
    for pn in sorted(saved.manifest.parts):
        part = load_committed(saved.tree, part_file(pn), PART)
        if part.model is not None:
            parts[pn] = part.model
    flow = load_committed(saved.tree, FLOW_FILE, FLOW).model
    judged = as_listed(flow, ReleaseCheckId.requirements_met, requirements_met(file, results, parts))
    return {each.subject: each for each in judged}


def _row(
    saved: Saved,
    id_: str,
    requirement: ProjectRequirement,
    results: dict[tuple[str, str], list[CheckResult]] | None,
    judged: ReleaseResult | None,
) -> dict[str, Any]:
    pairs = [
        {
            "check": each.check,
            "subject": each.subject,
            "result": _pair_result(results, each.check, each.subject),
        }
        for each in requirement.verified_by or []
    ]
    return {
        "id": id_,
        "requirement": requirement.model_dump(exclude={"verified_by"}, **_DUMP),
        "pairs": pairs,
        "outcome": _outcome(saved, id_, requirement, results is not None, judged),
    }


def _pair_result(
    results: dict[tuple[str, str], list[CheckResult]] | None, check: str, subject: str
) -> dict[str, Any] | None:
    found = None if results is None else results.get((check, subject))
    return worst(found).model_dump(**_DUMP) if found else None


def _outcome(
    saved: Saved, id_: str, requirement: ProjectRequirement, built: bool, judged: ReleaseResult | None
) -> dict[str, Any]:
    if not built:
        message = f"version {saved.version} has no kept build, so no check measures {id_}"
        return _unknown(NOT_BUILT, id_, message)
    if judged is None:
        message = f"{id_} is a {requirement.priority.value} requirement, which requirements_met doesn't judge"
        return _unknown(NOT_EVALUATED, id_, message)
    evaluation = _evaluation(judged)
    match judged.status.value:
        case "pass":
            return {"credit": "credited", "evaluation": evaluation}
        case "fail":
            return {"credit": "not_credited", "evaluation": evaluation}
        case "unknown" | "warn":
            # The release check already emitted its reason; the route passes it on as it stands.
            reason = judged.reason or NOT_EVALUATED
            message = capped(evaluation["message"])
            return {"credit": "unknown", "reason": reason, "message": message, "evaluation": evaluation}
    message = f"requirements_met gave {id_} the status {judged.status.value}, which gives no credit"
    return _unknown(NOT_EVALUATED, id_, message)


def _unknown(code: str, id_: str, message: str) -> dict[str, Any]:
    """An outcome with no credit, ``code`` saying why."""
    finding = error(code, id_, capped(message), subject=id_)
    return {"credit": "unknown", "reason": finding.code, "message": finding.message}


def _evaluation(judged: ReleaseResult) -> dict[str, Any]:
    """``requirements_met``'s result as a release-milestone check result on the requirement."""
    found: dict[str, Any] = {
        "milestone": "release",
        "check": "requirements_met",
        "subject": judged.subject,
        "status": judged.status.value,
        "message": capped(judged.message),
    }
    if judged.reason is not None:
        found["reason"] = judged.reason
    if judged.measured is not None:
        found["measured"] = judged.measured.model_dump(**_DUMP)
    return found
