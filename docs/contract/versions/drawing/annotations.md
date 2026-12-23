# `drawing/annotations` version history

`drawing/annotations.schema.json` (version `0.1.0`) is provisional and new (design-v8.7 §10 Part sheets; M4.11, bead `bhn-hdcaj.11`). Its root, `DrawingAnnotations`, is a part sheet's annotation model: the `dimensions`, each with the value measured on the part's STEP and whether it is basic, a diameter or a radius among them, the tolerance `frames`, the `datums`, the optional general `texture`, the optional `edges` (the record's ISO 13715 limits and the indication painted from them) and the `notes`. Migration note: none, because the contract is new.
