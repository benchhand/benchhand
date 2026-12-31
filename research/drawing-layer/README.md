# Drawing layer spike (bhn-8zkdj)

The study L-bracket, drawn by benchhand's own drawing layer: views from
build123d 0.14 `drawing_view`, annotations from the part record, the sheet
painted by the Typst wheel. The design, the results and the follow-up work are
in [docs/design/drawing-layer.md](../../docs/design/drawing-layer.md); the
decision is [ADR-0029](../../docs/adr/0029-own-drawing-layer.md).

```sh
uv run python -m drawing_layer /tmp/sheet
uv run python -m drawing_layer /tmp/approved --decisions fixtures/bracket/issue-decisions.yaml  # APPROVED, with the fixture's legal owner
```

The spike has its own environment and lock. The repository's `task check`
lints it. Its tests were removed once the layer was ported; the drawing tests
now live in `providers/kernel/tests/kernel/test_drawing.py`.
