# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The read API of ``benchhand serve``: ``GET /api/...`` over the v8 record (design-v8.8-m6 §M6.1; bead
bhn-bn3w.9.1).

Each route answers with the body its contract in ``contracts/serve/`` holds, as JSON, or with ``serve/error``'s:

==================================  =====================================================================
``/api/project``                    the project open's read-only read and the product identity
``/api/versions``                   ``version.list``'s saved versions, each with its kept build's check counts
``/api/parts/index``                a row for each part of a saved version
``/api/parts/<PN>``                 one part's ``part.toml`` and its entity documents
``/api/checks/<V>``                 the kept build's ``checks.json``
``/api/flow``                       the flow in force, the current stage and the conditions out of it
``/api/decisions``                  each decision of a saved version
``/api/requirements``               each requirement, its pairs' results and its ``requirements_met`` outcome
``/api/interfaces``                 the interfaces of a saved version
``/api/bom``                        the BOM rows of the kept build
``/api/files/<V>``                  the files of a version's tree, by path and size
``/api/files/<V>/<path>``           the bounded file route: one file's bytes
``/api/model/<V>``                  the kept build's GLB, as ``model/gltf-binary``
``/api/explorations``               the explorations of a saved version, by id (:mod:`.api_explorations`)
``/api/explorations/<EX>``          one exploration and each of its rounds
``/api/diff/<A>-<B>``               the compare of two saved versions, entities and geometry (:mod:`.api_diff`)
==================================  =====================================================================

A route with no ``<V>`` reads the version named by ``?version=<V>``, the newest saved version without it. No route
takes another argument. The routes only read: the repository is opened again for each answer, nothing is written, and no
project lock is taken, so a route answers while another process holds it. A path that names no route is 404, a
malformed one 400, a method other than ``GET`` and ``HEAD`` 405, and a record or build file that can't be read or doesn't
fit its contract 500, each as ``serve/error``."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from urllib.parse import parse_qs, unquote

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.report.report_schema import ReportIdentity
from benchhand_contracts.models.serve.flow_schema import ServeFlow
from benchhand_contracts.models.serve.project_schema import ServeProject
from benchhand_contracts.models.serve.versions_schema import ServeVersions
from pydantic import ValidationError

from benchhand_core.flow.advisory import BuildChecks, conditions, read_facts
from benchhand_core.preview import api_build, api_diff, api_explorations, api_files, api_record
from benchhand_core.preview.api_diff import Kernel
from benchhand_core.preview.api_reply import (
    BAD_REQUEST,
    METHOD_NOT_ALLOWED,
    NOT_FOUND,
    READ_FAILED,
    ApiError,
    Reply,
    error_reply,
    json_reply,
)
from benchhand_core.preview.api_saved import Saved, build_checks, find_attached, open_saved
from benchhand_core.preview.kept import KeptBuilds
from benchhand_core.project.identity import read_identity
from benchhand_core.project.open import Opened, inspect_project
from benchhand_core.project.settings import load_project_settings
from benchhand_core.project.version_list import list_versions
from benchhand_core.record.finding import error
from benchhand_core.record.identity import Known

__all__ = ["API_PREFIX", "METHODS", "answer", "method_not_allowed"]

API_PREFIX = "/api/"
METHODS = "GET, HEAD"
_UNIT = "mm"
_COUNTED = ("pass", "fail", "warn", "unknown", "not_applicable")


@dataclass(frozen=True)
class Call:
    """One request: the project, the version it names (None for the newest) and the path segments after the
    route's own."""

    kept: KeptBuilds
    version: str | None
    rest: tuple[str, ...] = ()
    kernel: Kernel | None = None


type Handler = Callable[[Call], Reply]


def answer(kept: KeptBuilds, path: str, query: str, kernel: Kernel | None = None) -> Reply:
    """The reply to ``GET`` of ``path`` (below ``/api/``) with the query string ``query``; the compare's exact
    partition runs on ``kernel``, and with none each part it would need is unknown."""
    try:
        return _route(kept, path, query, kernel)
    except ApiError as refusal:
        return error_reply(refusal.status, refusal.findings)
    except (OSError, pygit2.GitError, ValidationError, ValueError, KeyError) as failure:
        message = f"the record can't be read: {type(failure).__name__}"
        return error_reply(HTTPStatus.INTERNAL_SERVER_ERROR, [error(READ_FAILED, ".", message)])


