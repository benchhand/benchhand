<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# lamp-fdm-full

The lamp with its steps, sheets and FreeCAD document: M5.6's integrated release (design-v8.7 §14 M5.6 [K-7]; bead
bhn-dvcjf.6). It is `lamp-fdm-sheets` with `lamp-fdm-steps`' assembly, so one build gives the assembly guide, both
reference sheets and, on a host with FreeCAD, `cad/lamp-fdm-full.FCStd`. `tests/test_lamp_fixtures.py` pins that it
differs from `lamp-fdm-sheets` in the three files below alone, and that `assembly.toml` holds `lamp-fdm-steps`' tables
and steps, in the order each part can be inserted in.

| File | What changed from `lamp-fdm-sheets` |
|---|---|
| `assembly.toml` | `lamp-fdm-steps`' three heat-set steps and the place of the head, with their instructions, reordered so the head is a bench unit of `arm_sub`: its bushing and insert go in on the bench, then the unit is placed onto the upper link (bead bhn-i1lhf). In `lamp-fdm-steps`' order the bushing goes in behind the seated clevis cheek. The place of the head passes `assembly.insertion_access`. Each heat-set step reads `unknown`: its knurl overlaps its receiver at the installed pose, and its interface states mating surfaces but no region, so the sweep can't tell that fit from a wall |
| `flow.toml` | the save also lists `assembly_order` and `assembly_operations`, as `lamp-fdm-steps`' does, and the build `assembly.insertion_access` |
| `README.md` | this file |

`lamp-fdm-sheets`' README describes the sheets, `lamp-fdm-steps`' describes the steps, and `lamp-fdm`'s describes the
rest. `MAPPING.md` is `lamp-fdm-sheets`'. The installed-wheel journey (`tests/test_acceptance_journey.py`) releases it
from an empty folder.
