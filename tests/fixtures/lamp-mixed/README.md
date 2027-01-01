<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# lamp-mixed

One project of two processes (bead bhn-4lbpl): the lamp of `lamp-fdm-full` with its arm links folded from sheet steel.
The base `LMP-0001` and the head `LMP-0004` stay `fdm` on the H2D, with the bought bushings and insert. The lower
link `LMP-0002` and the upper link `LMP-0003` are `sheet` parts of DC01 on the press brake `brake-a`. Each part's
`part.toml` names its own process, and the project's `[machines]` names one machine for each, so a build checks each
part by the rules and the machine of its own process: `fdm.*` for the printed parts, `sheet.*` for the folded ones.

`tests/test_lamp_mixed_record.py` pins what is taken from the other fixtures and what differs. The installed-wheel
journey (`tests/test_acceptance_journey.py`) builds and releases it from an empty folder.

| File | Where it comes from |
|---|---|
| `parts/LMP-0001`, `LMP-0004`, `LMP-0008`, `LMP-0009`, `LMP-0010`, `requirements.toml`, `MAPPING.md`, the font | `lamp-fdm-full`'s, byte for byte |
| `machines.toml` | `sheet-bracket`'s `brake-a`, but with a `v12` die of a 1.2 mm shoulder, the one flatmat's catalogue names for an 88° V12, where `sheet-bracket`'s 1.5 mm is no catalogue tool. The punch and the coupon row are `sheet-bracket`'s. The H2D isn't in it; the journey creates it as it does for every lamp |
| `parts/LMP-0002`, `LMP-0003` | new: `sheet-bracket`'s BRK-0001 model, as a 2 mm DC01 channel 28 mm wide, 120 and 170 mm long, with its hole, bends and reliefs; 28 mm so that the hole clears the bends by the 7 mm `sheet.hole_to_bend` needs |
| `materials.toml` | `lamp-fdm-full`'s, with `dc01` (and its `[dc01.sheet]` table, as `sheet-bracket`'s) instead of `aluminium` |
| `assembly.toml` | `lamp-fdm-sheets`': no steps. It adds the lower link and turns and places both links on the arm's line |
| `interfaces.toml` | `lamp-fdm-full`'s without IF-006, the machined upper link's clevis, which a sheet link hasn't |
| `flow.toml` | `lamp-fdm-sheets`' |
| `benchhand.toml` | `lamp-fdm-full`'s, with `sheet = "brake-a"` under `[machines]` |
| `spec.md` | written for this fixture |

Departures from `lamp-fdm-full`, so that no sheet link needs a clevis, a feature or a step the record can't state:

- There are no assembly steps and no FreeCAD-only checks of steps: the lamp's `assembly_order` and `assembly_operations`
  are left out, since the step that places the head names IF-006.
- The links are two channels on the arm's line, not the machined link's outline, and the fixture is not a buildable
  lamp: the head's pivot isn't inside the upper link's end (x 335, the pivot at 360), so the head pivots 25 mm beyond
  it, and the elbow joint of the reference isn't in the record, as in the other lamps. The channel's 6 mm straight
  flange is a plausible fold, not a proof of the brake's clearance.
- `MAPPING.md` is `lamp-fdm-full`'s for the printed and bought parts; its opening note says where it doesn't describe
  this record (the sheet links, IF-006 and the elbow joints).
- The die `v12` is flatmat's catalogue die for an 88° V12, so `sheet.min_flange`, `sheet.hole_to_bend` and
  `sheet.other_rules` of each link pass. `sheet.bend_sequence` reads `unknown` with `bend.sequence_unproven`: flatmat
  proposes an order and proves nothing, and a release waives that pair. The journey names each of these verdicts and
  the waivers of each link.
