# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The chain log (spec 011, FR-034; plan.md, Storage): one JSON line for each failure the envelope doesn't name,
a telemetry step's or a tool body's, in ``chain.log`` beside the audit folder, in the call's logs zone
(``logs_zone``). A line holds the exception's type name, never its message or traceback, which can carry argument
values (SC-009)."""

from __future__ import annotations

import json
import os
import stat
from datetime import UTC, datetime

from benchhand_core.middleware.logs_zone import PROJECT_LOGS, open_zone
from benchhand_core.middleware.step import CallState

CHAIN_LOG = PROJECT_LOGS / "chain.log"
"""The chain log, relative to the project root."""


def write(call: CallState, code: str, where: str, error: Exception) -> None:
    """Append the line for ``error``, raised at ``where`` (such as ``telemetry.commit``), to the call's chain log.

    Never raises. The chain drops a write that fails, because it has nowhere left to report it."""
    line = {
        "time": datetime.now(UTC).isoformat(),
        "session_id": call.context.session_id,
        "call_id": call.context.call_id,
        "code": code,
        "where": where,
        "error": type(error).__name__,
    }
    if call.descriptor is not None:  # an unknown name is never copied (FR-066)
        line["tool"] = call.descriptor.name
    try:
        _append(call, json.dumps(line, sort_keys=True) + "\n")
    except OSError:
        return


def _append(call: CallState, text: str) -> None:
    """Append ``text`` to the chain log of the call's logs zone. ``O_NONBLOCK`` makes a FIFO in the log's place
    open at once rather than wait for a reader, and ``fstat`` then shows it isn't a regular file, so nothing is
    written, as for an unwritable log. The log is opened in the zone's folder through its held descriptor."""
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    with open_zone(call.context, refused=call.refused_folder) as zone:
        log = os.open(CHAIN_LOG.name, flags, 0o666, dir_fd=zone.descriptor)
        try:
            if stat.S_ISREG(os.fstat(log).st_mode):
                os.write(log, text.encode("utf-8"))
        finally:
            os.close(log)
