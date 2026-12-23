# `config/benchhand` 0.24.0

`config/benchhand.schema.json` 0.24.0 adds the optional `drawing` table, `project/drawing`'s `ProjectProductDrawing`: the product's part-sheet defaults, its `definition`, `projection`, `standards`, `default_sheet`, `tolerance_policies` and `general_tolerance_policy`, as the record's `product_drawing` has them (design-v8.7 §10 Part sheets; M4.11, bead `bhn-hdcaj.11`). The change is additive, so the minor version goes up. Migration note: none, because a `0.23.0` file holds no `drawing` table.
