# fea-beam-span

A 160 x 12 x 16 mm beam built in at both ends, with 200 N down on a 4 mm strip across its top face at mid-span (beads
bhn-mvteh and bhn-vagwp, design-v8.7 §6, C-06): PETG with `e_mpa = 2000`, `nu = 0.35` and `strength_mpa = 40`. It is
the negative control of the band rule. Its largest stress outside the 5 mm zone lies at mid-span, 16 mm
below the load strip and 80 mm from either end, beyond the zone and one coarse element (the first level's 8.06 mm).
But each built-in end carries a greater moment inside its zone, so that stress isn't the whole beam's. The stress just
outside each held end's zone is over 80 % of the peak: it rises into the zone, which the message names. FEA credits no
whole-part strength (bead bhn-1n1pz), so `fea.strength` is `unknown` with `fea.strength_regional`, the mid-span
region's safety factor as `regional_safety_factor`, and no `measured`, and the fixture's requirement, a safety factor
of at least 2, stays unverified. `fea.stiffness` keeps its converged deflection. `fea-beam-neck` is the positive case.

The solver holds a face in every direction, so a pin and a roller aren't expressible: the beam is built in at both ends
instead of simply supported. A built-in beam of span L under a central load F has these references:

| Value | Reference |
| --- | --- |
| Mid-span deflection, point-load approximation | Euler-Bernoulli's F L^3 / (192 E I) = 0.5208 mm, plus Timoshenko's shear F L / (4 k G A) = 0.0646 mm, with Cowper's k = 0.871: 0.5854 mm. Spreading F over the 4 mm strip gives about 0.5843 mm |
| Bending stress at mid-span | M / Z, M = F L / 8 less the strip's F a / 8 plus F a^2 / (24 L) = 3900.8 N mm, Z = 512 mm^3: 7.619 MPa |
| Bending stress at each built-in end, inside the zone | M = F L / 8 less F a^2 / (24 L) = 3999.2 N mm: 7.811 MPa, before the clamp's singularity |
| Stress 5 mm in from each end | M = 3500 N mm: 6.84 MPa, 90 % of the mid-span stress, so the band rule withholds |

Measured on gmsh 4.15.0 and ccx 2.23, converged at level 2 (3,082 nodes): a deflection of 0.5785 mm and a retained peak
of 7.457 MPa. The bands just outside the zones carry 6.760 MPa at `fixed_left`, 6.760 MPa at `fixed_right` and
6.198 MPa at `load_strip`, against 80 % of the peak, 5.966 MPa.

The model fuses three boxes without merging their coplanar faces, so the strip is a face of its own.
`providers/solver-calculix/tests/fixtures/fea-beam-span/` holds its STEP and `features.json` as the CadQuery kernel
writes them. `packages/benchhand-core/tests/kernel/test_build_fea_ccx.py` builds it on the real gmsh and ccx.
