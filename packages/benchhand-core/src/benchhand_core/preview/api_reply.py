# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a read API route answers with: a reply, and the refusal a route raises (design-v8.8-m6 §M6.1; bead
bhn-bn3w.9.1).

A body is a model of ``contracts/serve/``, dumped as the contract states it: the fields the route set, ``null``
included, and no field it left out. A route that can't answer gives ``serve/error``'s body, never a body of its own
that is empty or partial."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from http import HTTPStatus

from benchhand_contracts import Finding
from benchhand_contracts.models.serve.error_schema import ServeError, ServeErrorStatus
from pydantic import BaseModel

from benchhand_core.record.finding import error

__all__ = [
    "BAD_REQUEST",
    "JSON",
    "METHOD_NOT_ALLOWED",
    "NOT_BUILT",
    "NOT_FOUND",
    "READ_FAILED",
    "ApiError",
    "Reply",
    "error_reply",
    "json_reply",
]

BAD_REQUEST = "serve.bad_request"
METHOD_NOT_ALLOWED = "serve.method_not_allowed"
NOT_BUILT = "serve.not_built"
NOT_FOUND = "serve.not_found"
READ_FAILED = "serve.read_failed"
JSON = "application/json"
_MOST_FINDINGS = 16
"""The most findings ``serve/error`` holds."""


@dataclass(frozen=True)
class Reply:
    """A status, a body and its type (a ``stream`` of ``length`` bytes stands for a body too large to hold: it is
    read once, in bounded chunks, and only when the answer is sent); ``allow`` is the methods a 405 names, ``policy`` the content security policy of
    an answer that carries one (the companion page's files)."""

    status: int
    body: bytes
    kind: str
    allow: str | None = None
    policy: str | None = None
    stream: Iterator[bytes] | None = None
    length: int | None = None

    @property
    def content_length(self) -> int:
        """The bytes the answer gives: ``length`` when ``stream`` carries them, else the body's."""
        return len(self.body) if self.length is None else self.length


class ApiError(Exception):
    """A route that can't answer: the status and the findings that say why."""

    def __init__(self, status: HTTPStatus, findings: Sequence[Finding]) -> None:
        super().__init__(findings[0].message)
        self.status = status
        self.findings = list(findings)

    @classmethod
    def api_refusal(cls, status: HTTPStatus, code: str, message: str, subject: str | None = None) -> ApiError:
        """The refusal with one finding, ``code``, saying ``message``."""
        return cls(status, [error(code, ".", message, subject=subject)])


def json_reply(model: BaseModel) -> Reply:
    """``model`` as the body of a 200: the fields it was given, by their contract names."""
    document = model.model_dump_json(by_alias=True, exclude_unset=True)
    return Reply(HTTPStatus.OK, document.encode(), JSON)


def error_reply(status: HTTPStatus, findings: Sequence[Finding], allow: str | None = None) -> Reply:
    """``serve/error``'s body for ``status``, which must be one of its statuses."""
    shown = [each.model_dump(mode="json", exclude_none=True) for each in list(findings)[:_MOST_FINDINGS]]
    body = ServeError.model_validate({"status": ServeErrorStatus(int(status)).value, "findings": shown})
    document = body.model_dump_json(by_alias=True, exclude_unset=True)
    return Reply(status, document.encode(), JSON, allow)
