# `project/part` 0.3.0

`project/part.schema.json` 0.3.0 types `drawing`, the `[drawing]` table, as `project/drawing`'s `ProjectPartDrawing` in place of an open object (design-v8.7 §2, §10 Part sheets; M4.11, bead `bhn-hdcaj.11`). A table that a `0.2.0` file could hold with other keys, or with a `type` other than `detail`, `vendor_specification` or `source_control`, is now refused, which on a provisional `0.x` contract is a minor change. Migration note: a `[drawing]` table that held a placeholder `type` states one of the three, as `bracket-sheet`'s parts do.
