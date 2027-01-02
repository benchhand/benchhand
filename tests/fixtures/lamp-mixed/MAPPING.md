# Mapping from the reference lamp

Old paths are under `reference/examples/lamp-arm/hw/` (never edited). New paths are under this folder.
`tests/test_lamp_fixtures.py` reads both and asserts that the pinned values agree.

**In `lamp-mixed`** this file is `lamp-fdm-full`'s and describes the printed and bought parts (LMP-0001, LMP-0004,
LMP-0008 to LMP-0010). It doesn't describe the rest of the record: LMP-0002 and LMP-0003 are new sheet-metal links,
not the reference's (see `README.md`); there is no IF-006 and no elbow joint; `assembly.toml` gives both links an
`at` and a `rot`. Read the LMP-0003 row, the joints and the interfaces below as the reference's, not as this record's.

## Files

| Old | New | Notes |
|---|---|---|
| `product.yaml` `id`, `units` | `benchhand.toml` `[project]` | `title = "Lamp arm"` is new, from the id; no maker, contact or licensor, because the reference names none |
| `manufacturing/capabilities.yaml` profile `h2d` | `benchhand.toml` `[machines] fdm = "h2d"` | the machine entry stays in the library |
| `parts/LMP-00nn/part.yaml` | `parts/LMP-00nn/part.toml` | one table of fields; see the part table below |
| `parts/LMP-00nn/model.py` | `parts/LMP-00nn/model.py` | `PARAMS` moved to `[parameters]`; the hooks read `params` |
| `requirements.yaml` REQ-001 to REQ-007 | `requirements.toml` | same ids and text; `verification.criteria` is `criteria`; see Requirements |
| `manufacturing/materials.yaml` `petg`, and the material strings of the parts | `materials.toml` | `petg`, `aluminium`, `brass-c36000`, `brass`; see Densities |
| `interfaces.yaml` IF-001, IF-003, IF-005 | `interfaces.toml` | see Interfaces |
| `assembly.yaml` occurrences, subassemblies, joints | `assembly.toml` | see Joints |
| none | `flow.toml` | design-v8.6 §2's check lists, with `drawing.limit_source` |
| `product.yaml` `drawing` | `benchhand.toml` `[drawing]` | verbatim; see Drawing |
| `parts/LMP-0001/part.yaml` and `LMP-0004/part.yaml` `drawing` | `part.toml` `[drawing]` | see Drawing |
| none | `spec.md` | written for the fixture |
| none | `assets/fonts/base-engraving.ttf`, `[build.inputs] font` | the reference commits no font |

## Parts

| Old PN | New PN | Occurrence | Supply | Mass target | Left out of the part |
|---|---|---|---|---|---|
| LMP-0001 | LMP-0001 | `base` | make, fdm | 313 g | see below |
| LMP-0003 | LMP-0003 | `upper-link` | existing | 138 g | `process = "cnc"`: a part that isn't made names none |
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
  aren't copied; the manufacturer, MPN and designation of a bought part are kept.
- `drawing` (datums, views, features, dimensions, tolerances, notes, sheet): the `[drawing]` table is a later
  bead's (design-v8.6 §10). Only the print orientation of LMP-0001 and LMP-0004 is kept, as `[hints.fdm]`.
- LMP-0008 and LMP-0009: `procurement.manufacturer` is `manufacturer` and
  `procurement.manufacturer_part_number` is `mpn`. SPIROL International Corporation makes the bushings;
  it is not a supplier. The reference has `supplier: null` and selects no supplier (`part.yaml:9` and its
  `availability` note), so `supplier` is omitted. The titles keep the catalogue names. The BOM's `unit` is
  derived.
- LMP-0010: no `manufacturer`, no `mpn` and no `supplier`, because the reference names none. See `README.md`.
  `sourcing = { status = "unresolved", reason }` states that gap (design-v8.7 §2, C-10): `reason` is the
  reference's `procurement.open.manufacturer` note, word for word (`part.yaml:19-21`). It names no `requirement`,
  because no REQ of `requirements.toml` is about the lampholder insert; the insert requirement is a source file of
  the part (`sources/lampholder-insert-requirement.md`), not a REQ. The save check `references` is therefore
  `unknown` with `part.sourcing_unresolved`, never a pass.
- LMP-0003 in `lamp-cnc-link` is `supply = "make"` with `process = "cnc"`, from `parts/LMP-0003/part.yaml:4-8`.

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
This fixture states the heat-set limits that `lamp-fdm` leaves out, as each fit's `limits` on the hole, end `a`
(design-v8.7 §10, M4.15):

| Interface | Hole | `size_mm`, `lower_mm`, `upper_mm` | `source` | In the reference |
|---|---|---|---|---|
| IF-001 | `base` `seat` | 7.77, −0.04, +0.04 | the SPIROL CMPL CL8000/CL8100 flyer | `heat_set` `hole_d`, `hole_tol`, `source` (`interfaces.yaml:12`) |
| IF-003 | `head` `seat` | 7.77, −0.04, +0.04 | the same flyer | `interfaces.yaml:42` |
| IF-005 | `head` `insert_hole` | 11.95, −0.05, +0.05 | `{ status = "unknown", reason }` | `interfaces.yaml:63`: the note says the source of `hole_d` is UNKNOWN |

