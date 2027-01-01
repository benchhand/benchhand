<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Drawings

Goal: Request a part sheet where one is needed, and read from the checks whether the build drew it.

## Part sheets

- A `[drawing]` table in a made part's `part.toml` requests a part sheet. Only such a part can get a sheet or a `drawing.sheet` check, on its part number. A bought part ordered against its own drawing, with `sourcing = { status = "to_drawing" }`, needs one too.
- A request isn't a sheet. Without the project's part-sheet defaults, the `[drawing]` table of `benchhand.toml`, the build plans no sheet, and the part's `drawing.sheet` reads `unknown` with `drawing.unsupported`.
- A sheet dimensions a feature that a fit interface names with that fit's tolerance class or its limits. A side with neither is unstated, and the build plans no sheet.
- `drawing.limit_source` is expected for each stated limit a sheet draws, on `<PN>/<IF-nnn>`, and says where the limit comes from.

## Read the result

Read whether a part got its sheet from its `drawing.sheet` result after `model.build`, never from its table. The sheets of a built version are part of its build, and the release ships them.

`model.section` cuts a built version by a plane and returns the section with its drawing, for the user to check a wall or a bore. It gives no verdict.
