# LMP-0004 as drawn

Two painted lists (`drawing/sheet`) of the lamp head, drawn in the build123d kernel suite by `draw_sheet`, not by
installed wheels. Each uses the product defaults, the head's fits, IF-006's clearance note after the block's notes
(as the core's request adds it, ruling D14) and `providers/kernel/tests/fixtures/lamp-fdm-cq/LMP-0004.step`. Each
view's `svg` is cut to `<svg/>`; every other field is as drawn. PR #1776's review fixes (fix1) drew both.

- `LMP-0004/sheet.json` is the head's `[drawing]` block as `tests/fixtures/lamp-fdm-full` states it: the reference's
  block with the `end` view, which sees `shade_profile`'s cones (that fixture's MAPPING.md). `form_profile` paints a
  frame on each edge-connected surface of its features: one on the neck and three on the shade. The verbatim block
  of `tests/fixtures/lamp-fdm-sheets` no longer draws, and `tests/_rc_sheets.py` lists why. The sheet is A3 at 1:2.
  Earlier copies came from the rc.10 acceptance's verbatim build (`tests/test_acceptance_rc10.py`, commit
  `0e44feae`), and then from the verbatim block before fix1.
- `LMP-0004-features/sheet.json` is drawn from `LMP-0004-features/drawing.json`, which holds that block with rc.12's
  drawing features. The two profiles take their own `profile_tolerance_mm` of 0.4 in place of `form_profile`
  (bead bhn-3w8cg). The knuckle rounds, rim round, cap roll and bore entry chamfers take `presentation =
  "general_note"` (bead bhn-xpml3): each line of the general note holds their sizes, and a flag with the line's
  number marks each of their surfaces. Its views add `back`, opposite `side`, the only view that sees one of the
  bore entry chamfers, so a flag can mark it. The sheet is A2 at 1:2.

`LMP-0004/features.json` is the head's entry of `providers/kernel/tests/fixtures/lamp-fdm-cq/features.json`, the
`features.json` both sheets were drawn from.

`tests/test_rc_sheets.py` uses both sheets, and changes to them, to test how the acceptance (`tests/_rc_sheets.py`)
judges a profile frame, an own profile tolerance and a general-note edge. Draw both again when the layer changes how
it paints the head.
