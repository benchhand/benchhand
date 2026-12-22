# fea-beam

A 100 x 10 x 10 mm cantilever (M3.13, design-v8.7 §14): PETG with `e_mpa = 2000` and `nu = 0.35`, held at the
`fixed_end` face and loaded with 10 N down on the `load_end` face. The solver provider (M3.14 to M3.17) solves it, and
Euler-Bernoulli's tip deflection, F L^3 / (3 E I) = 10 x 100^3 / (3 x 2000 x 833.3) = 2.0 mm, is its reference.
