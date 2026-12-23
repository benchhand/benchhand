# bracket-sheet-section

`bracket-sheet` with a section view through the 6 mm hole's axis (design-v8.7 §14, M4.13): each part's `[drawing]`
table gains `{ id = "section_a", kind = "section", through = ["hole"] }`. Nothing else changes, so the folder holds
the two `part.toml` files and nothing more. The parts' `model.py`, `benchhand.toml` and `assembly.toml` are
`bracket-sheet`'s, and BRK-0002's CadQuery build is `providers/kernel/tests/fixtures/bracket-sheet-cq/`.

The hole's axis runs along z, so with no `normal_axis` the plane holds the axis and the model's x axis, at y = 0. It
is parallel to the principal (front) view, so the section is seen as the front view is, with the near half removed,
and the plane shows edge-on in the top view, its parent.
