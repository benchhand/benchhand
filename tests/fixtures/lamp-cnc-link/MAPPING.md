# Mapping from the reference lamp

This fixture is `lamp-fdm` with one change: LMP-0003 is made, on the CNC, in aluminium. Everything below is
`lamp-fdm`'s mapping, repeated so the folder stands alone, with LMP-0003's row and the notes on it changed.

Old paths are under `reference/examples/lamp-arm/hw/` (never edited). New paths are under this folder.
`tests/test_lamp_fixtures.py` reads both and asserts that the pinned values agree.

## Files

| Old | New | Notes |
|---|---|---|
| `product.yaml` `id`, `units` | `benchhand.toml` `[project]` | `title = "Lamp arm"` is new, from the id; no maker, contact or licensor, because the reference names none |
| `manufacturing/capabilities.yaml` profile `h2d` | `benchhand.toml` `[machines] fdm = "h2d"` | the machine entry stays in the library |
| `parts/LMP-00nn/part.yaml` | `parts/LMP-00nn/part.toml` | one table of fields; see the part table below |
| `parts/LMP-00nn/model.py` | `parts/LMP-00nn/model.py` | `PARAMS` moved to `[parameters]`; the hooks read `params` |
| `requirements.yaml` REQ-001 to REQ-007 | `requirements.toml` | same ids and text; `verification.criteria` is `criteria` |
| `manufacturing/materials.yaml` `petg`, and the material strings of the parts | `materials.toml` | `petg`, `aluminium`, `brass-c36000`, `brass`; see Densities |
| `interfaces.yaml` IF-001, IF-003, IF-005 | `interfaces.toml` | see Interfaces |
| `assembly.yaml` occurrences, subassemblies, joints | `assembly.toml` | see Joints |
| none | `flow.toml` | design-v8.6 §2's check lists |
| none | `spec.md` | written for the fixture |
| none | `assets/fonts/base-engraving.ttf`, `[build.inputs] font` | the reference commits no font |

## Parts

| Old PN | New PN | Occurrence | Supply | Mass target | Left out of the part |
|---|---|---|---|---|---|
| LMP-0001 | LMP-0001 | `base` | make, fdm | 313 g | see below |
| LMP-0003 | LMP-0003 | `upper-link` | make, cnc | 138 g | see below |
| LMP-0004 | LMP-0004 | `head` | make, fdm | 62 g | see below |
| LMP-0008 | LMP-0008 | `base-bushing` | buy | 2.0 g | see below |
| LMP-0009 | LMP-0009 | `head-bushing` | buy | 1.9 g | see below |
| LMP-0010 | LMP-0010 | `head-insert` | buy | 6.7 g | see below |

Not copied: LMP-0002 (lower link), LMP-0005, LMP-0006 and LMP-0007 (shoulder pins) and LMP-0011 (the ring), which
the bead's list doesn't name.

- `rev: X1`: the revision is derived, never authored.
- `make_buy` becomes `supply`. `process: purchased` is dropped, since only a made part names a process.
- `mass_target` is in grams (DR-002), as `mass_target_g`.
- `decisions`, `intent`, `manufacture` and `procurement.specification`: no home in the v8 part. The decisions
  aren't copied; the supplier, MPN and designation of a bought part are kept.
- `drawing` (datums, views, features, dimensions, tolerances, notes, sheet): the `[drawing]` table is a later
  bead's (design-v8.6 §10). Only the print orientation of LMP-0001 and LMP-0004 is kept, as `[hints.fdm]`.
- `supplier: null` and the BOM's `unit`: the first is an empty field, the second derived.
- LMP-0010: no `supplier` and no `mpn`, because the reference names none. See `README.md`.
- LMP-0003 is `supply = "make"` with `process = "cnc"` and material `aluminium`, from `parts/LMP-0003/part.yaml:4-8`. The reference's CNC route (`intent.route`) has no field.

## Units and frames

