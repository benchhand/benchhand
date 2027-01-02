# ADR-0035: Sweeps and tool reach walk top down from a certified bound

Status: proposed 2027-01-02, for the owner's approval in the pull request. Source: beads `bhn-5tni5` (the owner's note of 2027-01-02: "sweep the full travel first, then halve only where needed") and `bhn-zqruu`, and PR #1919, whose carried OCCT distance was withdrawn because OCCT's distance can overestimate (OCCT #1123, 0.083 mm for intersecting geometry). This amends design-v8.7 §6, Motion sweeps, *Samples* and *Between samples*, and the M3.11 row of §14.

## Context

design-v8.7 §6 samples a pose every 1 deg or 1 mm from `nominal` to the range's end and takes, at each, the overlap of every pair whose boxes meet. Between two samples an interval is certified when the exact distance at both ends exceeds the bound on any point's motion over it, and it is halved down to 1/64 of the first step where it isn't. `tool_reach` walks the same way (`sweep.Side`). The exact distance, `BRepExtrema_DistShapeShape`, is 81 % of the reach walk (bead `bhn-l1x22`), and a part far from everything takes one exact distance a step, though its distance would certify the whole travel.

PR #1919 carried a pair's last exact distance, less the motion since, to skip later ones. OCCT's distance isn't a certified lower bound, so a carried overestimate could certify an interval past an overlap. The shortcut was withdrawn, and the saving needs a bound that never exceeds the true distance.

## Decision

1. **A certified lower bound.** At a pose, a pair's certified bound is the larger of two box gaps. One is the gap of the two world boxes, which the walk already read. The other places each part's enclosing bounds as an oriented box and takes the largest gap of their projections on the 15 separating axes (`sweep.oriented_gap`). The enclosing bounds are OCCT's box from the geometry alone, never from a triangulation (`measure.enclosing_bounds_of`). Both boxes hold what they bound, and no OCCT distance enters the bound. An OCCT distance stands only at the pose it was measured at and is never carried to another.
2. **An interval is clear without an exact distance** when the pair can't meet over it, when the certified bound at both ends exceeds the bound on its motion, or by conservative advancement: when the certified bound at its start exceeds the most any point of the moving occurrence moves from there over the interval, twice its `reach` times its largest corner chord. Only otherwise does it take the exact distances at both ends, as before.
3. **Top down over the whole travel.** The walk samples `nominal`, then certifies the whole travel at once. An interval it can't certify is split at a first-step sample, the middle or farther when conservative advancement clears every open pair that far, only for the pairs still open. The split sample is taken first, then the earlier part is searched before the later one. A first-step interval is halved as before, to the same floor of 1/64 of a step. The end is sampled last. Every sample the walk takes is one the grid walk could take, so a collision is found at the same sample.
4. **Reuse.** An interval longer than one step is certified, without an exact distance, when each of its first steps is. A static occurrence takes an exact distance only where a first step's bound reaches it. The envelope is still built from the first-step intervals up to the collision, so a static occurrence outside it takes no distance and can't change the side. The sweep-side key gains `walk: "adaptive/1"` (`store/result-key` 0.2.0), so an entry the grid walk stored misses.
5. **What stays equal.** Each side's status, reason, collided pair and collision pose stay the grid walk's, and its `measured` stays within 1/64 of a step. `samples`, the halved intervals, `unbounded`, `engaged` and the envelope may differ. The envelope still holds every pose a moving occurrence takes.

## Alternatives

- **The triangulation distance less both meshes' deflection.** It is tighter, but OCCT meshes toward a deflection and proves none. C-02 and K-6 already refuse a mesh distance as a clearance.
- **The readback's BRep-to-mesh excess.** It is measured on samples of a face's largest triangles, so it is an estimate, not a bound.
- **Keep the grid and add only the certified bound.** That saves exact distances but keeps one sample, and its overlaps, per step for every pair the boxes meet.

## Consequences

- A far or clearly separated pair is certified over many steps at once, with few samples. A passing side of the hinge fixture drops from 46 samples to 14.
- A side may certify more than the grid walk did. Conservative advancement can certify a step whose end lies within the grid's bound, and a whole interval can certify a step the grid left unbounded. A side the grid walk left `unknown` can then pass, and a failing side's `measured` can grow by up to 1/64 of a step. The walk never certifies less than the grid did.
- A side that collides may measure the ends of split intervals past its collision, which the grid walk, stopped there, never did. On the blocked-socket reaches that costs 8 exact distances more than the grid walk's 108.
- The walk trusts OCCT's distance at the pose it was measured, as design-v8.7 §6 did. This ADR adds no trust in it.
