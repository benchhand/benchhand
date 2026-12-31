# rc.12: crush-rib holes (`ribbed_bore`)

Bead `bhn-gaqnh`, the rc.12 slice of design note bhn-7m48k, sections 3 to 5. It makes IF-011, a bearing pressed into a ring's crush ribs, assessable, and it holds declared crush ribs to a rib limit in `fdm.min_feature`. The rc.11 slice (`bhn-4umo9`, #1694) added the `[features]` table for STEP imports, coaxial cones and lead-ins.

## What ships

- **The kind.** `store/features` 0.3.0 adds `ribbed_bore` to a `[features]` table. Each patch names its region:
  - `tip`: cylinders on one axis, of one radius, R_tip, that face it;
  - `seat`: cylinders on that axis, of one larger radius, R_seat, that face it;
  - `flank`: planes whose normal isn't along the axis;
  - `lead_in`: cones about the axis that face it and hold no apex.
- **The rib count.** A `ribbed_bore` states `ribs`, and no other kind may. v1 has no rib recogniser. The kernel holds the stated faces to the count. The tips, flanks and lead-ins, the *rib set*, must fall into exactly `ribs` groups joined by shared edges.
- **The rib set holds** when each flank and each lead-in shares an edge with a tip, or with a lead-in that does, and lies wholly between R_tip and R_seat. The distances are exact: the distance to the axis for the inner bound, and the distance to a coaxial cylinder beyond the face for the outer one. A table that doesn't hold fails the part with `kernel.features_invalid`. A press fit on one is unresolved, and it is credited nothing, as D18 says.
- **The tip diameter** must lie within the hole diameters that the fit's limits give. The request carries them as `hole_diameter_mm` (`provider/protocol` 2.33.0). A tip diameter outside them leaves the fit unresolved, and so does a request without them.
- **The located rule.** A component of the overlap is located against a ribbed bore when all of these hold:
  1. It has a face from a tip and a face from the shaft's feature.
  2. Every other face of the hole's occurrence is a rib-set face, or a *cap*: a plane across the axis that ends the component at the edge of a rib whose tip it meets. A cap lies in the plane of one of that rib's own trims, on its side of the axis, inside each of its flanks' planes and no farther out than R_seat. So a ledge joined to a rib explains nothing, even in the plane of another rib's trim. For the rib set's own faces, membership replaces the facing test, so tapered flanks, which face the axis, are allowed. A seat, a pocket wall or any other hole face means the component is not located.
  3. No face of the shaft's occurrence lies outside its feature. The side opposite the ribs must be a surface of revolution: each shaft face is a coaxial cylinder or cone that faces away from the axis, or a plane across it.
  4. The component lies outside R_tip, by its exact distance to the axis, and within the rib set's exact extent along the axis.
- **Depth.** A component's depth is its radial reach past R_tip, read as for a bore. The fit's `max_penetration_mm` applies to each component alone, and depths are never summed.
- **Ribs on both ends** of one fit leave it unresolved.
- **The report.** A resolved `ribbed_bore` fit's `press_fits` row gives its rib count, its tip and seat diameters, and how many ribs have a component it explains. The message names a fit some of whose ribs have none. The host credits a ribbed fit's component only when the kernel names at least one of its ribs, each within the fit's count, and a plain bore's only when it names none.
- **The sweep.** `joint_sweep` resolves the fit once, with the same hole diameters, and reads each component at each pose by the same rules. Nothing exempts the part pair.
- **The rib limit.** `wall_thickness` takes the build's `features.json`. A ray that starts on a face of one rib of a resolved rib set and leaves the material through a face of the same rib is a *rib ray*. A ray between two ribs, such as one across a web at their common root, measures neither rib, so it keeps the wall limit. `fdm.min_feature` then judges the two kinds of ray apart:
  - every other ray, a skin's own included, against the wall limit, as before;
  - the rib rays against the rib limit: the machine's calibrated `min_rib_mm` (`process/fdm` 0.6.0), else 0.75 of the nozzle with basis `generic`.

  A rib under the rib limit fails. The rib report gives the limit and its basis, whether or not the rib fails. A ribbed bore whose rib set doesn't resolve sets no ray apart. So does a part without one, a reply whose rib figures its own sampled minimum contradicts, or one whose partition contradicts itself: a rib minimum with no rib ray, or rib rays with no minimum or no rib set. Every ray of such a part keeps the wall limit.

## The D18 amendment

On `main`, "its two named, bounded mating surfaces" meant one coaxial bore. For a `ribbed_bore`, the hole's bounded surface is now the validated rib set, and the side opposite the ribs must be a surface of revolution. The rest of D18 stands: the fit isn't read by component count, and a fit without limits gains nothing. The design note's sections 3 and 4 set out why this still meets the advisor's conditions. The owner approved the rib set and the revolution rule (bead notes, Inbox msg_01MB5PNJBJ9F5XCYPVJZ70GMZR).

## Why 0.75 of the nozzle

A declared crush rib is one extruded line wide by design, so the wall rule's limit of one nozzle is the wrong test for it. A nozzle extrudes a line narrower than its own diameter, down to about 0.75 of it.

- **Cura.** Its `min_wall_line_width`, "Minimum Wall Line Width", has a `default_value` of 0.3 mm against its 0.4 mm default nozzle, which is 0.75 (Ultimaker/Cura `resources/definitions/fdmprinter.def.json`, read 2026-12-31).
- **The Arachne defaults are higher.** Cura's computed `value` for that setting is `machine_nozzle_size * .85`, and PrusaSlicer's and OrcaSlicer's `min_bead_width` default to 85 % of the nozzle.
- **Thinner features still print.** A slicer prints a feature thinner than its minimum bead width, but wider than its minimum feature size (25 % of the line width in Cura and PrusaSlicer), widened to the minimum bead width. So a rib between 0.75 and 0.85 of the nozzle prints wider than it is drawn. That adds interference and never removes the rib.
- **Below 0.75 fails.** A rib narrower than 0.75 of the nozzle is judged too thin to print as drawn, and it fails.

