# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Protocol errors (protocol section 10), and the provider-side rules the runtime refuses (FR-056).

A hook raises a :class:`ProtocolError` to answer its request with that error. The runtime raises a
:class:`RuleViolation` at a hook that tries to break the provider's side of the protocol.
"""

from __future__ import annotations

from typing import Any

from benchhand_contracts.models.provider.protocol_schema import ErrorObject

from .contract import error_codes, to_wire

WINDOWS_REFUSAL = (
    "benchhand providers don't run natively on Windows. "
    "Run benchhand through its container instead: benchhand mcp --container"
)
"""What the runtime prints when it refuses to start on native Windows (FR-069, research R18), and what
its file opener raises there."""


class RuleViolation(RuntimeError):
    """The provider tried to break its side of the protocol (FR-056), and the runtime refused.

    Nothing reaches the host for the refused step. A hook that lets it propagate is answered with
    ``internal-error``, so its request still gets exactly one answer."""


class ProtocolError(Exception):
    """A JSON-RPC error with the stable ``data.code`` name; the numeric code comes from the contract."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        fix: str | None = None,
        detail: Any = None,
    ) -> None:
        if code not in error_codes():
            raise ValueError(f"unknown protocol error code: {code!r}")
        super().__init__(message)
        self.code = code
        self.message = message
        self.fix = fix
        self.detail = detail
        self.supported: tuple[int, int] | None = None
        """For ``protocol-version-unsupported``, the provider's own range."""

    def to_wire(self) -> dict[str, Any]:
        """The ``error`` member of a response, checked by the generated model."""
        data: dict[str, Any] = {"code": self.code}
        if self.supported is not None:
            data["supported"] = {"min": self.supported[0], "max": self.supported[1]}
        if self.fix is not None:
            data["fix"] = self.fix
        if self.detail is not None:
            data["detail"] = self.detail
        error = ErrorObject.model_validate(
            {"code": error_codes()[self.code], "message": self.message, "data": data}
        )
        return to_wire(error)


class InputUnsupported(ProtocolError):
    """The provider can't process this input; the host records UNKNOWN coverage."""

    def __init__(self, message: str, *, detail: Any = None) -> None:
        super().__init__("input-unsupported", message, detail=detail)


class ExternalMissing(ProtocolError):
    """A declared external need is unavailable; ``fix`` says what to do."""

    def __init__(self, message: str, *, fix: str, detail: Any = None) -> None:
        super().__init__("external-missing", message, fix=fix, detail=detail)


class RequestCancelled(ProtocolError):
    """The hook stopped after ``$/cancelRequest``. ``Context.raise_if_cancelled`` raises it.

    Raising it ends the hook, so the runtime sends ``request-cancelled`` only once the work has stopped
    (FR-021). A hook that can't stop doesn't raise it, and its request stays pending."""

    def __init__(self, message: str = "the request was cancelled") -> None:
        super().__init__("request-cancelled", message)
