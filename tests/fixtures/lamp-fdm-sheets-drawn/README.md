# LMP-0004 as drawn

`LMP-0004/sheet.json` is the painted list (`drawing/sheet`) that the lamp head's PDF attached in the rc.10
acceptance's verbatim build (`tests/test_acceptance_rc10.py`, run from the installed wheels at commit `0e44feae`,
batch G of bead `bhn-hdcaj.36`). Each view's `svg` is cut to `<svg/>`; every other field is as drawn.

`LMP-0004/features.json` is the copy of the part's verified `features.json` that the same job drew the sheet from
(`sheets/LMP-0004/features.json`).

`tests/test_rc_sheets.py` holds the acceptance's judgement of a profile frame (`tests/_rc_sheets.py`,
`profile_frame_painted`) to this real sheet and to changes of it. Regenerate both files from a new verbatim build
when the layer changes how it paints the head.
