# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of drawing: the part sheets of the kernel provider's draw_sheet (design-v8.7 §10 Part sheets, M4.11; the section codes are M4.13's).

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "drawing.characteristic_missing": "a part sheet's painted list leaves out a [drawing] dimension or tolerance, drops its value or tolerance, or paints it on another feature, so the sheet is refused",
    "drawing.feature_unknown": "a [drawing] feature id names no feature of the part's features.json, or no face of the part's STEP holds its witness points, so the sheet is refused",
    "drawing.layout_unplaced": "the part sheet's automatic placer finds no placement for an annotation that passes the overlap lint, so the sheet is refused",
    "drawing.over_budget": "a part sheet's request or drawing passes one of the sheet's bounds: views, annotations, sampled edge points, cut faces, painted items, view SVG bytes, reply bytes or scale, so the sheet is refused",
    "drawing.section_undefined": "a section view's cutting plane isn't fixed by its through references and normal_axis: they lie in no one plane, name no axis, or leave it free, a normal_axis names other than one reference, or no view of the sheet shows the plane edge-on, so the sheet is refused",
    "drawing.sheet_too_small": "none of the part sheet's sheet sizes holds its views and annotations, so the sheet is refused",
    "drawing.tolerance_invalid": "a [drawing] tolerance frame is invalid GD&T: a datum on a form tolerance, none on another, a datum label that datum_features doesn't declare, or a tolerance on a basic dimension",
    "drawing.unsupported": "a [drawing] table asks for a view, field or feature the part-sheet layer doesn't draw, so the sheet is refused",
    "extension.angle": "an extension line on a part sheet isn't square to its dimension line",
    "extension.detached": "an extension line on a part sheet doesn't start at its feature's edge or axis",
    "extension.gap": "an extension line on a part sheet leaves its feature with a gap other than 1 mm",
    "extension.off_dimension": "an extension line on a part sheet misses its painted dimension line",
    "extension.on_outline": "an extension line on a part sheet lies on the part outline",
    "extension.overshoot": "an extension line on a part sheet passes its dimension line by other than 2 mm",
    "frame.detached": "a tolerance frame on a feature of size isn't painted beneath that feature's size dimension, on its leader's shoulder",
    "frame.leader": "a tolerance frame on a feature of size has a leader of its own, or one on a surface has none",
    "frame.leader_target": "a tolerance frame's leader doesn't end on its surface's edge, or ends inside a hole",
    "frame.location_undefined": "a position frame's basic dimensions from its datums don't fix its feature's theoretically exact location",
    "overlap.annotation": "a text or frame on a part sheet overlaps another annotation's text or frame, or lies under a section's arrowhead or solid fill",
    "overlap.dimension_line": "a dimension line on a part sheet crosses a view",
    "overlap.geometry": "a text or frame on a part sheet lies over the view geometry, or a section's cutting-plane marks lie over a view other than their parent",
    "overlap.line": "a text or frame on a part sheet is crossed by an annotation line",
    "overlap.view": "two views on a part sheet are closer than 5 mm",
    "section.hatch": "a section view's cut faces on a part sheet aren't lined as one part: a face with no fill, a part lined two ways, a lining over a face's own hole, a lining off the 45 degree angle or the spacing that fits the typical width, a lining under the least spacing or density, a solid fill where a lining is due, or a solid fill that leaves its face bare, paints over a hole or past the outline, or paints twice",
    "section.no_material": "a section view's cutting plane on a part sheet cuts no material of the part",
    "section.plane_marked": "a section view's cutting-plane line, arrowheads, letters or label are missing from its painted parent view or beneath it, or painted beside marks it doesn't draw",
    "sheet.outside": "an annotation or a view on a part sheet is outside the drawing frame or on the title block",
    "title.overflow": "a title block value on a part sheet doesn't fit its cell",
    "title.placeholder": "a title block value on a part sheet is blank or a placeholder",
    "title.scale": "a part sheet's painted scale isn't n:d, or isn't the scale a view is drawn at",
    "title.unbacked": "a title block field on a part sheet claims an approval: a status other than DRAFT, an approval person other than NOT APPROVED, another date, a legal owner or an approval word",
}

UNEMITTED: frozenset[str] = frozenset(
    {
        "drawing.characteristic_missing",
        "drawing.feature_unknown",
        "drawing.layout_unplaced",
        "drawing.over_budget",
        "drawing.section_undefined",
        "drawing.sheet_too_small",
        "drawing.tolerance_invalid",
        "drawing.unsupported",
        "extension.angle",
        "extension.detached",
        "extension.gap",
        "extension.off_dimension",
        "extension.on_outline",
        "extension.overshoot",
        "frame.detached",
        "frame.leader",
        "frame.leader_target",
        "frame.location_undefined",
        "overlap.annotation",
        "overlap.dimension_line",
        "overlap.geometry",
        "overlap.line",
        "overlap.view",
        "section.hatch",
        "section.no_material",
        "section.plane_marked",
        "sheet.outside",
        "title.overflow",
        "title.placeholder",
        "title.scale",
        "title.unbacked",
    }
)
