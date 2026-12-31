---
title: The built-in providers
description: The providers that ship with benchhand.
sidebar:
  order: 2
---

benchhand ships with these providers.
Each runs in its own process and environment, as [What providers are](/concepts/providers/overview/) describes.

| Provider | Kinds | Hooks |
|---|---|---|
| `kernel-cadquery` | `kernel` | `build`, `export`, `inspect` |
| `kernel-build123d` | `kernel` | `build`, `export`, `inspect` |
| `freecad` | `cad-app`, `cli` | `document-export`, and the `probe` subcommand |
| `sheet-flatmat` | `cad-app` | `unfold` |
| `solver-calculix` | `solver`, `cli` | `solve`, `mesh`, `render`, and the `probe` subcommand |
| `topopt-scikit` | `solver` | `density` |
| `dynamics-mujoco` | `dynamics` | `hold` |

## Kernels

A part's `model.py` is a CadQuery or a build123d script, and the matching kernel provider runs it.
`kernel-cadquery` and `kernel-build123d` each run in their own uv environment, because CadQuery uses OpenCASCADE 7.9 and build123d uses 8.0.

A kernel's hooks are behind the output and inspect tools:

- `build` runs the script and writes STEP AP242 and a GLB, for `model.build`;
- `export` writes other formats, such as STL and 3MF, for `model.export` and a build's print files;
- `inspect` answers geometry queries, for `model.measure`, `model.section`, `model.mass_props` and `model.interference`, and measures what a build's checks need, such as wall thickness, overlaps and joint sweeps.

## FreeCAD

The `freecad` provider runs FreeCAD headless under FreeCAD's own Python, through `freecadcmd`. A build uses it to write the FreeCAD document of the scene, `cad/<project-id>.FCStd`, which the `cad.document` check reads back. Part sheets are laid out by the kernel provider and painted by benchhand itself, not by FreeCAD.

It owns benchhand's FreeCAD install:

- **Lookup.** It finds FreeCAD through the `FREECADCMD` environment variable, `PATH`, the macOS application bundle, an AppImage, or benchhand's own download directory.
- **The supported list.** Each benchhand release ships `freecad-versions.toml`, which lists every supported version with its platforms, download URLs, SHA-256 and a status: `supported`, `deprecated` or `removed`. A FreeCAD that isn't on the list is refused, with a fix that names the supported versions, and a `deprecated` version gives a warning. The download offers only `supported` versions.
- **The managed install.** With your consent, `benchhand setup` downloads a supported version into `~/.local/share/benchhand/freecad/<version>`.

A provider can add its own CLI subcommands, and `freecad` adds its compatibility probe as `benchhand freecad probe`, run in a project folder.
[Install](/getting-started/install/) shows the setup steps.

## Solvers, sheet metal and dynamics

- `solver-calculix` meshes a made part with gmsh and solves its load cases with CalculiX, as separate processes, for `fea.strength` and `fea.stiffness`. `benchhand solver-calculix probe` checks that gmsh and `ccx` are there in an accepted version.
- `sheet-flatmat` unfolds a sheet-metal part with flatmat into a flat pattern and a bend table, for the `sheet.*` checks.
- `topopt-scikit` optimises a design space's density field with scikit-topt, for `analysis.topopt`. Its result is a suggestion, never a check.
- `dynamics-mujoco` runs a motion case's hold with MuJoCo, for `motion.hold`.

Interference and the joint sweeps are measured by the kernel providers, and the process checks are part of benchhand itself.
[Process checks](/concepts/manufacturing/process-checks/) explains them.
