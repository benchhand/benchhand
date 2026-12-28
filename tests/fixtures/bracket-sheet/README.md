# bracket-sheet

The drawing spike's study L-bracket as a project (design-v8.7 §14, M4.11; `research/drawing-layer/`): t 2, inner bend
radius 2, outer 40 x 30, width 20 and one 6 mm hole. BRK-0001 models it in build123d and BRK-0002, the same solid, in
CadQuery. Each part has a `drawing_features` hook that names the faces and bend rounds its `[drawing]` table
dimensions, and the spike's `drawing` block in TOML, with `process = "fdm"`. The spike's note of the bend radii is
replaced by two radius dimensions, so the sheet paints the radii measured on the STEP. `benchhand.toml [drawing]` holds the blocks of the spike's
`product.yaml`. The record's first sheet size, A4, can't hold the sheet at 2:1, so it is drawn on A3.

`flow.toml` (M4.12) lists `drawing.sheet` in the build and `outputs_present` in the release, so a build assesses the
sheets, and a build missing a planned `drawings/<PN>.pdf` is never attached.
