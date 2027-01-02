# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of drawing: the part sheets of the kernel provider's draw_sheet (design-v8.7 §10 Part sheets, M4.11),
and the core's painter of them (``benchhand_core.drawing``, M4.12a), whose ``sheet.*`` codes the core emits, and which
holds a list to the kernel's overlap policy too, so it emits ``overlap.annotation``, ``overlap.line`` and ``overlap.view``. The build emits ``drawing.unsupported`` too,
for a part whose sheet it plans none of before dispatch (M4.12), and ``drawing.texture_open`` and
``drawing.limit_unconfirmed`` for a sheet it painted with an open texture or unconfirmed limits (M4.15).
The section codes are M4.13's.

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "detail.boundary": "a detail view the [drawing] table asks for isn't on the part sheet, or a detail has no circle or no letter on its parent view, a circle that doesn't hold its feature or isn't the feature's circle with the 20 % margin, a parent view that doesn't draw the feature's own rim, or a view that isn't clipped and cropped to that circle",
    "detail.label": "a detail view on a part sheet has no label reading its letter and scale, one that reads another letter or scale than the view has or isn't painted beside its view, or shares its letter with another detail or a section view, or its record states no scale",
    "drawing.cell_unfit": "a record value that a part sheet's title block paints, a part's title or finish, a material's name, a tolerance policy's text or the version, is longer than its cell holds even at 1.8 mm and wrapped onto two lines at a space, so record.edit refuses it, the save's schema check fails on it or the save refuses the version, and a build plans no sheet of it",
    "drawing.characteristic_missing": "a part sheet's painted list leaves out a [drawing] dimension or tolerance, drops its value or tolerance, or paints it on another feature, so the sheet is refused",
    "drawing.count_unequal": "a [drawing] radius with count lists features whose radii the part sheet draws differently, so one value would misstate one of them, and the sheet is refused",
    "drawing.depth_not_parallel": "a [drawing] depth names two planes that aren't parallel, so no one distance along their normal separates them, and the part sheet is refused",
    "drawing.feature_unknown": "a [drawing] feature id names no feature of the part's features.json, or no face of the part's STEP holds its witness points, so the sheet is refused",
    "drawing.fit_mismatch": "a fit interface states limits whose size isn't the size measured on the part's STEP, so the part sheet is refused rather than paint a fit the geometry doesn't have",
    "drawing.layout_unplaced": "the part sheet's automatic placer finds no placement for an annotation that passes the overlap lint on any view, a section that holds it included, so the sheet is refused, naming every such annotation at once, and its action says how to lay the sheet out: another sheet size or scale, a detail view, or a second sheet, never a design change",
    "drawing.limit_unconfirmed": "a part sheet draws a fit's stated limits whose source isn't known, beside the word unconfirmed, so their drawing.limit_source result is unknown until a release waives it",
    "drawing.no_sheet": "no made part of the version has a [drawing] table, so the check registry declares drawing.sheet, which a flow.toml list names, not applicable to the project: there is no sheet to draw, and it needs no waiver",
    "drawing.no_stated_limit": "no part sheet of the version draws a fit's stated limits, so the check registry declares drawing.limit_source, which a flow.toml list names, not applicable to the project: there is no limit whose source to check, and it needs no waiver",
    "drawing.over_budget": "a part sheet's request or drawing passes one of the sheet's bounds: views, annotations, sampled edge points, cut faces, painted items, view SVG bytes, the reply's bytes or scale, so the sheet is refused; or a record states a scale of the sheet or a view that the sheet doesn't draw, a title block value past the 200 characters the drawing request carries, more than 100 notes on a sheet with its clearance-only fits' or a note past the 195 characters its numbered line holds, so record.edit refuses it, the save's schema check fails on it or the save refuses the version, and a build plans no sheet of it",
    "drawing.render_failed": "the renderer gave a part sheet's view an SVG without the svg element or the viewBox the sheet reads, so the sheet is refused as a fault, never as a capability a release could waive",
    "drawing.section_undefined": "a section view's cutting plane isn't fixed by its through references and normal_axis: they lie in no one plane, name no axis, or leave it free, a normal_axis names other than one reference, or no view of the sheet shows the plane edge-on, so the sheet is refused",
    "drawing.sheet_missing": "a made part that a fit interface states an ISO 286 class or limits for has no [drawing] table, so drawing.sheet is unknown on it: no build draws the sheet that carries them to a maker, and the release needs a waiver for it",
    "drawing.sheet_too_small": "none of the part sheet's sheet sizes holds its views and annotations, so the sheet is refused, and its action says how to lay the sheet out: another sheet size or scale, a detail view, or a second sheet, never a design change",
    "drawing.table_invalid": "a [drawing] table contradicts itself or the part: two views named by one id, a count's two features that name one face of the part's STEP, fit interfaces that state other texts for one size, or a coordinate_frame whose three axes are left-handed, so the sheet is refused, never as a capability a release could waive",
    "drawing.text_unsupported": "a record value that a part sheet paints, a part's title, finish or note or a material's name, holds after Unicode normalization form C a character the sheet's DejaVu Sans Mono doesn't paint one cell wide: a combining mark, a zero-width, format or control character, another space than U+0020, a right-to-left letter or one the font lacks, so record.edit refuses it, the save's schema check fails on it and a build plans no sheet of it",
    "drawing.texture_open": "a part sheet is painted with the general note \"Surface texture: not specified\", as its [drawing] table's surface texture is open, so its drawing.sheet result is unknown, naming the record's reason, until a release waives it",
    "drawing.tolerance_invalid": "a [drawing] tolerance frame is invalid GD&T: a datum on a form tolerance, none on another, a datum label that datum_features doesn't declare, or a tolerance on a basic dimension",
    "drawing.unsupported": "a [drawing] table asks for a view, field or feature the part-sheet layer doesn't draw, so the sheet is refused, and a release may waive it; or the build plans no sheet, because a size dimension falls on a feature a fit interface names with neither a designation nor limits, or benchhand.toml has no [drawing] table; or a [drawing.sheet] or default_sheet names an orientation or a sheet size the layer doesn't draw, portrait or an ANSI size, so record.edit refuses it and the save's schema check fails on it, naming the values the layer draws",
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
    "overlap.annotation": "a text or frame on a part sheet overlaps another annotation's text or frame, lies under a section's arrowhead or solid fill, or two detail circles cross",
    "overlap.dimension_line": "a dimension line on a part sheet crosses a view or a detail circle",
    "overlap.geometry": "a text or frame on a part sheet lies over the view geometry or a detail circle, or a section's cutting-plane marks lie over a view other than their parent",
    "overlap.line": "a text or frame on a part sheet is crossed by an annotation line",
    "overlap.view": "two views on a part sheet are closer than 5 mm",
    "section.hatch": "a section view's cut faces on a part sheet aren't lined as one part: a face with no fill, a part lined two ways, a lining over a face's own hole, a lining off the 45 degree angle or the spacing that fits the typical width, a lining under the least spacing or density, a solid fill where a lining is due, or a solid fill that leaves its face bare, paints over a hole or past the outline, or paints twice",
    "section.no_material": "a section view's cutting plane on a part sheet cuts no material of the part",
    "section.plane_marked": "a section view's cutting-plane line, arrowheads, letters or label are missing from its painted parent view or beneath it, or painted beside marks it doesn't draw, or its letter is another section's or a detail view's",
    "sheet.field_mismatch": "a part sheet's title block field holds another value or label than the one painted for it, or the sheet's scale is not its Scale field's, so the PDF's date and title or its attachment would disagree with its page, and the painter refuses the sheet",
    "sheet.glyph_missing": "a text on a part sheet holds a character that the sheet's font lacks, so the painter refuses the sheet instead of painting a box",
    "sheet.image_metrics": "Typst sets a part sheet's view image at another size than the painted list's box, or measures another number of images, so the painter refuses the sheet",
    "sheet.invalid": "a part sheet's painted list isn't a valid DrawingSheet, so the painter refuses it",
    "sheet.outside": "an annotation or a view on a part sheet is outside the drawing frame or on the title block, or the painter finds an item or a view image off the page",
    "sheet.over_budget": "a part sheet passes one of the painter's bounds: the sheet's text, the SVG of all views together, a side of the page or the PDF's size, so the painter refuses the sheet",
    "sheet.render_limit": "the painter's child process passed its deadline or its memory or CPU limit, or ended with a fault, so the painter refuses the sheet",
    "sheet.svg_external": "a view's SVG on a part sheet refers to something other than an id of its own, or holds an import, an entity, a doctype or a style sheet, so the painter refuses the sheet",
    "sheet.text_metrics": "Typst sets a text on a part sheet at another size than the painted list's box, or measures another number of texts, so the painter refuses the sheet",
    "sheet.typst_error": "Typst refused to set a part sheet for a cause other than a missing glyph, so the painter refuses the sheet",
    "sheet.typst_warning": "Typst warned while setting a part sheet, so the painter refuses the sheet",
    "title.overflow": "a title block value on a part sheet doesn't fit its cell",
    "title.placeholder": "a title block value on a part sheet is blank or a placeholder",
    "title.scale": "a part sheet's painted scale isn't n:d, or isn't the scale a view is drawn at",
    "title.unbacked": "a title block field on a part sheet claims an approval: a status other than DRAFT, an approval person other than NOT APPROVED, another date, a legal owner or an approval word",
}

UNEMITTED: frozenset[str] = frozenset(
    {
        "detail.boundary",
        "detail.label",
        "drawing.characteristic_missing",
        "drawing.count_unequal",
        "drawing.depth_not_parallel",
        "drawing.feature_unknown",
        "drawing.fit_mismatch",
        "drawing.layout_unplaced",
        "drawing.no_sheet",
        "drawing.no_stated_limit",
        "drawing.render_failed",
        "drawing.section_undefined",
        "drawing.sheet_too_small",
        "drawing.table_invalid",
        "drawing.tolerance_invalid",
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
        "overlap.dimension_line",
        "overlap.geometry",
        "section.hatch",
        "section.no_material",
        "section.plane_marked",
        "title.overflow",
        "title.placeholder",
        "title.scale",
        "title.unbacked",
    }
)
