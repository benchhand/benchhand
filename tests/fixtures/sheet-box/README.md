# sheet-box

A 1.5 mm DC01 box folded from one strip (M3.25, design-v8.7 §14): four 15 mm flats, three 90 degree bends of 1.5 mm
inner radius that all turn the same way, and a width of 40 mm. It is made on the same press brake as `sheet-bracket`,
`brake-a`. The strip closes round the box's four sides, so the punch can't clear the last flange in any order: flatmat's
bend-order search finds a collision for each bend whichever bends are made before it, and the sheet plugin's
`sheet.bend_sequence` fails with `bend.no_order` (`packages/benchhand-core/tests/process/test_sheet.py`).
`model.py` is the geometry. `providers/sheet-flatmat/tests/fixtures/BOX-0001.step` is what CadQuery builds from it.