IF-005 keeps the reference's URL out of `source`: the reference names it but says it doesn't confirm these values
for the M10x1 insert, so a known source would credit them. `depth_min`, `engagement_length_mm`, the insert strings
and the fit notes aren't copied. IF-006 states only its clearance, as in `lamp-fdm`.
Not copied: IF-002 and IF-004, which need LMP-0002 or the work surface.

## Densities and materials

The reference gives no density, and `density_g_cm3` is required, so each comes from a named source. The
values marked [E] are estimates, typical handbook values rather than measurements of this lamp's stock.

| Material | Density, g/cm3 | Source |
|---|---|---|
| `petg` | 1.27 | the M1.3 fixture `tests/fixtures/project/materials.toml:2-4`, copied with its `[petg.fdm]` ranges |
| `aluminium` | 2.70 [E] | ASM Aerospace Specification Metals, "Aluminum 6061-T6; 6061-T651" data sheet: 2.7 g/cc, Aluminum Association typical (https://asm.matweb.com/search/specificmaterial.asp?bassnum=ma6061t6) |
| `brass-c36000` | 8.50 [E] | MatWeb, "Mueller Alloy 3600 Free Cutting Brass (UNS C36000)": 8.50 g/cc, 0.307 lb/in3, based on the UNS number (https://www.matweb.com/search/datasheet_print.aspx?matguid=bb4cc1ba76ca45d69aec07b39629a8f5) |
| `brass` | 8.50 [E] | the C36000 value above: the reference names no alloy for LMP-0010, so this is the nearest stated brass |

`aluminium` is "Aluminum 6061-T6" as the reference spells it.

## Operations, decisions and open questions

Not copied: the reference's `operations` (M4.8 adds `[[operation]]`), its drawing block, `decisions/DR-*.md` (the
decision files are M2.12's), `open_questions` (no v8 entity), `bom.csv` and `verification.csv` (derived, or removed
by §2), and `flow.profile`.

## Requirements

REQ-007's `priority: could` becomes `priority = "may"`. A v8 requirement's priority is `must`, `should` or
`may` (design-v8.6 §2), and `could` is the reference's word for the lowest one. The other six keep theirs.

## Repository tooling

The geometry scripts import the kernel's `cadquery`, which the workspace environment lacks, and keep the
reference's code. So `pyproject.toml` leaves `tests/fixtures/lamp-*/parts/*/model.py` out of ruff
(`[tool.ruff] extend-exclude`) and out of pyright (`[tool.pyright] exclude`), each with a comment saying why. The
exclusion covers only those scripts.

## Parameters

Each `PARAMS` entry is a `[parameters]` key with its value and comment. `font_path` is not one.
The `[inputs]` table binds it. `grip_flutes = 20` stays an integer, because LMP-0004 passes it to `range()`.

One value departs from the reference. LMP-0001 engraves `LP`, where the reference engraves `LMP`. With the bundled
font the "M" leaves a wedge of plate 0.035 mm wide at its apex, under the 0.4 mm nozzle, and `fdm.min_feature` fails it.
Dropping the letter keeps the limit as it is (bhn-11xo2).

## Drawing

`benchhand.toml` `[drawing]` is the reference's `product.yaml` `drawing` block, verbatim. LMP-0001's and LMP-0004's
`[drawing]` tables are their `part.yaml` `drawing` blocks at `release.toml`'s `reference_commit`, without
`manufacturing`, which `[drawing]` doesn't hold (`tests/test_lamp_fixtures.py` pins both). Two values depart. With the
engraving, LMP-0001's third note names the text the fixture engraves, `LP`, not `LMP`. LMP-0004's `cable_entry_depth`
states `basis = "full_diameter"`, the record intent the lead's ruling D10 gives it (batch D2, #1595), as the kernel
suite's `REFERENCE_BLOCKS` state it: without it, the length keeps square ends the cable entry doesn't have.

LMP-0004's `views` add `end`, an orthographic view normal to `neck_end`, as `lamp-fdm-full`'s do and for the same
reason (its MAPPING.md, Drawing; PR #1776 review r1): without it the layer refuses the head's sheet, `shade_profile`'s
cones unseen, and the release ships no `drawings/LMP-0004.pdf`. `tests/test_lamp_mixed_record.py` pins both printed
parts' `[drawing]` tables to `lamp-fdm-full`'s.

The layer doesn't draw every item of the blocks yet (bead bhn-hdcaj.36). `tests/_rc_sheets.py` lists each one with
the batch that owns it, and the rc.10 acceptance (`tests/test_acceptance_rc10.py`) holds that list to what the
installed wheels draw.
