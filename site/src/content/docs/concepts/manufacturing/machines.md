---
title: Machines and materials
description: How a project names the machine each process uses, and the materials its parts are made from.
sidebar:
  order: 1
---

A process check judges a part against a machine and a material.
The machine comes from your machine library, and the material from the project's `materials.toml` or the process plugin's built-in materials.

## The machine library

Your machines live in one file of your own, outside every project: `~/.config/benchhand/machines.toml`, or `$XDG_CONFIG_HOME/benchhand/machines.toml` when that variable names an absolute folder.
Each entry is one machine under an id, such as `h2d`, and its `process` says which plugin reads it: `fdm` for a printer, `sheet` for a press brake.
The [machine library contract](/reference/contracts/config/machine-library/) lists the fields, and the [FDM](/reference/contracts/process/fdm/) and [sheet](/reference/contracts/process/sheet/) contracts give each process's own.

An FDM machine needs its build volume, its nozzle diameters and the hotend's highest temperature.
Every other field, such as the bed temperature, the enclosure or the materials it prints, stays out until you know it.
A press brake needs at least one punch and one die, and its bend table holds the bends you measured.

```toml
[h2d]
process = "fdm"
build_volume_mm = [325, 320, 325]
nozzle_mm = [0.4]
hotend_max_c = 350
bed_max_c = 120
enclosed = true
notes = "Bambu Lab H2D; values from the vendor tech specs page"
```

The agent writes the library with the machine tools, never by hand:

- `machine.new` adds a machine under a new id. When a required field is missing, it returns each one with its type and unit, so the agent can ask you.
- `machine.edit` sets fields of a machine the library holds. A table such as `calibrated` is set field by field, and the whole machine is checked against its contract before the write.
- `machine.list` lists the library, the project's overrides, the machine each process of the project uses, and the machines with no calibrated values.
- `machine.show` shows a machine as the project resolves it, with the source of each field.

`machine.edit` keeps the file's comments and layout.
A library write takes the library's lock, and the bytes it replaces go to `recovered/` in the library's folder: `$XDG_CONFIG_HOME/benchhand/recovered/` when that variable names an absolute folder, else `~/.config/benchhand/recovered/`.

## The machine a project uses

`benchhand.toml` names one machine per process:

```toml
[machines]
fdm = "h2d"
```

A project's `machines.toml` can override fields of that machine for this project only, such as a second nozzle:

```toml
[h2d]
nozzle_mm = [0.4, 0.6]
```

The resolved machine is the library's entry with the project's entry laid over it, field by field.
A table, such as `calibrated`, merges field by field, and any other value, a list included, is replaced whole.
An id that the library doesn't hold must be complete in `machines.toml`, so a collaborator without your library can still build.
The [project machines contract](/reference/contracts/project/machines/) gives the override's shape.

When the project names no machine for the process of its made parts, or neither file holds the id it names, `machine.list` and `machine.show` say so, with `machine.missing` or `machine.not_found`, and the next action `machine.new`.
The save still succeeds.

## A version keeps its machine

`version.save` resolves each machine and writes it into the version, under `.benchhand/version/machines/<process>.json`, and the version's manifest records its SHA-256.
A build reads the machine from that snapshot, never from the live library.
A library edit therefore changes no saved version: it shows as a change at the next save, and a save whose only change is the machine is a patch version, with the reason `machine.changed`.

The release check `machine_resolved` judges only the processes that have a machine kind, such as `fdm`, and that a made part uses.
It passes for such a process when the version holds that process's snapshot and the snapshot matches the SHA-256 the manifest records.
Without one, or with one that doesn't match, it is `unknown` with `machine.missing`, and the release needs a waiver for it.
A version with no made part of such a process gets `not_applicable` with `machine.not_needed`.

## Measured, not stated

A machine's fields describe the machine as its maker states it.
What the machine achieves goes under `calibrated`, and only when you measured it, such as:

- `min_feature_mm`, the thinnest feature it prints;
- `min_skin_layers`, the fewest layers a horizontal skin needs;
- `overhang_max_deg`, the steepest overhang it prints without support;
- `xy_accuracy_mm` and `z_accuracy_mm`.

A check that uses a calibrated value says so with the basis `calibrated`.
A check that uses a field of the machine can have the basis `machine`, and one that falls back to a stated rule of thumb has the basis `generic`.
`basis` is optional, and a result can leave it out even when its check reads a machine field, such as `fdm.fits_build_volume` against the build volume.
A check that needs a value nobody has measured or stated records `unknown`, never a pass.
[Process checks](/concepts/manufacturing/process-checks/) lists which check reads what.

## Materials

A part's `material` names an entry of the project's `materials.toml`, or a built-in material of its process plugin.
The [materials contract](/reference/contracts/project/materials/) lists the fields.

Each entry has a name and a density, and a sub-table for each process or analysis that uses it:

- `[<id>.fdm]`: the nozzle and bed temperature ranges, the enclosure the material needs (`none`, `recommended`, `required` or `heated`), and an optional chamber range;
- `[<id>.sheet]`: the sheet material's figures for bending, with their source;
- `[<id>.mechanical]`: Young's modulus, Poisson's ratio and the strength, for static analysis.

```toml
[petg]
name = "PETG"
density_g_cm3 = 1.27
fdm = { nozzle_c = [230, 250], bed_c = [70, 90], enclosure = "none" }
mechanical = { e_mpa = 2000, nu = 0.35, strength_mpa = 40 }
```

Without an `[<id>.fdm]` sub-table, a part gets the FDM plugin's built-in figures for that id, if there are any: `pla`, `petg`, `asa`, `abs` and `tpu`.
They are vendors' typical figures, so they are estimates.
A load case that needs elastic data the material lacks gives `unknown` with `fea.material_missing`: no built-in figure stands in for it.
