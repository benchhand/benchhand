<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.2b: the companion workbench

Bead bhn-bn3w.9.6, from design-v8.8-m6 §M6.2 and the mockups `companion-ui/01` to `05` and `09`. M6.2a (`m6-2a-companion-port.md`) moved the page onto the read API and dropped what the contracts carried no data for. This bead brings back what they do carry.

## What it does

- **Parameters on the compare.** The compare's entity diff holds each changed parameter as `parameter <PN>/<name>`, field `value`, with the value each side holds. A changed part in Changes lists its parameters, the old value struck and the new one marked, above what the compare measured (volumes). A part's label on the model carries them too: `cap_wall 3 → 3.25` on one pane, and in side by side each pane's own value (`3` on the compared version's, `3.25` on the shown version's). Read the other way round, the same compare swaps the two sides and the op.
- **Record changes.** An entity change that no part line holds (another kind, or the parameter of a part whose geometry the compare did not list as changed) is listed under Record as the record holds it: kind and key, field, before and after. It is never tinted on the model. "No part changed" needs a complete compare and no record change.
- **Parts opens its parameters.** A row opens in place to the part's `part.toml` parameters on the shown version beside the compared version's (`GET /api/parts/<PN>?version=`). A value that differs is marked; a part the compared version doesn't hold says so.
- **Checks shows what the build recorded.** A result's `basis` reads as its source (machine, calibration, generic rule), a typed `measured` as `Measured mass 60.1 g`, and the result's `reason` code as it is. The message is shown whole. The limit of a check is in its message, because no v8 check result carries a typed one (below).
- **The URL holds the view.** `?version=`, `?compare=` (a version, or `none`), `?mode=` and `?tab=` join `#hide=`. A link reopens the same version, compare, mode, tab and hidden parts. A version, compare, mode or tab the record or the page doesn't have is left out, never guessed; a compare with a version no earlier than the shown one is not taken.
- **Paint is readable.** Each model canvas carries `data-tinted`, the parts the compare tints there as `PN:change`, so a test reads the paint without reading pixels.

## Acceptance

| Acceptance | Test |
|---|---|
| Comparing 0.1.0 and 0.2.0 on a lamp-fdm copy tints and labels LMP-0004 alone in single, overlay and side by side | `workbench.spec.ts` (three tests) |
| A label shows the parameter's change, and each version's value in side by side | `workbench.spec.ts` |
| A compare that could not judge LMP-0004 tints nothing and never says no part changed | `workbench.spec.ts` |
| `#hide=` and `?compare=` (with version, mode and tab) reopen the same view | `workbench.spec.ts` |
| The Checks tab shows `fdm.min_feature`'s figure against its limit, as the build recorded them | `workbench.spec.ts` |
| Each status set in a `checks.json`: only `pass` has the pass colour in a computed style, in both themes; `not_assessed` and `waived` draw no result | `credit.spec.ts` |
| The fixtures are bodies of the contracts, with counts that are the tally of their rows | `test_companion_fixtures.py` (the latch and the lamp) |

The lamp fixtures (`ui/companion/fixtures/lamp`) are lamp-fdm's part numbers and its three versions as `test_serve_compare.py` builds them: 0.2.0 changes only LMP-0004's `cap_wall`, and 0.3.0's build holds no STEP for LMP-0004. The bodies are written by `scripts/make-fixtures.mjs` and checked against the contracts. They are not the output of a real kernel build (no CadQuery here), so the models are boxes.

## Known gaps

- **No typed limit (bhn-5p7ka).** The acceptance asks for a check's measured value against its limit. `contracts/serve/checks.tsp` carries no limit, because no v8 check result has one: `fdm.min_feature` sets no `measured`, its sampled minimum is in the untyped `report`, and its limit is only in its message. The page shows the message and the typed `measured` and `basis`, and never reads `report`. The typed limit is filed as bhn-5p7ka: TypeSpec and the producers.
- **Statuses `not_assessed` and `waived`.** No serve check result has them: a serve check's status is `pass`, `fail`, `warn`, `unknown` or `not_applicable`, and `waived` is a requirement's outcome (`serve/requirements`), which the page doesn't read until M6.2c's Brief page. The test sets both anyway: the page refuses such a body and draws no result.
- **Volume, surface area and bounding box per version** in Parts. The compare gives the volume gained and lost only.
- **Findings grouped by assembly path** and a check's evidence link: the contract has a subject and a message.
- **Opening a PDF in a tab**: the file route gives no media type.
- **Reference geometry ghosted by role.** The companion doesn't read a GLB's `extras.benchhand` roles yet.
- **M6.2c** (phases, the flow view) and **M6.2d** (phone layout, accessibility) are their own beads.
- Only a Linux host and Chromium were tried.
