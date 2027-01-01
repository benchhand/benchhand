<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Fits

Goal: Record each fit that matters on its interface, with limits from a cited source, so the sheets and the checks judge the real parts.

## Record a fit

- A fit lives on its interface in `interfaces.toml`, of `kind` `fit`, with its two ends. An end names an occurrence or a part number, and a feature that the part's model names. Edit it with `record.edit`, and record the choice of fit with `record.write_decision`.
- The `fit` table gives the ISO 286 `designation`, such as `H7/p6`, and which end is the `hole`. Without a designation, state that side's `limits` with their `source`, or state an unknown limit as unknown. Never invent one.
- A fit that states only `clearance_mm` is drawn on each end's sheet as a numbered note, with no limit pair.
- Only the fits recorded on interfaces are checked, so ask the user which fits must not jam or rattle.

```toml https://benchhand.dev/contracts/project/interfaces.schema.json
```

## What reads the fit

A part's sheet draws each fitted size with its class or its limits, and `drawing.limit_source` checks where each stated limit comes from. `no_interference` judges the placed solids of the assembly, pair by pair, and `model.interference` reads the overlap volume of each pair of a built version, with no verdict.
