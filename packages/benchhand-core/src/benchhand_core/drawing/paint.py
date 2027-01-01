# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The painter's stages: take one snapshot of the list and validate it, hold it to the guards, cross-check Typst's own
measure of every text and image against the list's boxes, then compile the PDF (see ``benchhand_core.drawing``).

``paint_sheet`` runs the stages after the snapshot in a child process (``benchhand_core.paint_worker``) with a deadline and a memory limit.
``paint_in_process`` runs them in the caller's process, for a caller that bounds the process itself."""

from __future__ import annotations

import base64
import binascii
import json
import math
import os
import selectors
import signal
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Any

import typst
from benchhand_contracts.models.drawing.sheet_schema import SheetFinding
from benchhand_contracts.schema_ids import contract_id
from benchhand_contracts.validation import ContractViolation, validate

from benchhand_core import paint_worker
from benchhand_core.drawing.guard import MAX_SHEET_BYTES, OVER_BUDGET, budget_findings, pages, preflight

SHEET_SCHEMA_ID = contract_id("drawing/sheet.schema.json")
PDF_STANDARDS: list[typst.PDFStandard] = ["a-3a", "ua-1"]
METRIC_TOLERANCE_MM = 0.001
"""How far Typst's measure of a text or an image may differ from the list's box, in mm, on each side."""
_TEMPLATE = "sheet.typ"
_GLYPH_REFUSAL = "could not be displayed"
"""What Typst 0.15's PDF/A export says of a text that its font can't display."""

INVALID = "sheet.invalid"
TEXT_METRICS = "sheet.text_metrics"
IMAGE_METRICS = "sheet.image_metrics"
GLYPH_MISSING = "sheet.glyph_missing"
TYPST_WARNING = "sheet.typst_warning"
TYPST_ERROR = "sheet.typst_error"
RENDER_LIMIT = "sheet.render_limit"

MAX_PDF_BYTES = 64 * 1024 * 1024
_REPLY_SLACK = 1024 * 1024
"""What a reply holds beside its PDF: the JSON around the base64."""
_STDERR_TAIL = 2000
"""How much of the child's stderr a finding names: a traceback's last frames and its exception line."""
_WATCH_S = 0.25
"""The pause between two reads of the child's resident size, where the child can't limit its own address space."""
_BLIND_S = 10.0
"""How long a live child may go with no readable resident size before the render is refused."""
_PS = "/bin/ps"
_PS_TIMEOUT_S = 5.0
_STDERR_KEPT = 8192
_CHUNK = 65536
_REAP_SECONDS = 5.0


@dataclass(frozen=True)
class RenderLimits:
    """What the child that renders a sheet may use: wall-clock seconds, then memory in bytes. The memory is the child's
    address space; on macOS, which can't limit that, it is the child's resident size, watched by the parent."""

    timeout_s: float = 120.0
    memory_bytes: int = 6 * 1024**3


class SheetRefusedError(Exception):
    """A stage refused the sheet, so no PDF exists. ``findings`` name each cause by its code."""

    def __init__(self, findings: Sequence[SheetFinding]) -> None:
        super().__init__("; ".join(f"{f.code}: {f.message}" for f in findings))
        self.findings = tuple(findings)

    @classmethod
    def with_finding(cls, code: str, message: str) -> SheetRefusedError:
        """A refusal with the one finding."""
        return cls([SheetFinding(code=code, message=message[:4000])])


def _refused(code: str, message: str) -> SheetRefusedError:
    return SheetRefusedError.with_finding(code, message)


