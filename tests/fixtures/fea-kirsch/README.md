# fea-kirsch

A plate with a central hole under uniaxial tension, the curved stress raiser of the static analysis (M3.18, bead
bhn-ni4ib.19). KRS-0001 is 80 mm long along x, 40 mm wide and 2 mm thick, with a 10 mm hole through its centre at
x = 40. It is held at its `fixed_end` face, x = 0, and pulled with 400 N along +x on its `load_end` face, x = 80: a gross
tension of 400 / (40 × 2) = 5 MPa. The hole is neither held nor loaded, so its edge, 35 mm from each end, lies outside
the default 5 mm exclusion zone, and the largest stress the study reads there is the hole's.

## The analytic peak

Kirsch's solution for a hole in a plate of infinite width gives a hoop stress of 3 times the remote tension at the
hole's edge, across the load. A plate of finite width carries more. For d / W = 10 / 40 = 0.25, Heywood's factor on
the net section, 2 + (1 - d/W)³ = 2.422, is 3.229 on the gross stress. Howland's solution, as Peterson fits it, gives
3.230. The peak is therefore 3.229 × 5 = 16.146 MPa.

The study must converge to within 3 % of that peak (`KIRSCH_TOLERANCE` in
`packages/benchhand-core/tests/kernel/test_build_fea_ccx.py`). The plate isn't in plane stress at its mid-plane: for
a thickness of 0.4 radius the 3D peak lies within a few per cent of the 2D one, which the tolerance allows.

## The material

`e_mpa = 2000`, `nu = 0.35` and `strength_mpa = 40` are fea-beam's data, with the strength the safety factor is judged
against. They are model assumptions. The stress concentration doesn't depend on the modulus, and depends on Poisson's
ratio only through the plate's thickness.

## The result on Linux aarch64

FreeCAD 1.1.4's bundled gmsh 4.15.0 and ccx 2.23, with straight-sided second-order elements (`Mesh.SecondOrderLinear`):

| Level | Mesh size (mm) | Nodes | Largest displacement (mm) | Largest von Mises outside the zone (MPa) |
|---|---|---|---|---|
| 1 | 4.473 | 3,126 | 0.21383 | 14.322 |
| 2 | 2.982 | 6,515 | 0.21445 | 16.081 |
| 3 | 1.988 | 13,455 | 0.21474 | 16.109 |

The study converges at level 3, where the stress changes by 0.17 % and the displacement by 0.14 %. Its peak lies 0.23 %
below the analytic 16.146 MPa. gmsh's default curved elements give 14.987, 16.156 and 16.135 MPa on the same levels, so
straight-sided elements read the converged peak 0.16 % lower. The region outside the zones has a safety factor of
40 / 16.109 = 2.48, its `regional_safety_factor`. FEA reads no stress inside the zones, so `fea.strength` is `unknown`
with `fea.strength_regional`: the whole plate's strength isn't credited (bead bhn-1n1pz).
