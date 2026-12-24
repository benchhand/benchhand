# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The size gate of a kernel reply and of a FreeCAD document's (spec 016 FR-069; security review S4; design-v8.7 §22).

A `kernel` hook's result lists its artifacts with their sizes. Before the host copies any of them (`artifacts.py`),
`size_refusal` refuses a reply that advertises more than 1 GiB for one file or more than 4 GiB for the request,
or an artifact with no size, with `kernel.reply_too_large`. The caps hold per request: a build's requests together
may pass 4 GiB. A `cad-app/document-export` reply holds one document, so it is refused past 1 GiB in all, the bound
of one file, or with an artifact with no size, with `freecad.document_too_large`, whatever the provider's own
declaration says. They are fixed constants, not settings (ADR-0026). Other hooks' replies pass unchanged."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any, Final

from benchhand_core.providers.diagnostics import PROVIDER_OUTPUT_INVALID, ProviderFailure

if TYPE_CHECKING:
    from benchhand_core.providers.connection import HookRequest

KERNEL_KIND: Final = "kernel"
KERNEL_REPLY_TOO_LARGE = "kernel.reply_too_large"
DOCUMENT_HOOK: Final = ("cad-app", "document-export")
DOCUMENT_TOO_LARGE = "freecad.document_too_large"

MAX_FILE_BYTES: Final = 1 << 30
"""The most bytes one advertised artifact may have: 1 GiB (FR-069)."""
MAX_REQUEST_BYTES: Final = 4 << 30
"""The most bytes one request's advertised artifacts may add up to: 4 GiB (FR-069)."""


def _too_large(message: str, code: str = KERNEL_REPLY_TOO_LARGE) -> ProviderFailure:
    return ProviderFailure(PROVIDER_OUTPUT_INVALID, code, message)


def oversized(
    entries: Iterable[Mapping[str, Any]],
    total_cap: int = MAX_REQUEST_BYTES,
    code: str = KERNEL_REPLY_TOO_LARGE,
) -> ProviderFailure | None:
    """The refusal, with ``code``, of advertised sizes past 1 GiB for a file or ``total_cap`` (4 GiB) for them all,
    or of an entry with no size, or None."""
    total = 0
    for entry in entries:
        size = entry.get("bytes")
        if type(size) is not int or size < 0:
            return _too_large("an artifact of the reply advertises no size", code)
        if size > MAX_FILE_BYTES:
            return _too_large(f"an artifact advertises {size} bytes, over 1 GiB", code)
        total += size
        if total > total_cap:
            return _too_large(f"the reply's artifacts advertise more than {total_cap >> 30} GiB", code)
    return None


def size_refusal(request: HookRequest, entries: Iterable[Mapping[str, Any]]) -> ProviderFailure | None:
    """The refusal of a `kernel` reply or a `cad-app/document-export` reply whose advertised sizes pass a cap,
    before any of it is copied, or None. Other hooks get None."""
    if request.kind == KERNEL_KIND:
        return oversized(entries)
    if (request.kind, request.hook_id) == DOCUMENT_HOOK:
        return oversized(entries, MAX_FILE_BYTES, DOCUMENT_TOO_LARGE)
    return None
