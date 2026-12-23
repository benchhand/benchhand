# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Part sheets: the kernel operation ``draw_sheet`` on kernel-build123d (design-v8.7 §10 Part sheets; ADR-0029;
bead bhn-hdcaj.11, M4.11), ported from the drawing spike in ``research/drawing-layer/``.

It runs stages 1 to 7 of the spike's pipeline on the part's STEP: resolve each ``[drawing]`` feature id through
``features.json`` (``resolve``), build the annotation model (``annotations``), plan and draw the views with build123d's
``drawing_view`` (``views``), place the annotations with the automatic placer (``layout``), compose the smallest sheet
that holds them (``compose``), and run the sheet's checks on the painted list (``checks``). A refusal at any stage
gives the findings that refused it and no sheet. Detail views (M4.14) are ``detail``, ``detail_draw``,
``detail_layout`` and ``detail_checks``. A ``section`` view (M4.13) is drawn by ``section`` (the cutting plane, the
split and the cut faces, on build123d), lined and marked by ``sectionview`` and ``hatch``, and held to
``sectioncheck`` and ``hatchcheck``. ``geometry``, ``primitives``, ``annotations``, ``layout``, ``titleblock``,
``detail``, ``detail_layout``, ``detail_checks``, ``checks``, ``hatch``, ``hatchcheck``, ``sectionview`` and
``sectioncheck`` import no kernel; ``resolve``, ``views``, ``detail_draw``, ``section`` and ``compose`` need
build123d."""
