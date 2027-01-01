<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# FEA

Goal: Give each part whose strength or stiffness matters its load cases, and bind the requirements they answer to the `fea.*` checks.

## Load cases

- A made part's `part.toml` holds its static load cases as `[[load_case]]` tables, at most 64. Each has an `id`, the `fixed` features whose faces are held in every direction, and the `forces`, each a total force `n` in newtons, `[x, y, z]` in the part's frame, spread over the faces of its `feature`. `exclude_mm` sets the zone round a held or loaded face that stress isn't judged in.
- A feature is one that the part's `features.json` names. The build checks that it exists.
- Each case is solved alone, in the part's own frame, with no contact. A part's material needs its `e_mpa` and `nu`, and `strength_mpa` for `fea.strength`, or the checks read `unknown` with `fea.material_missing`.

## The checks

`model.build` solves each case, and each gives two pairs on `<PN>/<case>`:

- `fea.strength` measures `safety_factor` in the region it judges. It can fail a part whose region fails, but it never passes one: FEA reads no stress inside the excluded zones, so at best it is `unknown` with `fea.strength_regional`. A strength requirement bound to it stays uncredited, so tell the user.
- `fea.stiffness` measures `displacement`. Bind a requirement with a `max` limit in a length.

With no load case on any made part, a listed `fea.*` check stands on `project`, not applicable with `fea.no_load_case`. A case whose result still changes between the finest meshes is `unknown` with `fea.not_converged`, never a pass.

An FEA result describes the model. Never present it as proof that the printed part is strong enough or lasts.
