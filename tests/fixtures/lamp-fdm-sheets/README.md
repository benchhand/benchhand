<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# lamp-fdm-sheets

A copy of `lamp-fdm` with the lamp's two reference sheets (design-v8.7 §10 Part sheets, §14 M4.15; bead
bhn-hdcaj.36). Everything but five files is `lamp-fdm`'s, and its README describes it. `tests/test_lamp_fixtures.py`
pins that the five below are the only ones that differ.

| File | What changed |
|---|---|
| `benchhand.toml` | `[drawing]`: the reference's part-sheet defaults, verbatim |
| `flow.toml` | the build lists `drawing.limit_source`, so each fit's stated limits that a sheet draws are assessed |
| `interfaces.toml` | IF-001, IF-003 and IF-005 state the hole's heat-set limits and their source; IF-005's is unknown |
| `parts/LMP-0001/part.toml` | `[drawing]`: the base plate's reference block |
| `parts/LMP-0004/part.toml` | `[drawing]`: the head's reference block |

`MAPPING.md` gives the sources, and the one departure, LMP-0001's engraving note.

The layer can't draw every item of the two blocks yet. `tests/_rc_sheets.py` lists each item with the bead or batch
that owns it. The rc.10 acceptance builds this fixture from installed wheels and fails while that list holds an
entry, so rc.10 can't be cut until both sheets draw with no `drawing.unsupported`.
