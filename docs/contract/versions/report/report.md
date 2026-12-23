# `report/report` version history

`report/report.schema.json` (version `0.2.0`) is provisional. Its root, `BuildReport`, is `report/report.json` of one build (design-v8.7 §10 Reports; M4.1, bead `bhn-hdcaj.1`). It holds:

- `format`: `benchhand.report/1`.
- `version`.
- `identity`: the product's `title`, `maker`, `contact` and `licensor`, each absent while unknown.
- `safety`: the fixed "safety not assessed" (O28).
- `bom`: the BOM roll-up (C-30, C-10). Each row has `pn`, `revision`, `title`, `quantity` and `supply`. The authored `designation`, `manufacturer`, `mpn` and `supplier` are each optional and kept apart. The derived optional `order_identity` and the derived `sourcing` follow, where `sourcing` is one of `made`, `orderable`, `to drawing` and `not orderable`.
- `furnished`: every existing part of the version, placed or not, with all its authored `[furnished]` ranges, uncapped as the part contract leaves them (Q3 (c)).
- `analyses`: one `ReportAnalysisCase` per load case of a made part, by part and load case. Each has its optional `solve`, the `solver/analysis` report, which carries its model label (C-31) and is absent when no report exists. It also has the matched `process/check-result` of `fea.strength` and `fea.stiffness` on it.

- `sweeps`: one `ReportSweep` per matched `joint_sweep` result (M3.12, design-v8.7 §§2, 6), in the record's joint order: one per side of a revolute or prismatic joint, with its `joint` and `side`, and one per fixed joint, with its `joint`. Each holds the `process/check-result`, whose `measured` is the travel the sweep certified. It is empty when the record has no joint to sweep.

Version `0.2.0` adds the required `sweeps`. Migration note: none, because nothing reads a stored report back: each build writes its own.
