# lamp-cnc-link

`lamp-fdm` with one made CNC part: the upper link LMP-0003 is `supply = "make"`, `process = "cnc"` and
`material = "aluminium"`, as the reference has it (`hw/parts/LMP-0003/part.yaml:4-8`). Nothing else differs in
the project's files, and `tests/test_lamp_fixtures.py` checks that.

It tests a made part whose process has no plugin. Its process checks come out `unknown` with
`process.unsupported` (design-v8.6 §14, M3.5). The FreeCAD document puts LMP-0003 in `Make` (M4.20).

The `README.md` of `lamp-fdm` applies to the rest. LMP-0010 has no manufacturer, MPN or supplier. This project
can't be released as it stands either. `MAPPING.md` lists each old path against its new one.
