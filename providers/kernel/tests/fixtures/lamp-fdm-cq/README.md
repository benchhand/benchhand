<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# lamp-fdm-cq

Parts of `tests/fixtures/lamp-fdm`, built by kernel-cadquery, for the build123d suite, since no environment holds
both kernels:

- `LMP-0004.step`: the lamp head housing. `test_print_readback_cadquery.py` builds it and compares it with this file.
- `LMP-0001.step` and `features.json`: the base plate, and the `features.json` of both parts
  (`benchhand.features/1`), which `test_drawing_frame.py` draws the lamp's sheets from. Both parts were built
  through `part_stages` and the real provider, as `test_lamp_wall.py` builds LMP-0001, with the font input and
  the `features` output, and the two parts' `features.json` were merged into one file. Their witness points
  hold on `LMP-0004.step` within the resolver's 1e-5 mm.
