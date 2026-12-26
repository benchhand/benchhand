# bracket-sheet-fit

`bracket-sheet` with a bought pin, BRK-0003, in BRK-0001's 6 mm hole (design-v8.7 §14, M4.12). A `fit` interface,
IF-001, joins the hole to the pin's `shank` and states only `clearance_mm`: no ISO 286 designation and no limits.
BRK-0001's `[drawing]` table sizes the hole with its `hole_diameter` dimension, so the build plans no sheet for
BRK-0001, and its `drawing.sheet` is `unknown` with `drawing.unsupported`, naming IF-001. BRK-0002 has no fit, so its
sheet is drawn as in `bracket-sheet`.

The folder holds only what changes: `assembly.toml` places the pin, `interfaces.toml` holds the fit,
`materials.toml` adds the pin's steel, and `parts/BRK-0003/` is the pin, modelled in build123d. Every other file,
`benchhand.toml` and the two brackets among them, is `bracket-sheet`'s.
