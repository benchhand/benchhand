# bracket-sheet-fillets

`bracket-sheet` (design-v8.7 §14, M4.11) with fillets on BRK-0001's sheet (M6.4a, bead bhn-bn3w.9.11). The
L-bracket's inner bend is R3 and its outer bend R5. A notch 8 deep and 8 wide is cut into the base's end, its two
inner corners filleted R3, and a groove of R2 runs across the base's top, its centre 1 mm above the top face.

BRK-0001's `[drawing]` table states three radii. The inner bend's is drawn on its leader as `R3`, with no location
for its centre, which its tangent faces fix. The notch fillets share one radius with `count = true`, drawn once as
`2x R3`; each fillet has its own parameter, so a test can make them unequal. The groove's radius has
`centre = ["A", "B"]`: its centre is located by one coordinate from each datum's plane, 3 from A and 14 from B.
BRK-0002 models the same solid in CadQuery, and its build is committed under
`providers/kernel/tests/fixtures/bracket-sheet-fillets-cq/`.
