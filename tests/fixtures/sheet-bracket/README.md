# sheet-bracket

A 2 mm DC01 bracket (M3.23, design-v8.7 §14): a 40 mm wide base with two 90 degree bends of 2 mm inner radius that
raise 20 mm flanges, a 6 mm hole in the base and a relief at each end of each bend. It is made on the press brake
`brake-a` of §7, which `machines.toml` holds as the project's own entry: the punch `straight-88`, the die `v12` and
one coupon row, a `din` k of 0.84, which the sheet plugin reads as K = 0.42.

The record loads and validates (`tests/test_sheet_record.py`). `model.py` is the geometry the sheet plugin will
measure (M3.24 and M3.25). It draws each bend as an inner and an outer arc about one centre, and the cadquery kernel
suite builds it and reads back the bends, the wall, the hole and the four reliefs
(`providers/kernel/tests/kernel/test_sheet_bracket.py`).

The model takes two more parameters for M3.25's variants: `hole_x`, the hole's centre along the base, and `relief_into_base`, which `false` turns into reliefs that cut only the flange and the bend. A `flange_height` equal to the bend's outer radius is a flange with no straight part. The press brake is design-v8.7 §7's: its v12 has a 1.5 mm shoulder, which no die of flatmat's catalogue has (the catalogue's V12 has 1.2 mm), so the sheet plugin sends flatmat no tools for it and reports the mismatch. The plugin's tests give the catalogue die as a case of its own.

`flow.toml`'s `[build]` list holds `cad.document` with `readback`, `mass_target` and `sheet.*`: a list that leaves it out reads it `unknown` with `check.excluded` in every build (bhn-1oget). With a FreeCAD on the host it passes and the release holds the document; without one it is `unknown` with `fcstd.freecad_missing` and a release waives it. `lamp-mixed` takes this brake, this material and this model for its two sheet-metal links.
