# `report/report` version history

`report/report.schema.json` (version `0.1.0`) is provisional and new. Its root, `BuildReport`, is `report/report.json` of one build (design-v8.7 §10 Reports; M4.1, bead `bhn-hdcaj.1`). It holds:

- `format`: `benchhand.report/1`.
- `version`.
- `identity`: the product's `title`, `maker`, `contact` and `licensor`, each absent while unknown.
- `safety`: the fixed "safety not assessed" (O28).
- `bom`: the BOM roll-up (C-30, C-10). Each row has `pn`, `revision`, `title`, `quantity` and `supply`. The authored `designation`, `manufacturer`, `mpn` and `supplier` are each optional and kept apart. The derived optional `order_identity` and the derived `sourcing` follow, where `sourcing` is one of `made`, `orderable`, `to drawing` and `not orderable`.
- `furnished`: every existing part of the version, placed or not, with all its authored `[furnished]` ranges, uncapped as the part contract leaves them (Q3 (c)).
- `analyses`: one `ReportAnalysisCase` per load case of a made part, by part and load case. Each has its optional `solve`, the `solver/analysis` report, which carries its model label (C-31) and is absent when no report exists. It also has the matched `process/check-result` of `fea.strength` and `fea.stiffness` on it.

Migration note: none, because the contract is new.
