# LMP-0004 as drawn

`LMP-0004/sheet.json` is the painted list (`drawing/sheet`) of the lamp head's sheet, redrawn for the rc.12 drawing
features (beads bhn-3w8cg, bhn-xpml3 and bhn-rhf4e): the new profile note's text, and the sheet and scale `auto`
now picks, A3 at 1:2. It was drawn in the build123d kernel suite by `draw_sheet` from the verbatim `[drawing]` block
of `tests/fixtures/lamp-fdm-sheets`, with its product defaults, the head's fits, and IF-006's clearance note after the
block's notes, as the core's request adds it (ruling D14), on `providers/kernel/tests/fixtures/lamp-fdm-cq/LMP-0004.step`.
The earlier copy came from the rc.10 acceptance's verbatim build (`tests/test_acceptance_rc10.py`, commit
`0e44feae`). Each view's `svg` is cut to `<svg/>`; every other field is as drawn.

`LMP-0004/features.json` is the head's entry of `providers/kernel/tests/fixtures/lamp-fdm-cq/features.json`, the
`features.json` the sheet was drawn from.

`tests/test_rc_sheets.py` holds the acceptance's judgement of a profile frame (`tests/_rc_sheets.py`,
`profile_frame_painted`) to this real sheet and to changes of it. Regenerate both files from a new verbatim build
when the layer changes how it paints the head.
