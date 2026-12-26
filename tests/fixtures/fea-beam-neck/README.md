# fea-beam-neck

A 160 mm beam, 12 mm wide, held at its root and loaded by a couple at its tip, whose governing section lies in the part
outside every zone (beads bhn-mvteh and bhn-vagwp, design-v8.7 §6, C-06): PETG with `e_mpa = 2000`, `nu = 0.35` and
`strength_mpa = 40`. It was the positive case of the band rule; since bead bhn-1n1pz FEA credits no whole-part
strength, so it shows the regional figures of a part whose peak lies far from every zone.

Along x, the profile has five sections. A root block, 20 mm long and 16 mm high, is held at its end face `fixed_root`.
A taper 30 mm long falls to the neck, 40 mm long and 8 mm high. A second taper rises back to a 16 mm tip block, 40 mm
long. Each taper is a spline whose tangent is level at both ends, so the profile has no corner where the sections meet.
The tip block carries 64 N down on a 4 mm strip across its top face, `couple_down`, centred at x = 128 mm, and 64 N up
on a strip across its bottom face, `couple_up`, centred at x = 148 mm. The two forces cancel, so the beam carries a
pure couple up to the first strip.

| Section | Analytic value |
| --- | --- |
| Moment from the root to the first strip | M = F d = 64 N x 20 mm = 1280 N mm, the same at every section |
| Neck, the interior section | Z = 12 x 8^2 / 6 = 128 mm^3: M / Z = 10.0 MPa all along it, so the safety factor is 40 / 10.0 = 4.0 |
| Root and tip blocks | Z = 12 x 16^2 / 6 = 512 mm^3: 2.5 MPa, a quarter of the neck's |
| Tapers | 6 M / (b h^2) rises from 2.5 MPa at a block to 10.0 MPa at the neck as h falls from 16 to 8 mm, never above the neck's |
| Tip block between the strips | M falls from 1280 N mm to 0, so no more than 2.5 MPa |

The neck lies 50 mm from the held face and 36 mm from the nearer strip, beyond the 5 mm zone and one coarse element
(the first level's 8.06 mm). The stress just outside every zone is the blocks', a quarter of the peak, well below the
80 % of the band rule. FEA reads no stress inside the zones, though, and a stress raiser there could govern unseen, so
`fea.strength` is `unknown` with `fea.strength_regional` and no `measured`. The report holds the region's safety factor,
about 4.0, as `regional_safety_factor`, and the fixture's requirement, a safety factor of at least 2, stays
unverified.

Measured on gmsh 4.15.0 and ccx 2.23, converged at level 2 (2,961 nodes): a retained peak of 10.10 MPa, 1.0 % above the
neck's 10.0 MPa, and a regional safety factor of 3.96. The bands just outside the zones carry 2.513 MPa at `fixed_root`,
2.453 MPa at `couple_down` and 1.513 MPa at `couple_up`, against 80 % of the peak, 8.08 MPa. The tip moves 7.97 mm.

`providers/solver-calculix/tests/fixtures/fea-beam-neck/` holds its STEP and `features.json` as the CadQuery kernel
writes them. `packages/benchhand-core/tests/kernel/test_build_fea_ccx.py` builds it on the real gmsh and ccx.
