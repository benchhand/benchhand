# bracket-sheet-incline

A block for a depth between parallel inclined planes on a part sheet (design-v8.8 §M6.4c, bead bhn-bn3w.9.13).
BRK-0001 is 30 wide along x, 40 long along y and 25 high. Its top is flat for 10 mm from the front face, then runs
down a 30° ramp to the back face. A pocket 14 by 12 is sunk 4 deep square to the ramp's middle, so its floor is
parallel to the ramp. BRK-0001 is modelled in build123d.

The ramp and the floor are inclined to the plan and the front view, so neither view sees them edge-on. The table's
section `section_a`, cut square to x through the pocket, sees both edge-on, and the pocket's `depth` is drawn there
as `4`. With the section removed, no view of the sheet sees them edge-on, so the depth is `drawing.unsupported`.

Two parameters are 0 and only tests change them:

- `floor_tilt_deg` turns the pocket about x by that much more than the ramp. At 0.001 both planes stay edge-on in
  the section, but they aren't parallel, so the depth is `drawing.depth_not_parallel`.
- `twin_offset` sinks a second pocket like the first, that far from it along x, with its floor named `twin_floor`.
  The section's cut removes the twin, so a depth on its floor draws no sheet.
