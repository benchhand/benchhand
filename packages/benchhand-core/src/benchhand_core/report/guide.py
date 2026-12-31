# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The build guide of a build, ``report/assembly.html`` (design-v8.7 §10, O13; §14 M4.10, bead bhn-hdcaj.10).

:func:`render_guide` sets out the report's steps (:mod:`benchhand_core.report.steps`) in the assembly sequence, one
section each: its kind, its part and the part that receives it, each with its title where the report names one,
the interface, the direction, the sub-build it belongs to, the hold fields, the build's tool reach result (M6.7b), the
written instructions, and the part occurrences it puts in place and takes out. The viewer shows the scene at each
step; the guide names what changes.

The page is static HTML with no script, its styles inline and a content security policy that allows no request, so
it opens from a ``file://`` path, whatever the path holds, with no network. Every string from the report is escaped.
Its bytes depend on the report alone, so two renders of one report are the same bytes."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from html import escape
from typing import Any

from benchhand_contracts.models.report.report_schema import BuildReport

__all__ = ["render_guide"]

_HEAD = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
body {{ margin: 2rem auto; max-width: 52rem; padding: 0 1rem; font: 15px/1.5 system-ui, sans-serif; color: #1c2228; }}
section {{ border-top: 1px solid #c9d1d9; padding: .5rem 0 1rem; }}
dl {{ display: grid; grid-template-columns: max-content 1fr; gap: .15rem 1rem; margin: .5rem 0; }}
dt {{ font-weight: 600; }}
dd {{ margin: 0; }}
</style>
</head>
<body>
<main>
"""
_TAIL = "</main>\n</body>\n</html>\n"


def render_guide(report: BuildReport) -> bytes:
    """The bytes of ``report/assembly.html`` for ``report``, whose steps aren't empty."""
    document = report.model_dump(mode="json", by_alias=True, exclude_none=True)
    steps: Sequence[Mapping[str, Any]] = document["steps"]
    titles = {row["pn"]: row["title"] for row in (*document["bom"], *document["furnished"])}
    product = document["identity"].get("title", "the product")
    title = f"Build guide: {product} {document['version']}"
    lines = [_HEAD.format(title=escape(title)), f"<h1>{escape(title)}</h1>\n"]
    lines.append(
        f"<p>{len(steps)} steps, in the order of the assembly sequence. The build's viewer shows the scene at each "
        "step. Hold and cure figures are copied from the record as authored; the save checks judge them.</p>\n"
    )
    for number, step in enumerate(steps, start=1):
        lines.append(_section(number, step, titles))
    lines.append(_TAIL)
    return "".join(lines).encode("utf-8")


def _section(number: int, step: Mapping[str, Any], titles: Mapping[str, str]) -> str:
    rows = [
        ("Kind", step["kind"]),
        ("Part", _part(step["part"], titles)),
        ("Into", _part(step.get("into"), titles)),
        ("Interface", step.get("interface")),
        ("Direction", _vector(step.get("direction"))),
        ("Sub-build", step.get("sub_build")),
        ("Hold for (as authored)", _fact(step.get("duration"))),
        ("Fixture", step.get("fixture")),
        ("Orientation", _vector(step.get("orientation"))),
        ("Cure (as authored)", _cure(step.get("cure"))),
        ("Tool reach", _reach(step.get("tool_reach"))),
        ("Puts in place", _paths(step["installs"])),
        ("Takes out", _paths(step["removes"])),
    ]
    listed = "".join(
        f"<dt>{name}</dt><dd>{escape(value)}</dd>\n" for name, value in rows if value is not None
    )
    instructions = step.get("instructions")
    if instructions:
        told = "<ol>\n" + "".join(f"<li>{escape(each)}</li>\n" for each in instructions) + "</ol>\n"
    else:
        told = "<p>The record gives no instructions for this step.</p>\n"
    ident = escape(step["id"])
    return f'<section id="step-{ident}">\n<h2>Step {number}: {ident}</h2>\n<dl>\n{listed}</dl>\n{told}</section>\n'


def _reach(result: Mapping[str, Any] | None) -> str | None:
    """The build's ``assembly.tool_reach`` result of the step: its status and reason, then the line the check gave."""
    if result is None:
        return None
    reason = result.get("reason")
    named = result["status"] if reason is None else f"{result['status']} ({reason})"
    return f"{named}: {result['message']}"


def _part(ref: str | None, titles: Mapping[str, str]) -> str | None:
    if ref is None:
        return None
    title = titles.get(ref)
    return ref if title is None else f"{ref}, {title}"


def _vector(value: Iterable[float] | None) -> str | None:
    return None if value is None else "[" + ", ".join(_number(each) for each in value) + "]"


def _number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else repr(float(value))


def _paths(paths: Sequence[str]) -> str | None:
    return ", ".join(paths) if paths else None


def _fact(fact: Mapping[str, Any] | None) -> str | None:
    """A quantity fact as text: its value and units when known, else its status and reason."""
    if fact is None:
        return None
    if fact["status"] != "known":
        return f"{fact['status']}: {fact['reason']}"
    value = fact["value"]
    if "value" in value:
        return f"{_number(value['value'])} {value['units']}"
    return f"{_number(value['lower'])} to {_number(value['upper'])} {value['units']}"


def _cure(cure: Mapping[str, Any] | None) -> str | None:
    if cure is None:
        return None
    time = _fact(cure["time"])
    temperature = _fact(cure.get("temperature"))
    return time if temperature is None else f"{time} at {temperature}"
