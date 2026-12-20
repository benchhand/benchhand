# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Quiet OCCT logs for the kernel workers (spec 016, FR-012; research R10; bead bhn-bjed).

OCCT prints through the default messenger's printers: a console printer writes banners such as ``Statistics on
Transfer`` to standard output, in green ANSI escapes. ``install`` removes every default printer and adds one that
collects each message in an OCCT report instead, so no banner byte and no escape reaches descriptor 1 or 2.
``drain`` hands the collected messages over, in OCCT's order of gravity, each as a ``{"level", "message"}`` row
whose level is a ``$/log`` level: the provider sends each row as one ``$/log`` line (``benchhand_kernel.capture``).

A Python subclass of OCCT's printer isn't possible under OCP (it has no constructor), and the report printer
needs none. The worker also points descriptors 1 and 2 at a pipe of its own for each part
(``benchhand_kernel.worker``), so anything a printer this module doesn't know writes there is captured with the part's
output, never on the protocol stream: that is research R10's backstop.

OCCT is imported when ``install`` runs, so this module imports in an environment without a kernel."""

from __future__ import annotations

from collections.abc import Collection
from typing import Any

MAX_MESSAGES = 100
"""The most messages one ``drain`` returns; the rest are dropped and counted in a last row."""
MAX_CHARS = 1000
"""The longest message kept, in characters, so a part's whole reply stays far inside the worker's value bound."""
_report: Any = None
_printer: Any = None
_levels: tuple[tuple[Any, str], ...] = ()


def install() -> None:
    """Silence OCCT's default message printers and start collecting its messages. Idempotent: a second call keeps
    the messages already collected, and sets the printer's level again, because CadQuery lowers every printer's
    level to ``Fail`` when it is imported, which would leave this one deaf to the rest."""
    global _report, _printer, _levels  # noqa: PLW0603 - one report per process, like OCCT's own messenger
    if _report is not None:
        _printer.SetTraceLevel(_levels[0][0])
        return
    from OCP.Message import (  # noqa: PLC0415
        Message,
        Message_Gravity,
        Message_Printer,
        Message_PrinterToReport,
        Message_Report,
    )

    messenger = Message.DefaultMessenger_s()
    messenger.RemovePrinters(Message_Printer.get_type_descriptor_s())  # every printer is of this kind
    report = Message_Report()
    printer = Message_PrinterToReport()
    printer.SetReport(report)
    printer.SetTraceLevel(Message_Gravity.Message_Trace)
    messenger.AddPrinter(printer)
    _printer = printer
    _levels = (
        (Message_Gravity.Message_Trace, "debug"),
        (Message_Gravity.Message_Info, "info"),
        (Message_Gravity.Message_Warning, "warning"),
        (Message_Gravity.Message_Alarm, "warning"),
        (Message_Gravity.Message_Fail, "error"),
    )
    _report = report


def drain(levels: Collection[str] | None = None) -> list[dict[str, str]]:
    """The messages OCCT sent since the last drain, as ``{"level", "message"}`` rows, lowest gravity first and at
    most ``MAX_MESSAGES``. With ``levels``, a message of another level is dropped. Empty when ``install`` hasn't
    run."""
    if _report is None:
        return []
    rows: list[dict[str, str]] = []
    dropped = 0
    for gravity, level in _levels:
        if levels is not None and level not in levels:
            continue
        for alert in _report.GetAlerts(gravity):
            text = str(alert.GetMessageKey()).strip()
            if not text:
                continue
            if len(rows) < MAX_MESSAGES:
                rows.append({"level": level, "message": text[:MAX_CHARS]})
            else:
                dropped += 1
    _report.Clear()
    if dropped:
        rows.append({"level": "warning", "message": f"{dropped} more OCCT messages were dropped"})
    return rows