def method_not_allowed(method: str) -> Reply:
    """``serve/error``'s 405 for ``method``."""
    message = f"{method} isn't a method of the read API, which only reads: use GET or HEAD"
    return error_reply(HTTPStatus.METHOD_NOT_ALLOWED, [error(METHOD_NOT_ALLOWED, ".", message)], METHODS)


def _route(kept: KeptBuilds, path: str, query: str, kernel: Kernel | None) -> Reply:
    segments = _segments(path)
    handler, version, rest = _resolve(segments)
    asked = _asked_version(query)
    if version is not None and asked is not None:
        raise ApiError.api_refusal(
            HTTPStatus.BAD_REQUEST, BAD_REQUEST, "the version is in the path, so no ?version= is taken"
        )
    return handler(Call(kept, version if version is not None else asked, rest, kernel))


def _segments(path: str) -> list[str]:
    if not path.startswith(API_PREFIX):
        raise ApiError.api_refusal(HTTPStatus.NOT_FOUND, NOT_FOUND, "no such route")
    try:
        return [unquote(each, errors="strict") for each in path.removeprefix(API_PREFIX).split("/")]
    except UnicodeDecodeError:
        raise ApiError.api_refusal(
            HTTPStatus.BAD_REQUEST, BAD_REQUEST, "the path isn't UTF-8 once decoded"
        ) from None


def _asked_version(query: str) -> str | None:
    """The one ``version`` argument of ``query``; any other, and a repeated one, is 400."""
    try:
        arguments = parse_qs(query, keep_blank_values=True, strict_parsing=bool(query), errors="strict")
    except UnicodeDecodeError:
        raise ApiError.api_refusal(
            HTTPStatus.BAD_REQUEST, BAD_REQUEST, "the query isn't UTF-8 once decoded"
        ) from None
    except ValueError:
        raise ApiError.api_refusal(
            HTTPStatus.BAD_REQUEST, BAD_REQUEST, "the query isn't name=value pairs"
        ) from None
    if set(arguments) - {"version"} or len(arguments.get("version", ())) > 1:
        message = "the read API takes one argument, version, once"
        raise ApiError.api_refusal(HTTPStatus.BAD_REQUEST, BAD_REQUEST, message)
    return arguments["version"][0] if "version" in arguments else None


def _resolve(segments: list[str]) -> tuple[Handler, str | None, tuple[str, ...]]:
    """The handler a path names, the version in the path if it has one, and the segments after the route's own."""
    head, tail = segments[0], tuple(segments[1:])
    if head == "parts" and tail == ("index",):
        return _saved(api_record.parts_index), None, ()
    if head == "parts" and len(tail) == 1:
        return _part, None, tail
    if head in _PLAIN and not tail:
        return _PLAIN[head], None, ()
    if head in _BY_VERSION and len(tail) == 1 and tail[0]:
        return _BY_VERSION[head], tail[0], ()
    if head == "files" and len(tail) > 1 and tail[0]:
        return _file, tail[0], tail[1:]
    if head == "diff" and len(tail) == 1 and tail[0]:
        return _diff, None, tail
    if head == "explorations" and len(tail) <= 1 and (not tail or tail[0]):
        return _explorations, None, tail
    raise ApiError.api_refusal(HTTPStatus.NOT_FOUND, NOT_FOUND, "no such route")


def _saved(route: Callable[[Saved], Reply]) -> Handler:
    """A handler of the saved version the call names."""
    return lambda call: route(open_saved(call.kept, call.version))


def _part(call: Call) -> Reply:
    return api_record.part(open_saved(call.kept, call.version), call.rest[0])


def _diff(call: Call) -> Reply:
    if call.version is not None:
        raise ApiError.api_refusal(
            HTTPStatus.BAD_REQUEST, BAD_REQUEST, "the compare names its versions in the path, so no ?version="
        )
    return api_diff.compare(call.kept, call.rest[0], call.kernel)


def _explorations(call: Call) -> Reply:
    saved = open_saved(call.kept, call.version)
    if not call.rest:
        return api_explorations.explorations(call.kept, saved)
    return api_explorations.exploration(call.kept, saved, call.rest[0])


def _file(call: Call) -> Reply:
    return api_files.file_bytes(open_saved(call.kept, call.version), call.rest)


