---
title: Process checks
description: The FDM and sheet-metal checks a build runs on each made part, what each reads, and how to read their results.
sidebar:
  order: 2
---

A build judges each made part against the process it names in `part.toml`, such as `process = "fdm"`.
The judging is done by a process plugin inside benchhand.
0.3.0 has two: `fdm` for printed parts and `sheet` for sheet metal.
A part whose process has no plugin gets one result, `unknown` with `process.unsupported`, never a pass.

The kernel provider measures the part, such as its bounds, its walls or its flat pattern, and the plugin judges those figures against the machine and the material that the version saved.
[Machines and materials](/concepts/manufacturing/machines/) describes both.

## Which checks run

`flow.toml`'s `[build]` list names the process checks as `fdm.*` and `sheet.*`.
Each pattern expands, per part of that process, into every check its plugin expects of the part.
The expected set doesn't depend on the list: a check the list leaves out is still expected and is never credited.
Its pair usually reads `unknown` with `check.excluded`, but a pair that the registry declares inapplicable still reads `not_applicable` with its reason, and a `fail` stays a `fail`.
Read the status and reason that the build returns for each pair rather than inferring them from the list.

### FDM

| Check | What it judges |
|---|---|
| `fdm.fits_build_volume` | The part's bounds, in its hinted orientation, against the machine's build volume. It establishes the quantity `print_volume`, so a requirement can name it. |
| `fdm.material_supported` | The material against the machine's `materials`. A machine without that field gets `warn`, and only the material's temperatures are checked. |
| `fdm.temperatures` | The material's nozzle and bed ranges against the hotend's and the bed's highest temperatures. |
| `fdm.enclosure` | The enclosure the material needs against the machine's `enclosed`, `vented` and heated chamber. |
| `fdm.min_feature` | The sampled wall thickness against the thinnest feature the machine prints, and the top and bottom skins against the fewest layers they need. A sampled wall under one nozzle width, or under the calibrated `min_feature_mm` when the machine states one, is `fail`; one under two nozzle widths is `warn`. |
| `fdm.nozzle_layer` | The hinted nozzle against the machine's nozzles, and the hinted layer height against its layer range, or 0.25 to 0.75 of the nozzle with the basis `generic` when the machine states none. |
| `fdm.protect_supports` | Whether the hinted orientation keeps supports off the faces that `[hints.fdm] protect` names. |
| `fdm.print_readback` | Whether `print/<PN>.3mf` and `print/<PN>.stl`, written in the hinted orientation, read back as what was asked for, and whether the print plate that holds the part reads back too. A pass needs a passing readback of the part's own files and of its plate. |

`[hints.fdm]` in `part.toml` sets the orientation, nozzle, layer height, walls, infill, supports and protected faces.
The [FDM contract](/reference/contracts/process/fdm/) lists them.

### Sheet metal

| Check | What it judges |
|---|---|
| `sheet.unfold` | Whether the part unfolds to a flat pattern. |
| `sheet.k_factor` | Where the K factor came from: a bend row of the press brake, or DIN 6935. |
| `sheet.min_flange`, `sheet.hole_to_bend`, `sheet.bend_relief` | The flat pattern's bends against those rules, naming the bend that fails. |
| `sheet.bend_sequence` | A bend order. It is never a pass: a found order is a proposal, and the order is in the result's report. |
| `sheet.other_rules` | The other rules, the press brake's tonnage among them. |

Every sheet check after `sheet.unfold` reads the flat pattern, so it is `unknown` with `unfold.unproven` unless the unfold passed.
The unfold runs in the `sheet-flatmat` provider, and the build writes `cut/<PN>.dxf` and `cut/<PN>.bends.json`.
The [sheet contract](/reference/contracts/process/sheet/) lists the press brake, the material and the hints.

## Results

Each check gives one [check result](/reference/contracts/process/check-result/) per subject, the part number for a process check.
A result has a `status`, `pass`, `fail`, `warn`, `unknown` or `not_applicable`, a message, and where it applies:

- `reason`, a code that says why, such as `machine.missing` or `wall.sampled`;
- `basis`, where a limit came from: `calibrated` for the machine's calibration, `machine` for one of its fields, `generic` for a stated rule of thumb;
- `measured` and `limit`, the figure and the bound it was compared with.

A check that looks at several things takes the worst of them, in the order fail, unknown, warn, pass.
A known failure stays a failure beside an unknown, and an unknown is never hidden by a pass beside it.

With a machine, the FDM plugin also lays the parts out on print plates, `print/plates/<machine>-<n>.3mf`.

The build writes every result to `checks.json` in the build, one result for each (check, subject) pair it expected.
A pair with no result reads `unknown` with `check.not_run`, and an expected check that this benchhand doesn't build yet reads `unknown` with `check.not_built`.
A failed check is a fact about the design, and it blocks the release.
A design-check failure doesn't by itself stop the build from being attached, but other faults can: a planned output that is missing, or an `outputs_present` that the `[release]` list leaves out, records the build as failed.
The agent reads the finished job with `jobs.result`. Only an `attach.outcome` of `attached` means that this job attached a new build.

## Unknown is not a pass

A check that needs something the version doesn't hold records `unknown` with the code that says what:

- **No machine.** When the version holds no machine snapshot for `fdm`, `fdm.fits_build_volume`, `fdm.material_supported`, `fdm.temperatures` and `fdm.nozzle_layer` are `unknown` with `machine.missing`. `fdm.print_readback` is `unknown` with `readback.missing`, since the part is on no print plate. `fdm.min_feature` reaches `unknown` with `limit.missing` only when it has a usable sampled wall, since no nozzle or calibration gives a wall limit, and a skin with too few hinted layers still fails. Add the machine and save again: a version whose only change is its machine is a patch version.
- **No material.** A material the project doesn't define and the plugin has no built-in for gives `material.missing`.
- **No hint.** `fdm.nozzle_layer` is `unknown` with `hint.missing` for a part whose hints give no nozzle and no layer height.
- **No measurement.** A figure the kernel didn't return gives `measurement.missing`, such as `fdm.min_feature` with no wall measurement.
- **No source for a limit.** A limit that neither the calibration, the machine nor a stated rule gives is unknown.
- **A sampled method.** `fdm.min_feature` samples the walls, and a sample bounds nothing. An indeterminate wall measurement is `unknown` with `wall.indeterminate` before any limit is judged. A sampled wall check that finds no thin wall is `unknown` with `wall.sampled`. One that finds a sampled wall under two nozzle widths is `warn`, such as "a sampled wall of 0.42 mm is under the 0.8 mm limit" with the basis `machine`, and a release can waive it. One under one nozzle width, or under the calibrated `min_feature_mm`, is `fail`, and no waiver clears it.

A check that doesn't apply is `not_applicable` with its reason, which is a status of its own and needs no waiver:

- `fdm.enclosure` is `not_applicable` with `enclosure.not_required` for a material that needs no enclosure, with or without a machine;
- `fdm.protect_supports` is `not_applicable` with `protect.none` for a part that protects no face.

## Releasing with process results

`release.prepare` lists each (check, subject) pair that is `warn`, `unknown` or missing in `waivable`, and each `fail` in `failed`.
A waiver names one pair and gives a reason, and no waiver clears a failure.
Waive only a pair that `waivable` lists, with the reason it gives.
[Versions and the freeze](/concepts/record/versions-and-freeze/) describes the release, and [Evidence](/concepts/record/evidence/) how a requirement is credited from a check.
