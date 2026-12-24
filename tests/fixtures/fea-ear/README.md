# fea-ear

A short ear, 8 x 8 x 4 mm (M3.17, design-v8.7 §14, C-06): PETG with `e_mpa = 2000`, `nu = 0.35` and `strength_mpa =
40`, held at its `fixed_end` face and loaded with 10 N down on its `load_end` face, 8 mm away. No point of it lies
farther than 5 mm from both faces, so the whole ear lies inside the default 5 mm exclusion zone. Its converged stress
is therefore no strength evidence: `fea.strength` is `unknown` with `fea.strength_ineligible` (`region_empty`), and
`fea.stiffness` keeps its displacement.
