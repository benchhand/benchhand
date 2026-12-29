# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The report of a build in its build tree (design-v8.7 §10 Reports and PDF, §14 M4.1).

``write_report`` puts four files under ``report/``: ``report.json``, the contract's bytes; ``index.html``, one static
page that embeds those bytes and renders them with plain JavaScript; ``report.pdf``, which Typst sets from the same
bytes; and ``bom.csv``, the BOM roll-up's rows, the authored purchasing fields apart from the derived order
identity and sourcing [C-30]. A report with assembly steps adds a fifth, ``assembly.html``, the build guide
(:mod:`benchhand_core.report.guide`; M4.10). The page and the PDF list the steps too. The PDF is set with Typst's embedded fonts only, system fonts off, no creation date,
and any compiler warning refused, so two renders of one report give the same bytes. The template imports no package
and reads no file, so the render needs no network. Every file is rendered before anything is written."""

from __future__ import annotations

import base64
import csv
import io
import json
from collections.abc import Mapping, Sequence
from importlib.resources import files
from pathlib import Path

import typst
from benchhand_contracts.models.report.report_schema import BuildReport, ReportBomRow

from benchhand_core.report.build import BuildOutcome, ReportRefusedError, build_report
from benchhand_core.report.guide import render_guide
from benchhand_core.storage.atomic import write_atomic

__all__ = [
    "ASSEMBLY_PATH",
    "BOM_COLUMNS",
    "BOM_PATH",
    "BuildOutcome",
    "INDEX_PATH",
    "JSON_PATH",
    "PDF_PATH",
    "RenderedReport",
    "ReportRefusedError",
    "bom_csv",
    "build_report",
    "render_report",
    "report_compiler",
    "write_report",
]

JSON_PATH = "report/report.json"
INDEX_PATH = "report/index.html"
PDF_PATH = "report/report.pdf"
BOM_PATH = "report/bom.csv"
ASSEMBLY_PATH = "report/assembly.html"
"""The build guide: rendered only for a report with steps, as the build plans it only for a project with
operations (design-v8.7 §2 Required outputs, O13)."""
BOM_COLUMNS = (
    "pn",
    "revision",
    "quantity",
    "supply",
    "designation",
    "manufacturer",
    "mpn",
    "supplier",
    "order_identity",
    "sourcing",
)
_REPORT_SLOT = "@@REPORT@@"
_IMAGES_SLOT = "@@IMAGES@@"
_TEMPLATE = "report.typ"

RenderedReport = dict[str, bytes]


def _asset(name: str) -> str:
    return files(__name__).joinpath(name).read_text(encoding="utf-8")


_NULL_BEND = ("bendDeduction", "outsideSetback")
"""The bend table row's required fields that are null where the figure is undefined, as for a hem
(``cad-app/unfold``): ``exclude_none`` drops a null, so :func:`_json` puts these back."""


def _json(report: BuildReport) -> str:
    document = report.model_dump(mode="json", by_alias=True, exclude_none=True)
    for part in document.get("sheet", []):
        for bend in part.get("flat", {}).get("bends", []):
            for name in _NULL_BEND:
                bend.setdefault(name, None)
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def _page(text: str, images: Mapping[str, bytes]) -> bytes:
    """The HTML page with ``text`` in its data script and the pictures, each as a ``data:`` URI by its role, in its
    own. ``<`` is escaped, so no string in the report can end the script element; JSON reads the escape back as the
    same character. The pictures are in the page only: the PDF names them, and so stays the same bytes."""
    head, _, tail = _asset("page.html").partition(_REPORT_SLOT)
    middle, _, end = tail.partition(_IMAGES_SLOT)
    uris = {
        role: "data:image/png;base64," + base64.b64encode(data).decode("ascii")
        for role, data in sorted(images.items())
    }
    pictures = json.dumps(uris, ensure_ascii=True)
    return (head + text.replace("<", "\\u003c") + middle + pictures.replace("<", "\\u003c") + end).encode(
        "utf-8"
    )


def report_compiler(report: BuildReport) -> typst.Compiler:
    """The Typst compiler of ``report/report.pdf`` for ``report``: the template, rooted at its own folder, with
    ``report.json``'s text as its one input and Typst's embedded fonts only."""
    template = files(__name__).joinpath(_TEMPLATE)
    return typst.Compiler(
        input=template.read_bytes(),
        root=Path(str(template)).parent,
        ignore_system_fonts=True,
        sys_inputs={"report": _json(report)},
    )


def _pdf(report: BuildReport) -> bytes:
    try:
        output, warnings = report_compiler(report).compile_with_warnings()
    except typst.TypstError as error:
        raise ReportRefusedError(f"Typst refused the report: {error.message}") from error
    if warnings:
        raise ReportRefusedError(f"Typst warned while setting the report: {warnings[0].message}")
    if not isinstance(output, bytes):
        raise ReportRefusedError("Typst gave no single PDF for the report")
    return output


def bom_csv(rows: Sequence[ReportBomRow]) -> bytes:
    """The bytes of ``report/bom.csv`` for a report's BOM ``rows``, under :data:`BOM_COLUMNS`."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(BOM_COLUMNS)
    for row in rows:
        writer.writerow(
            (
                row.pn,
                row.revision,
                row.quantity,
                row.supply.value,
                row.designation or "",
                row.manufacturer or "",
                row.mpn or "",
                row.supplier or "",
                row.order_identity or "",
                row.sourcing.value,
            )
        )
    return out.getvalue().encode("utf-8")


def render_report(
    report: BuildReport, *, limit: int | None = None, images: Mapping[str, bytes] | None = None
) -> RenderedReport:
    """The bytes of each report file by its path in the build tree. ``images`` gives the bytes of each picture the
    report lists, by its path: the page shows them. ``ReportRefusedError`` when Typst refuses or warns, or, given a
    ``limit``, when ``report.json`` alone is past it, before Typst sets anything."""
    text = _json(report)
    size = len(text.encode("utf-8"))
    if limit is not None and size > limit:
        raise ReportRefusedError(f"{JSON_PATH} would be {size} bytes, past the {limit} a build output holds")
    rendered = {
        JSON_PATH: text.encode("utf-8"),
        INDEX_PATH: _page(text, images or {}),
        PDF_PATH: _pdf(report),
        BOM_PATH: bom_csv(report.bom),
    }
    if report.steps:
        rendered[ASSEMBLY_PATH] = render_guide(report)
    return rendered


def write_report(build_root: Path, report: BuildReport) -> None:
    """Render ``report`` and write its files under ``build_root``. Nothing is written when a render fails; each
    file goes to a temporary name and is renamed over its target."""
    rendered = render_report(report)
    (build_root / "report").mkdir(parents=True, exist_ok=True)
    for path, data in rendered.items():
        write_atomic(build_root / path, data)