def sheet_text(document: Mapping[str, Any], max_bytes: int | None = None) -> str:
    """The text of ``sheet.json`` that the PDF attaches: the list with sorted keys, one space of indent and a final
    newline, so one list is one text. A NaN or an infinity has no text in JSON, so ``ValueError``. With ``max_bytes``,
    the text is counted as it is written, and a list past the bound is refused (``sheet.over_budget``) before the rest of
    it is written."""
    encoder = json.JSONEncoder(indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False)
    chunks: list[str] = []
    size = 1  # the final newline
    for chunk in encoder.iterencode(document):
        size += len(chunk.encode())
        if max_bytes is not None and size > max_bytes:
            raise _refused(OVER_BUDGET, f"the sheet's text is over {max_bytes} bytes")
        chunks.append(chunk)
    return "".join(chunks) + "\n"


def sheet_compiler(text: str) -> typst.Compiler:
    """The Typst compiler of a sheet's PDF: the template, with the sheet's text (``sheet_text``) as its one input and
    Typst's embedded fonts only."""
    template = files(__name__).joinpath(_TEMPLATE)
    return typst.Compiler(
        input=template.read_bytes(),
        root=Path(str(template)).parent,
        ignore_system_fonts=True,
        sys_inputs={"sheet": text},
    )


