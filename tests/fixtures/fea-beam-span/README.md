# fea-beam-span

A 160 x 12 x 16 mm beam built in at both ends, with 200 N down on a 4 mm strip across its top face at mid-span (bead
bhn-mvteh, design-v8.7 §14, C-06): PETG with `e_mpa = 2000`, `nu = 0.35` and `strength_mpa = 40`. `fea-beam` is the
cantilever whose largest stress lies at the held end's zone edge, so `fea.strength` is `unknown` with
`fea.strength_ineligible` (`peak_at_zone_edge`). This fixture's largest stress lies at mid-span, 16 mm from the load
strip and 80 mm from either end, beyond the 5 mm zone and one coarse element (the first level's 8.06 mm). Its stress is
strength evidence, so `fea.strength` is `pass` with a measured `safety_factor`, and the fixture's requirement, a safety
factor of at least 2, is met.

The solver holds a face in every direction, so a pin and a roller aren't expressible: the beam is built in at both ends
instead of simply supported. A built-in beam of span L under a central load F has these references:

| Value | Reference |
| --- | --- |
| Mid-span deflection | Euler-Bernoulli's F L^3 / (192 E I) = 0.5208 mm, plus Timoshenko's shear F L / (4 k G A) = 0.0646 mm, with Cowper's k = 0.871: 0.5854 mm |
| Largest bending stress | M / Z at mid-span, M = F L / 8 less the strip's F a / 8 plus F a^2 / (24 L) = 3900.8 N mm, Z = 512 mm^3: 7.619 MPa |
| Safety factor | 40 / 7.619 = 5.25 |

At the ends the moment is the same F L / 8 at the held faces, but the zone excludes them and the stress 5 mm in is
lower by the beam moment alone, about 10 %. The model fuses three boxes without merging their coplanar faces, so the strip is a face of its own.
`providers/solver-calculix/tests/fixtures/fea-beam-span/` holds its STEP and `features.json` as the CadQuery kernel
writes them. `packages/benchhand-core/tests/kernel/test_build_fea_ccx.py` builds it on the real gmsh and ccx.
