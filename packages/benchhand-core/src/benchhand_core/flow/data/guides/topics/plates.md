<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Plates

Goal: Know where the build's print-bed layouts come from, and what they prove.

## The layout

- A build of every part lays its made FDM parts out on the bed of the machine each part's process uses, as `print/plates/<machine>-<n>.3mf` and `.step`. Nothing in the record lays a plate out: the build makes them, in the same way each time.
- Parts are grouped by material, and each material starts a plate of its own. Within a group they go in part-number order along X, then in rows along Y, a margin from the bed's edge and a gap apart, each in the orientation its `[hints.fdm]` gives. A plate holds at most 64 parts.
- A part larger than the bed less its margin, or taller than the machine, is on no plate. `fdm.fits_build_volume` judges each part against the raw build volume, not the bed less its margin, so a part can pass it and still be on no plate: it proves no requirement that a part fits on a plate.
- The machine comes from the user's machine library or `machines.toml`, and `[machines]` in `benchhand.toml` names it. Without one, the checks that need it read `unknown` with `machine.missing`; add the user's printer with `machine.new`, with the values the user gives.

## What a plate proves

The build reads each plate back. A part's `fdm.print_readback` stays a pass only while its plate read back as a pass. A plate is a starting layout for the person who slices, not proof that the print succeeds. The release ships the plates with the build's digests.