def _snapshot(document: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    """The one text of the list, and its parse, validated. Every later stage reads this text or its parse, never the
    caller's object, which may change under them."""
    try:
        text = sheet_text(document, MAX_SHEET_BYTES)
    except (TypeError, ValueError) as error:
        raise _refused(INVALID, f"the painted list has no JSON text: {error}") from error
    parsed: dict[str, Any] = json.loads(text)
    try:
        validate(SHEET_SCHEMA_ID, parsed)
    except ContractViolation as violation:
        raise _refused(INVALID, f"the painted list isn't a DrawingSheet: {violation}") from violation
    findings = budget_findings(parsed)
    if findings:
        raise SheetRefusedError(findings)
    return text, parsed


def _reason(error: RuntimeError) -> str:
    """TypstError is a RuntimeError with a message; a query reports a failed compile as a bare RuntimeError."""
    return error.message if isinstance(error, typst.TypstError) else str(error)


def _measured(text: str, label: str) -> list[list[float]]:
    """Typst's measure of what ``label`` marks. Each query takes its own compiler: one compiler reads its in-memory
    template once."""
    try:
        compiler = sheet_compiler(text)
        measured: list[list[float]] = json.loads(
            typst.Compiler.query(compiler, label, field="value", one=True)
        )
        return measured
    except RuntimeError as error:
        raise _refused(TYPST_ERROR, f"Typst refused the sheet: {_reason(error)}") from error


def _size(box: Mapping[str, float], rotated: bool = False) -> tuple[float, float]:
    width, height = box["x1"] - box["x0"], box["y1"] - box["y0"]
    return (height, width) if rotated else (width, height)


def _differs(measured: Sequence[float], expected: tuple[float, float]) -> bool:
    """True unless both sides are within the tolerance; a NaN never is."""
    return not all(abs(m - e) <= METRIC_TOLERANCE_MM for m, e in zip(measured, expected, strict=True))


def _compare(
    code: str,
    what: str,
    labels: Sequence[str],
    expected: Sequence[tuple[float, float]],
    measured: list[list[float]],
) -> list[SheetFinding]:
    if len(measured) != len(expected):
        return [
            SheetFinding(
                code=code, message=f"Typst measured {len(measured)} {what}s, the sheet holds {len(expected)}"
            )
        ]
    return [
        SheetFinding(
            code=code,
            message=(
                f"{label}: Typst sets it {m[0]:.3f} x {m[1]:.3f} mm, the sheet's box is {e[0]:.3f} x {e[1]:.3f}"
            ),
        )
        for label, e, m in zip(labels, expected, measured, strict=True)
        if _differs(m, e)
    ]


def _text_findings(document: Mapping[str, Any], measured: list[list[float]]) -> list[SheetFinding]:
    texts = [item for sheet in pages(document) for item in sheet["items"] if item["kind"] == "text"]
    labels = [repr(t["text"]) for t in texts]
    expected = [_size(t["box"], t["rotated"]) for t in texts]
    return _compare(TEXT_METRICS, "text", labels, expected, measured)


def _image_findings(document: Mapping[str, Any], measured: list[list[float]]) -> list[SheetFinding]:
    views = [view for sheet in pages(document) for view in sheet["views"]]
    return _compare(
        IMAGE_METRICS,
        "image",
        [f"view {v['id']!r}" for v in views],
        [_size(v["box"]) for v in views],
        measured,
    )


def _cross_check(text: str, document: Mapping[str, Any]) -> None:
    """Refuse a sheet whose texts or images Typst measures otherwise than the boxes the checks used."""
    findings = _text_findings(document, _measured(text, "<text-sizes>")) + _image_findings(
        document, _measured(text, "<image-sizes>")
    )
    if findings:
        raise SheetRefusedError(findings)


def _pdf(text: str) -> bytes:
    """Compile with the PDF/A and PDF/UA profiles, which make Typst refuse a glyph the font lacks, and refuse any
    warning."""
    try:
        output, warnings = sheet_compiler(text).compile_with_warnings(
            format="pdf", pdf_standards=PDF_STANDARDS
        )
    except RuntimeError as error:
        reason = _reason(error)
        raise _refused(
            GLYPH_MISSING if _GLYPH_REFUSAL in reason else TYPST_ERROR, f"Typst refused the sheet: {reason}"
        ) from error
    if warnings:
        raise SheetRefusedError(
            [SheetFinding(code=TYPST_WARNING, message=str(w.message)[:4000]) for w in warnings]
        )
    if not isinstance(output, bytes):
        raise _refused(TYPST_ERROR, "Typst gave no single PDF for the sheet")
    if len(output) > MAX_PDF_BYTES:
        raise _refused(OVER_BUDGET, f"the sheet's PDF is over {MAX_PDF_BYTES} bytes")
    return output


def render(text: str) -> bytes:
    """The stages after the snapshot, on the sheet's text: the guards, the cross-check, the PDF."""
    document: dict[str, Any] = json.loads(text)
    findings = preflight(document)
    if findings:
        raise SheetRefusedError(findings)
    _cross_check(text, document)
    return _pdf(text)


def paint_in_process(document: Mapping[str, Any]) -> bytes:
    """The bytes of the sheet's PDF, with the stages run in this process, so with no deadline and no memory limit. One
    snapshot of ``document`` is validated, measured, painted and attached: a change to the caller's object after
    the call began changes none of them. Refusals are those of ``paint_sheet``, bar ``sheet.render_limit``."""
    text, _ = _snapshot(document)
    return render(text)


def _reap(process: subprocess.Popen[bytes]) -> None:
    """Kill the child's process group, which holds any thread or helper it started, and wait for it."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        process.kill()
    try:
        process.wait(timeout=_REAP_SECONDS)
    except subprocess.TimeoutExpired:  # pragma: no cover - a killed child that stays
        process.kill()


def _reply_cap() -> int:
    """The most bytes of a reply that carries a PDF within its cap: its base64 and the JSON around it."""
    return 4 * ((MAX_PDF_BYTES + 2) // 3) + _REPLY_SLACK


def _feed(
    process: subprocess.Popen[bytes], selector: selectors.BaseSelector, data: memoryview, sent: int
) -> int:
    """Write the next chunk of ``data`` to the child's stdin, and close it when the child won't read or all is sent."""
    stdin = process.stdin
    assert stdin is not None  # noqa: S101 - Popen made the pipe
    try:
        sent += os.write(stdin.fileno(), data[sent : sent + _CHUNK])
    except BrokenPipeError:
        sent = len(data)  # the child ended without reading it all: its exit code says why
    if sent >= len(data):
        selector.unregister(stdin)
        stdin.close()
    return sent


def _watch(process: subprocess.Popen[bytes], selector: selectors.BaseSelector) -> None:
    """Register the child's three pipes, none of which blocks."""
    for pipe, name in ((process.stdin, "in"), (process.stdout, "out"), (process.stderr, "err")):
        assert pipe is not None  # noqa: S101 - Popen made the pipes
        os.set_blocking(pipe.fileno(), False)
        selector.register(pipe, selectors.EVENT_WRITE if name == "in" else selectors.EVENT_READ, name)


def _take(
    key: selectors.SelectorKey, selector: selectors.BaseSelector, out: bytearray, err: bytearray
) -> None:
    """Read what the child wrote to stdout or stderr. Stdout is held to the cap, stderr to its last bytes."""
    chunk = os.read(key.fd, _CHUNK)
    if not chunk:
        selector.unregister(key.fileobj)
    elif key.data == "err":
        err += chunk
        del err[:-_STDERR_KEPT]
    else:
        out += chunk
        if len(out) > _reply_cap():
            raise _refused(OVER_BUDGET, f"the renderer's reply is over {_reply_cap()} bytes")


def _resident_bytes(pid: int, timeout_s: float = _PS_TIMEOUT_S) -> int | None:
    """The resident size of process ``pid`` in bytes, read with ``ps`` within ``timeout_s``; None when it can't be read
    (the process has ended, or ``ps`` gave nothing in time)."""
    try:
        done = subprocess.run(  # noqa: S603 - a fixed program and a number, never a shell
            [_PS, "-o", "rss=", "-p", str(pid)],
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout_s,
        )
        return int(done.stdout.strip()) * 1024 if done.returncode == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


class _ResidentWatch:
    """Reads a child's resident size on the monotonic clock, one read every ``_WATCH_S`` however often the caller steps,
    and refuses the render (``sheet.render_limit``) for a reading past the limit, or for a child that is alive and
    unreadable for ``_BLIND_S``. A reading past the limit counts even if the child has ended since: it was alive when
    read. A child that has ended and can't be read is no failed read."""

    def __init__(self, process: subprocess.Popen[bytes], limit_bytes: int) -> None:
        self._process = process
        self._limit = limit_bytes
        self._next_at = self._seen_at = time.monotonic()

    def due_in(self) -> float:
        """Seconds until the next read."""
        return max(self._next_at - time.monotonic(), 0.0)

    def step(self, deadline: float) -> None:
        """Read the size if a read is due, within the time left to ``deadline``."""
        now = time.monotonic()
        if now < self._next_at:
            return
        resident = _resident_bytes(self._process.pid, min(_PS_TIMEOUT_S, max(deadline - now, 0.001)))
        now = self._next_at = time.monotonic()
        self._next_at += _WATCH_S
        if resident is None:
            if self._process.poll() is None and now - self._seen_at > _BLIND_S:
                raise _refused(
                    RENDER_LIMIT,
                    f"the renderer's resident memory couldn't be read for {_BLIND_S:g} s while it ran",
                )
            return
        self._seen_at = now
        if resident > self._limit:
            raise _refused(
                RENDER_LIMIT,
                f"the renderer's resident memory, {resident} bytes, passed its {self._limit} byte limit",
            )


def _finish(process: subprocess.Popen[bytes], deadline: float, watch: _ResidentWatch | None) -> None:
    """Wait for the child to end by ``deadline``, watching its size until it does."""
    while process.poll() is None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(process.args, 0)
        try:
            process.wait(timeout=remaining if watch is None else min(remaining, watch.due_in()))
        except subprocess.TimeoutExpired:
            pass
        if watch is not None and process.poll() is None:
            watch.step(deadline)


def _exchange(
    process: subprocess.Popen[bytes], data: bytes, timeout_s: float, resident_limit: int | None = None
) -> tuple[bytes, bytes]:
    """Send ``data`` to the child and read its two streams to their end within ``timeout_s``. Stdout is held to the most
    a reply with a PDF within its cap can be, so a runaway child fills no more than that; stderr keeps its last bytes.
    With ``resident_limit``, the child's resident size is read every ``_WATCH_S``, on the clock and not once per chunk,
    until the child ends, and a child past it is refused. ``subprocess.TimeoutExpired`` at the deadline."""
    deadline = time.monotonic() + timeout_s
    out, err = bytearray(), bytearray()
    sent, view = 0, memoryview(data)
    watch = None if resident_limit is None else _ResidentWatch(process, resident_limit)
    with selectors.DefaultSelector() as selector:
        _watch(process, selector)
        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(process.args, timeout_s)
            for key, _ in selector.select(remaining if watch is None else min(remaining, watch.due_in())):
                if key.data == "in":
                    sent = _feed(process, selector, view, sent)
                else:
                    _take(key, selector, out, err)
            if watch is not None:
                watch.step(deadline)
    _finish(process, deadline, watch)
    return bytes(out), bytes(err)


def _resident_limit(limits: RenderLimits) -> int | None:
    """The resident size the parent holds the child to, where the child can't limit its own address space."""
    return None if paint_worker.limits_address_space() else limits.memory_bytes


def _child(text: str, limits: RenderLimits) -> tuple[int, bytes, bytes]:
    env = {
        **os.environ,
        paint_worker.MEMORY_ENV: str(limits.memory_bytes),
        paint_worker.CPU_ENV: str(math.ceil(limits.timeout_s) + 2),
    }
    with subprocess.Popen(  # noqa: S603 - this interpreter and a fixed module, never a shell
        [sys.executable, "-m", "benchhand_core.paint_worker"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        start_new_session=True,
    ) as process:
        try:
            out, err = _exchange(process, text.encode("utf-8"), limits.timeout_s, _resident_limit(limits))
        except subprocess.TimeoutExpired:
            raise _refused(
                RENDER_LIMIT, f"the renderer ran past its {limits.timeout_s:g} s deadline"
            ) from None
        finally:
            if process.poll() is None:
                _reap(process)
        return process.returncode, out, err


def _reply(returncode: int, out: bytes, err: bytes) -> bytes:
    if returncode != 0:
        tail = err.decode("utf-8", "replace").strip()[-_STDERR_TAIL:]
        raise _refused(
            RENDER_LIMIT,
            f"the renderer ended with code {returncode}, past its memory or CPU limit or by a fault: {tail}",
        )
    if len(out) > _reply_cap():
        raise _refused(OVER_BUDGET, "the renderer's reply is over its bound")
    try:
        reply = json.loads(out)
        if "findings" in reply:
            raise SheetRefusedError([SheetFinding(**f) for f in reply["findings"]])
        pdf = base64.b64decode(reply["pdf"], validate=True)
    except (ValueError, KeyError, TypeError, binascii.Error) as error:
        raise _refused(RENDER_LIMIT, f"the renderer's reply is unreadable: {error}") from error
    if not pdf:
        raise _refused(RENDER_LIMIT, "the renderer's reply holds an empty PDF")
    if len(pdf) > MAX_PDF_BYTES:
        raise _refused(OVER_BUDGET, f"the sheet's PDF is over {MAX_PDF_BYTES} bytes")
    return pdf


def paint_sheet(document: Mapping[str, Any], limits: RenderLimits = RenderLimits()) -> bytes:  # noqa: B008
    """The bytes of the sheet's PDF. One snapshot of ``document`` is validated and sent to a child process, which
    measures, paints and attaches that snapshot within ``limits``. ``SheetRefusedError`` when the list isn't a
    ``DrawingSheet`` or passes a budget, when a guard refuses it (an SVG that links out, an item off the page, a title
    block value or label that isn't the one painted, a scale that isn't the painted one, an overlap), when Typst's measure of a text or an image isn't the list's
    box, when a text holds a glyph the font lacks, when Typst warns or refuses, or when the child passes its deadline
    or memory limit."""
    text, _ = _snapshot(document)
    return _reply(*_child(text, limits))
