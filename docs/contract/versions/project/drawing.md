# `project/drawing` version history

`project/drawing.schema.json` (version `0.1.0`) is provisional and new (design-v8.7 §2, §10 Part sheets; M4.11, bead `bhn-hdcaj.11`). A definitions-only contract: `ProjectPartDrawing` is a part's `[drawing]` table, the record's `part_drawing` without its `manufacturing` block, and `ProjectProductDrawing` is `benchhand.toml`'s `[drawing]`, the record's `product_drawing`. Each field is the record's own definition, referred to and not copied. Migration note: none, because the contract is new.