def _project(call: Call) -> Reply:
    opened = _opened(call.kept)
    settings = load_project_settings(opened.folder)
    if settings.model is None:
        raise ApiError(
            HTTPStatus.INTERNAL_SERVER_ERROR, list(settings.findings) or [_unreadable("benchhand.toml")]
        )
    identity = read_identity(settings.model.project)
    known = {name: field.value for name, field in vars(identity).items() if isinstance(field, Known)}
    body = {
        "project_id": opened.project_id,
        "root": str(opened.folder),
        "units": _UNIT,
        "identity": ReportIdentity.model_validate(known).model_dump(
            mode="json", by_alias=True, exclude_unset=True
        ),
    }
    return json_reply(ServeProject.model_validate(body))


def _unreadable(path: str) -> Finding:
    return error(READ_FAILED, path, f"{path} can't be read")


def _opened(kept: KeptBuilds) -> Opened:
    """The project as an open recorded it now, read with nothing written."""
    opened = inspect_project(kept.opened.folder)
    if not isinstance(opened, Opened):
        raise ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, [opened.finding])
    return opened


def _versions(call: Call) -> Reply:
    store = call.kept.store()
    if isinstance(store, Finding):
        raise ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, [store])
    listed = list_versions(store.repo, call.kept.opened.project_id, call.kept.opened.project_path)
    entries = [
        {**each, "summary": _summary(each["message"]), "build": _build_of(call.kept, each["version"])}
        for each in listed.versions
    ]
    return json_reply(ServeVersions.model_validate({"versions": entries, "previous": listed.previous}))


def _summary(message: str) -> str:
    return next((line.strip() for line in message.splitlines() if line.strip()), message.strip() or "-")


def _build_of(kept: KeptBuilds, version: str) -> dict[str, object] | None:
    """A version's kept build with the counts of its checks, None when it has no whole build or no readable checks:
    never a build with counts it didn't read."""
    try:
        saved = open_saved(kept, version)
        build = find_attached(saved)
        if isinstance(build, Finding):
            return None
        checks = build_checks(saved, build).checks
    except (ApiError, OSError, pygit2.GitError, ValidationError, ValueError, KeyError):
        return None
    counts = {name: sum(1 for each in checks if each.status.value == name) for name in _COUNTED}
    return {"build_commit": str(build.commit), "counts": counts}


def _flow(call: Call) -> Reply:
    opened = _opened(call.kept)
    facts = read_facts(
        opened.folder, opened.project_id, opened.project_path, opened.stage, _builds(call.kept)
    )
    if isinstance(facts, list):
        raise ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, facts)
    flow = facts.flow.flow
    dump = {"mode": "json", "by_alias": True, "exclude_unset": True}
    body = {
        "current": facts.stage,
        "stages": [each.model_dump(**dump) for each in flow.stages or ()],
        "transitions": [each.model_dump(**dump) for each in flow.transitions or ()],
        "conditions": [each.model().model_dump(**dump) for each in conditions(facts)],
    }
    return json_reply(ServeFlow.model_validate(body))


def _builds(kept: KeptBuilds) -> BuildChecks:
    """The newest version's kept build's checks, for a condition that reads ``build``: each row of its
    ``checks.json``, or why there is none to read."""

    def read(_folder: Path, version: str, commit: str) -> list[dict[str, object]] | str:
        try:
            saved = open_saved(kept, version)
            if str(saved.commit) != commit:
                return f"the newest version {version} is saved at another commit than the flow read"
            build = find_attached(saved)
            if isinstance(build, Finding):
                return f"it reads build, and version {version} has no kept build: {build.message}"
            rows = build_checks(saved, build).checks
            return [each.model_dump(mode="json", by_alias=True, exclude_unset=True) for each in rows]
        except ApiError as refusal:
            return f"it reads build, and the kept build of version {version} can't be read: {refusal}"

    return read


_PLAIN: dict[str, Handler] = {
    "project": _project,
    "versions": _versions,
    "flow": _flow,
    "decisions": _saved(api_record.decisions),
    "interfaces": _saved(api_record.interfaces),
    "requirements": _saved(api_build.requirements),
    "bom": _saved(api_build.bom),
}
_BY_VERSION: dict[str, Handler] = {
    "checks": _saved(api_build.checks),
    "model": _saved(api_build.model),
    "files": _saved(api_files.listing),
}
