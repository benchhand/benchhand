# lamp-fdm-motion

`lamp-fdm` with one motion case (design-v8.8 M6.9b; O29 (c)). `head-reach` holds the head tilt `j-003` at its
nominal, the head level at full reach, under gravity for 10 s, with REQ-004's 0.8 kg head as a point load at the
lampholder insert, `[430, 0, 50]` in the head's frame. The pivot's friction is 1.5 N m, the clamp screw's design
target and not a measurement, and its damping 0.05 N m s/rad, an estimate. REQ-008 asks that the head drift at most
1 degree, and `motion.hold` on `head-reach/j-003` verifies it. The flow's build list adds `motion.hold`.

A build runs the case on the `dynamics-mujoco` provider, with each part's mass and inertia from the kernel's
`mass_props`: its volume times its material's density, an upper bound for the two printed parts. The head is printed
with no infill stated, so its mass is only an estimate, and the hold earns no pass: it is `unknown` with
`motion.mass_estimated`, its drift measured as information. Everything below is `lamp-fdm`'s README as it stands.

## lamp-fdm

A hand-authored TOML copy of part of the public lamp in `reference/examples/lamp-arm/` (M1.5). It is the project
that the M1.7 launcher test opens, that M2.4 derives entity goldens from, and that M3 and M4 build.

| Part | Supply | Process | Material | In the reference |
|---|---|---|---|---|
| LMP-0001 base plate and pivot boss | make | fdm | petg | `hw/parts/LMP-0001/` |
| LMP-0003 upper link | existing (context) | none | aluminium | `hw/parts/LMP-0003/` |
| LMP-0004 lamp head housing | make | fdm | petg | `hw/parts/LMP-0004/` |
| LMP-0008 bushing, SPIROL CL8000 | buy | none | brass | `hw/parts/LMP-0008/` |
| LMP-0009 bushing, SPIROL CL8100 | buy | none | brass | `hw/parts/LMP-0009/` |
| LMP-0010 lampholder insert | buy | none | brass | `hw/parts/LMP-0010/` |

`MAPPING.md` lists each old path and id against its new one, the units and frames, and the fields left out.

## Not releasable as it stands

LMP-0010 has no manufacturer, MPN or supplier. The reference says no catalogue part meets its requirement (an
M10x1-6H heat-set insert, 12.7 mm long, 12.6 mm over the knurl): `hw/parts/LMP-0010/part.yaml:9-22` and
`hw/parts/LMP-0010/sources/lampholder-insert-requirement.md`. The fixture copies that gap and invents neither a
maker nor a number. Its `designation` is the reference's own text, "no catalogue part identified" included, and
`sourcing = { status = "unresolved", reason }` states the gap in the reference's words. The bought-part save check
(M2.7) is then `unknown` with `part.sourcing_unresolved`, never a pass, and a release needs a waiver for it. The
owner must pick a part, or waive it, before `lamp-fdm` can be released.

## The font

`assets/fonts/base-engraving.ttf` is Droid Sans Bold (Copyright 2005-2008 The Android Open Source Project,
Apache-2.0, `LICENSES/Apache-2.0.txt`; the repository's `NOTICE` lists it), unmodified. The reference has no
font file, and its drawing note names Osifont Bold. `benchhand.toml` binds the file as the input `font`.
LMP-0001's `[inputs]` binds `font_path` to it.

## The machine

`[machines] fdm = "h2d"` names the Bambu Lab H2D, as the reference does (DR-005). The machine itself is a library
entry, not part of the project: `tests/fixtures/project/machines-h2d.toml` is that entry.

## The geometry scripts

Each `parts/<PN>/model.py` is the reference script with two changes. Its `PARAMS` defaults moved to
`[parameters]` in `part.toml`. The two hooks (`build` and `drawing_features`) read `params` directly instead
of merging `PARAMS` under it (design-v8.6 §2: TOML is authoritative). LMP-0001 also loses the
`REQUIRES_OSIFONT` flag, which names a font this fixture doesn't use. The scripts import the kernel's
`cadquery`, so the workspace type checker and linter skip them.