- Lengths are millimetres, angles degrees, masses grams, as in the reference (`product.yaml`: `units: mm`).
- Every model builds in assembly coordinates at the zero pose, so no occurrence has `at` or `rot`. A joint's
  `origin` and `axis` are in that frame, as in the reference.
- `nominal` and `range` are degrees for the revolute joint and unused for the fixed ones (`range = [0, 0]`).

## Ids

`ProjectEntityId` is lower case and starts with a letter, so `J-003` is `j-003`. The numbers are kept. Part
numbers (`LMP-0001`), interface ids (`IF-001`) and requirement ids (`REQ-001`) keep their form. The subassemblies
keep `base_sub` and `arm_sub`. The occurrence ids are new, because the reference names a part by its PN: `base`,
`base-bushing`, `upper-link`, `head`, `head-bushing` and `head-insert`.

## Joints

| Old | New | Type | Parent to child | Axis | Origin | Range | Nominal |
|---|---|---|---|---|---|---|---|
| J-003 | j-003 | revolute | `upper-link` to `head` | [0, 1, 0] | [360, 0, 40] | [-45, 45] | 0 |
| J-007 | j-007 | fixed | `base` to `base-bushing` | [0, 0, 1] | [0, 0, 40] | [0, 0] | 0 |
| J-008 | j-008 | fixed | `head` to `head-bushing` | [0, 1, 0] | [360, 0, 40] | [0, 0] | 0 |
| J-009 | j-009 | fixed | `head` to `head-insert` | [0, 0, 1] | [430, 0, 50] | [0, 0] | 0 |

Not copied: J-001 and J-002, which join LMP-0002. Also J-004 to J-006 (the pins) and J-010 to J-012 (the
rings).
`min` and `max` are `range`, and `torque` has no field.

An instance path is the occurrence id. Design §2 doesn't say whether a subassembly that no `sub` occurrence
places adds its id to the path. This fixture takes it as not adding one.

## Interfaces

| Old | New | Ends |
|---|---|---|
| IF-001 (heat-set of LMP-0008 into LMP-0001) | IF-001 | `base` `seat` to `base-bushing` `knurl` |
| IF-003 (heat-set of LMP-0009 into LMP-0004) | IF-003 | `head` `seat` to `head-bushing` `knurl` |
| IF-005 (heat-set of LMP-0010 into LMP-0004) | IF-005 | `head` `insert_hole` to `head-insert` `knurl` |
| none | IF-006 | `upper-link` `head_clevis` to `head` `knuckle_seating_face`; `clearance_mm = 0.2` |

The reference's interfaces join subassemblies and carry pins, rings and a motion limit; v8's name two ends. The
features are ones the models emit. IF-006 is new: it is the interface that makes LMP-0003, an existing part, an
end of one whose other end isn't (design-v8.6 §2, INV-4). Its clearance is the reference's: the clevis slot is 7.4 mm
(`slot_w` of LMP-0003) and the knuckle 7.0 mm (`knuckle_t` of LMP-0004), 0.2 mm a side. No interface has a `region`,
because none was measured from a build.
Not copied: IF-002 and IF-004, which need LMP-0002 or the work surface.

## Densities and materials

The reference gives no density. `petg` is design-v8.6 §2's 1.27 g/cm3. The others are handbook values:
`aluminium` 2.70, `brass-c36000` and `brass` 8.50. They are here because `density_g_cm3` is required. The `[petg.fdm]` ranges are the M1.3
fixture's. `aluminium` is "Aluminum 6061-T6" as the reference spells it.

## Operations, decisions and open questions

Not copied: the reference's `operations` (M4.8 adds `[[operation]]`), its drawing block, `decisions/DR-*.md` (the
decision files are M2.12's), `open_questions` (no v8 entity), `bom.csv` and `verification.csv` (derived, or removed
by §2), and `flow.profile`.

## Parameters

Each `PARAMS` entry is a `[parameters]` key with its value and comment. `font_path` is not one.
The `[inputs]` table binds it. `grip_flutes = 20` stays an integer, because LMP-0004 passes it to `range()`.
