<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# lamp-fdm-fea

A copy of `lamp-fdm` for the static analysis of the lamp's base plate (design-v8.7 §14, M3.18). Everything but three
files is `lamp-fdm`'s, and its README describes it; `tests/test_lamp_fixtures.py` pins that the three below are the
only ones that differ.

| File | What changed |
|---|---|
| `parts/LMP-0001/part.toml` | One `[[load_case]]`, `head`: `mount_slots` and `mount_counterbores` held in every direction, 7.85 N (0.8 kg × 9.81) down (`[0, 0, -7.85]`) on `seat`, the bore of the J-001 bushing seat at the pivot. The bed face is left free. The default 5 mm exclusion zone applies |
| `materials.toml` | `petg` gains `[petg.mechanical]`: `e_mpa = 2000`, `nu = 0.35` and `strength_mpa = 40`, the data `fea-ear` uses. The reference holds none for PETG (its profile has no properties, DR-005), so these are the fixture's own, like its densities |
| `requirements.toml` | `REQ-102`, a requirement of the base plate's own: `safety_factor` at least 2, `verified_by` the `fea.strength` pair of `LMP-0001/head`. `REQ-004`, the head's weight at full reach, stays as `lamp-fdm` has it: no `quantity`, `limit` or `verified_by`, so a converged base case is no evidence for it [C-04] and its outcome reads `unknown` |

The build solves `LMP-0001/head` on `solver-calculix` and judges `fea.strength` and `fea.stiffness` on `LMP-0001/head`
(M3.17). `lamp-fdm` has no load case, so nothing of M4.5 or M4.6 changes for it.

The load is the weight of the head alone, acting straight down the pivot axis: it carries no moment, so it is not the
"full horizontal reach" of REQ-004. The plate is a homogeneous PETG solid (C-31): infill and print orientation are not
modelled.