The figure is the owner's stated rule (bead notes) and Cura's stated default. It isn't fitted to any record. A machine whose calibration print measures its own thinnest rib states `min_rib_mm`, and that replaces the default with basis `calibrated`.

## Verification

- `providers/kernel/tests/kernel/test_ribbed_bore.py` runs through the real provider and the core's judgement, on a synthetic six-rib ring and bearing built like IF-011. It covers:
  - P1, every rib credited;
  - lead-in cones on the tips;
  - F3, over-crush;
  - a shaft crushed past the seat;
  - F4, a sideways lug, unnamed and named;
  - F1, a shoulder collision, apart and joined;
  - a stop ledge joined to a rib, at another rib's trim height, and a rib cut short that ends at its own trim (r1 review);
  - F5, bad rib sets: the count, two tip radii, an orphan flank, a flank across the axis, a seat named a flank, no seat, no region and a flank beyond the seat;
  - the stated hole size;
  - ribs on both ends;
  - F7, unordered limits;
  - the sweep: as the bearing turns, the travelling side is `unknown` with its intervals unbounded, and a collision beside the ribs fails;
  - the wall's rib rays, with and without a rib set that resolves, and a 0.35 mm web between two ribs that `fdm.min_feature` fails on the wall limit (r1 review);
  - a `[features]` table's check.
- `packages/benchhand-core/tests/process/test_fdm.py` covers the rib limit: its default and its calibration, each with its basis, an undeclared thin wall beside declared ribs, a rib set that didn't resolve, and malformed or self-contradictory rib figures.
- `packages/benchhand-core/tests/checks/test_interference.py` covers a ribbed fit's readings: ribs within the count are credited, and no rib, a rib past the count, or ribs on a plain bore credit nothing.
- **Compatibility.** A kernel provider before 2.33.0 holds the features file to `store/features` 0.2.0, which allows no `ribs`. It refuses a features file that holds a `ribbed_bore`, so its `interference` and `joint_sweep` requests fail whole. Upgrade the kernel provider with the host (`docs/contract/provider-protocol.md`, section 9).
- **On a copy of the private gate-test record**, built from this branch's installed wheels, the copy's parts state `[features]` tables written from a scratch face listing; the record itself was not changed. The copy carries the swapped ring STEP file. The ring's two sets of crush ribs, the bearing seat's and the hinge pin's, are each declared as a `ribbed_bore`. The M4 gate test (`tests/test_gate_m4.py`) ran on it twice:
  - The first run's sweep timed out on the kernel's inspect job, so both joints' sides were `unknown` with `sweep.not_run`. The second run raised that job's timeout in the copy's `benchhand.toml` only.
  - **IF-011** resolves as a ribbed bore, and every declared rib has a component it explains. `no_interference` passes for the bearing and the ring. The fit's limits stay "declared, not assessed", as for every fit in v1 (C-20).
  - **IF-012** resolves as a press fit, and `no_interference` passes for the collar and the bearing.
  - **`fdm.min_feature` on the ring** warns. Every rib ray clears the rib limit, 0.75 of the machine's nozzle. A wall outside the rib sets samples thinner than two nozzles but thicker than one, so it keeps the wall rule's warn.
  - **j-001** is `unknown` with `sweep.clearance_unbounded` on both sides. The sweep resolves IF-011 and explains the contact at each pose, but a press fit bounds no interval between samples, so the engaged bearing and ring leave every interval unbounded. j-009 passes on both sides.
  - `features_present` stays `unknown` with `features.unread` for every named feature, which the gate's record waiver names. This slice didn't look into it.
  - **The gate test fails** (exit 1). It lists three waivable pairs that no waiver names: `fdm.min_feature` on the ring and both sides of j-001. No pair fails outright, and no stated waiver goes unused.
- **After the r1 review's fixes** (a cap ends a component only at its own rib's trim, inside that rib's cross-section; a rib ray stays on one rib; contradictory rib replies credit nothing), the gate test ran a third time on the same copy, with the raised timeout, built from the fixed branch's wheels. The results are unchanged:
  - **IF-011** resolves as a ribbed bore, every declared rib has a component it explains, and `no_interference` passes for the bearing and the ring.
  - **IF-012** resolves, and `no_interference` passes for the collar and the bearing.
  - **`fdm.min_feature` on the ring** still warns with basis `machine`. Every rib ray still clears the rib limit, which the report now gives with basis `generic`. Keeping each rib apart moved no ray of the ring: its thinnest wall outside the rib sets is the same, under two nozzles and over one.
  - **j-001** is still `unknown` with `sweep.clearance_unbounded` on both sides, each with its intervals unbounded. j-009 passes on both sides.
  - **The gate test still fails** (exit 1), on the same three waivable pairs that no waiver names. No pair fails outright.

## Known gaps

- A plain `bore`'s stated size isn't compared with its measured diameter. Only a `ribbed_bore`'s tips are.
- A `drawing_features` hook can't state a rib count, so a hook's `ribbed_bore` is unresolved.
- The face-listing query that would write a `[features]` table (bead `bhn-dyj9j`) isn't built. Tables are still written by hand.
- A press fit that stays engaged through a joint's travel leaves the sweep `unknown`: a fit explains each sample but bounds no interval between them. j-001 can't pass until something bounds those intervals.
- The gate's waivers name neither the ring's thin wall nor j-001, so the M4 gate on the record still fails.
