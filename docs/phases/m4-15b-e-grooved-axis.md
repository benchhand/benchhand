<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.15b batch E: one axis over a cylinder a groove interrupts

Bead bhn-hdcaj.36, batch E of the lamp reference sheets plan. Design-v8.7 §10 (Part sheets, Draw), decision D5.
Part one (#1483) refused a feature whose cylinder faces share no edge. That kept the web between two bores drilled
from opposite ends out, but it also refused LMP-0004's cap, two faces of one ⌀34 shaft that a groove splits. This
batch makes such a cap one axis feature and keeps part one's guards. The reference blocks still draw
`drawing.unsupported`, so the bead is in part done.

## What landed

The only module this touches is `providers/kernel/src/benchhand_kernel/drawing/resolve.py`. No contract, code or
protocol version changes.

- **D5: coaxial faces a groove splits are one axis** (`_bridged`). The faces must share one axis line and one radius
  and be named by one id, as before. Their edge-connected sets must then pass four checks:
  - **Disjoint spans.** The sets lie one after another along the axis, with a gap between each two. The spans are
    read from each face's exact geometry, moved into the axis's frame and boxed by its analytic bounds
    (`BRepBndLib.AddOptimal`, no triangulation).
  - **A chain across the gap** (`_bridge`). A chain of shared B-rep edges, through faces of the part that lie wholly
    inside the gap, joins the two sets. The chain only shows that the sets join; the next two checks don't read it
    alone.
  - **The open side** (`_open_side`). The gap's slab runs between the two sets' spans. A boolean common of the part
    with the slab's closed side finds no material there: within a bore's nominal radius, or beyond a shaft's. Any
    solid the common leaves counts, however small, with no volume cutoff. The test uses the full nominal radius and
    gap, and it holds whichever faces the chain visits, so a peg hung from the groove still counts.
  - **No named feature between.** The gap's interruption is the void of the slab on the open side, within a shaft's
    radius or beyond a bore's, in the parts that reach the cylinder. No other named feature holds a face of the chain
    or a face that touches the interruption, by its witness points. A feature of a kind that only shapes the surface
    (`surface`, `round`, `chamfer`) doesn't count. LMP-0004's groove is two cones that `shade_profile`, a surface,
    names.

  A web across a bore, a web with an orifice, a collar or a peg on a shaft and a shaft buried through a wall fail a
  check, and
  the feature is `drawing.unsupported`. Where no chain joins the sets, or their spans overlap, the message is part
  one's: `its N cylinder faces are not one edge-connected surface, so they are no one bore or shaft`.
- **A whole wall over the union** (`_whole_wall`). A feature a groove interrupts is whole when each of its
  edge-connected sets is whole between its own ends, by #1498's trims. A feature of one set is read as before.

### What this means on LMP-0004

- **`cap`** resolves: faces 15 and 39, z 34 to 62, radius 17. It isn't whole, because the grip flutes and the neck
  trim its wall. So its general size stays refused (batch H). Datum C, an axis datum on it, is now refused for
  having no diameter to stand on (batches B and H).
- **`neck`** stays refused. Its two faces, x 404 to 415 and 418.5 to 430, run buried through the cap's shell. Face 8
  ends on `cap`'s face and face 41 starts on `cap_inner_wall`, so no face joins them across the gap. The block uses
  it only as `neck = { size = "general" }`, with no dimension, fit or datum on it.
- The F table `HEAD` now takes the head's z, its plan and its section along `cap`, as the reference block does, in
  place of the coaxial `insert_hole` it used before.

## Acceptance

Cases are in `providers/kernel/tests/kernel/test_drawing_frame.py`, on the committed LMP-0004 STEP and on small
build123d parts.

| Item | Test | On origin/main |
|---|---|---|
| LMP-0004's cap is one shaft, not a whole one; the neck stays two | `test_the_shade_cap_s_two_faces_split_by_a_groove_are_one_shaft_and_the_neck_stays_two` | fails: the cap is refused |
| A shaft and a bore a groove interrupts are one whole axis | `test_a_cylinder_a_groove_interrupts_is_one_whole_axis[shaft]`, `[bore]` | fails: refused |
| A sized feature in the groove keeps the faces apart; a profile there doesn't | `test_a_sized_feature_in_the_groove_keeps_the_faces_apart_but_a_profile_does_not` | fails: part one's message |
| A web with an orifice across a bore keeps its faces apart | `test_a_web_with_an_orifice_across_a_bore_keeps_its_faces_apart` | fails: part one's message |
| A collar on a shaft keeps its faces apart | `test_a_collar_on_a_shaft_keeps_its_faces_apart` | fails: part one's message |
| A peg from the groove out past the shaft's radius keeps its faces apart, and the shaft isn't whole | `test_a_peg_from_the_groove_out_past_the_shaft_keeps_its_faces_apart` | fails: part one's message |
| A pin top in the groove that no chain reaches: a `plane_face` keeps the faces apart, unnamed or a `surface` doesn't | `test_a_named_pin_top_in_the_groove_keeps_the_faces_apart_though_no_chain_reaches_it[plane_face]`, `[surface]`, `[None]` | fail: part one's refusal |
| A lip 7.5e-7 mm thick inside a bore's nominal radius keeps its faces apart | `test_a_lip_inside_a_bore_s_nominal_radius_keeps_its_faces_apart` | fails: part one's message |
| The head draws along the cap and passes every check | `test_the_head_is_seen_along_its_cap_from_the_cap_top_and_along_its_seat_from_the_knuckle` and the `head` fixture's other tests | errors: the cap is refused |
| Part one's guards: bores from opposite ends, wide cavities round a thin web, an oblique web, the seam-split control | the four tests of part one, unchanged | pass |

Part one's `test_the_shade_cap_s_two_faces_split_by_a_groove_are_refused` is replaced by the first row, by design:
D5 reverses that one case.

## Verified against copies of the real records

The committed LMP-0004 STEP and `features.json` are part one's kernel-cadquery build of `lamp-fdm`. The plan's strip
probe ran on this branch in the kernel-build123d environment:

- **Verbatim**, the findings are unchanged: 14 on LMP-0001 and 24 on LMP-0004. The cap's refusal there is its
  general size, which this batch doesn't clear.
- **The strip ladders** end clean on both parts, LMP-0004's one step shorter in each. Its ladders don't stop at
  `feature cap: its 2 cylinder faces are not one edge-connected surface`, so the cap needs no stand-in. The clean
  sheets take the frame's z, `plan` and `section_mid` along `cap` itself. The step they hit instead is datum C:
  `cap has no diameter for its indicator to stand on`.

## Known gaps

- **The neck** stays refused (above), and so does its general size.
- **Datum C on the cap** needs an axis datum on a part that isn't turned (batch B) and a size for the cap (batch H).
- **A named feature inside the cap** at the groove's height, such as `boss_face` at z 50, isn't counted as between
  the faces. It lies in the cap's hollow, a void of the slab that doesn't reach the cap's cylinder, so it isn't the
  groove's interruption.
- **Kinds the check doesn't know.** Any kind other than `surface`, `round` and `chamfer` counts as a sized feature,
  so a `slot`, `taper` or `engraving` in a groove keeps the faces apart. That is stricter than D5, which names bore,
  shaft and plane face.
