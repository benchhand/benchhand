# topopt-cantilever-remodel

The remodel loop's part (design-v8.7 §6 Topology optimisation, §14 M3.22): `TRUSS-0001`, modelled by hand from the
density field of M3.21's `topopt-cantilever`. That design space is a 120 x 40 x 10 mm block, held at its end face
x = 0 and loaded with 100 N down (-y) on the 10 mm strip at the lower edge of its end face x = 120, run at a volume
fraction of 0.4.

The part keeps the field's load paths and none of its elements: a bottom chord along y = 0 to 6, a top chord from the
held face's top corner down to the loaded strip, 6 mm deep, a web of 8 mm at the held face and one diagonal between
two triangular openings. It lies in the block's envelope and keeps the block's two loaded features, so it carries
the same `tip` case: `fixed_end`, the whole end face at x = 0, and `load_strip`, the whole end face at x = 120, which
is the 10 mm strip. Its profile keeps 1,873 of the block's 4,800 mm², 0.39 of its volume.

It is a part like any other: the build solves its `tip` case on `solver-calculix` and judges `fea.strength` and
`fea.stiffness` from its own solid. Its record cites no field.
