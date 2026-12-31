---
title: "Tutorial: a drawing"
description: A worked example of a part drawing, from the part's drawing table to the PDF sheet a build paints.
sidebar:
  order: 2
---

This tutorial adds a drawing to a printed L-bracket: 2 mm thick, 40 by 30 mm, 20 mm wide, with one 6 mm hole.
It follows on from [Tutorial: a bracket](/guides/tutorials/bracket/), which covers saving and building.
The project is the repository's `tests/fixtures/bracket-sheet`, with a machine added, and every result quoted here is from one real build of it.

## What you get

A part's `[drawing]` table in `part.toml` requests a sheet. The build plans the sheet only when the project's `benchhand.toml` also has its `[drawing]` defaults and the part can be drawn. A request it can't plan reads `drawing.sheet` as `unknown` with its reason, such as `drawing.unsupported`, and no PDF.
A planned sheet gives these outputs:

| Output | What it holds |
|---|---|
| `drawings/<PN>.pdf` | The part sheet: its views, dimensions, geometric tolerances, notes and title block, with the sheet's painted list, `sheet.json`, attached. |
| `cad/<project-id>.FCStd` | A FreeCAD document of the whole scene, when a supported FreeCAD is installed. |

STEP stays the primary deliverable, and every sheet is drawn from the same build as the STEP file.
0.3.0 paints part sheets only. It has no assembly drawing: a project with assembly operations gets the build guide `report/assembly.html` instead.

## Name the features

A drawing refers to the geometry by feature names, which the model gives.
The model names the features the drawing uses, with a `drawing_features(params, shape)` function beside `build`:

```python
def drawing_features(params: dict, shape) -> dict:
    w = params["width"]
    return {
        "base_bottom_face": {
            "kind": "plane_face",
            "frame": "assembly_zero",
            "patches": [
                {"support_type": "plane", "point_mm": [32.5, w / 4, 0.0], "normal": [0.0, 0.0, -1.0]}
            ],
        },
        # ... one entry for each face, round or bore the drawing names
    }
```

Each entry gives the feature's kind and a witness point on it.
The kernel resolves each one to its faces and writes them to the part's `features.json`.
When a `[drawing]` feature id names no feature of `features.json`, or no face of the STEP holds its witness points, the sheet is refused with `drawing.feature_unknown`.

## Set the product's defaults

`benchhand.toml`'s `[drawing]` table holds what every sheet shares: the projection, the standards, the default sheet and the tolerance policies, one of them the general tolerance that the title block names.

```toml
[drawing]
definition = "model_and_drawing"
projection = "first_angle"
general_tolerance_policy = "fdm_general"
standards = { dimensioning = "ISO 129-1", tolerancing = "ISO 1101" }
default_sheet = { sizes = ["A3"] }

[drawing.tolerance_policies.fdm_general]
kind = "standard"
standard = "ISO 2768-1:1989"
class = "m"
applies_to = ["fdm"]
```

## State the drawing intent

The part's `[drawing]` table says what the sheet shows, never a value: every dimension is measured on the part's STEP.
The [part drawing contract](/reference/contracts/project/drawing/) lists the fields.
For the bracket, an excerpt:

```toml
[drawing]
type = "detail"
tolerance_policy = "fdm_general"
views = [
  { id = "front", kind = "orthographic", normal_to = "front_face" },
  { id = "top", kind = "orthographic", normal_to = "base_top_face" },
  { id = "right", kind = "orthographic", normal_to = "base_end_face" },
]
dimensions = [
  { id = "length", operation = "plane_separation", features = ["upright_outer_face", "base_end_face"] },
  { id = "base_thickness", operation = "thickness", features = ["base_bottom_face", "base_top_face"] },
  { id = "hole_diameter", operation = "diameter", features = ["hole"] },
  { id = "bend_inner_radius", operation = "radius", features = ["bend_inner"] },
  { id = "hole_location_x", operation = "axis_distance", features = ["upright_outer_face", "hole"] },
]
geometric_tolerances = [
  { id = "hole_position", characteristic = "position", features = ["hole"], zone_mm = 0.1, diameter_zone = true, datum_frame = ["A", "B", "C"] },
  { id = "datum_a_flatness", characteristic = "flatness", features = ["base_bottom_face"], zone_mm = 0.05 },
]
notes = [{ kind = "finish", text = "Remove burrs; edges per ISO 13715." }]

[drawing.datum_features]
A = { feature = "base_bottom_face", role = "plane" }
B = { feature = "upright_outer_face", role = "plane" }
C = { feature = "front_face", role = "plane" }

[drawing.edges]
external = [-0.3, 0.0]
internal = [0.0, 0.3]

[drawing.surface_texture]
parameter = "Ra"
limit_um = 3.2
process = "removal_required"

[drawing.sheet]
sizes = ["A4", "A3"]
orientation = "landscape"
scale = "2:1"
```

The `[drawing.features]` table, not shown, gives each named feature its size tolerance, here `{ size = "general" }` for each.
A view is `orthographic`, `section` or `detail`, among others: a section names the features it cuts `through`, such as `{ id = "section_a", kind = "section", through = ["hole"] }`, and a detail view names one `feature` and its own `scale`.
`sheet.sizes` lists the sizes to try in order, and the sheet takes the first one that holds the views at the scale.

Ask the agent to write the table with `record.edit`, then save a version.

## Build and read the sheet

`model.build` paints each sheet in the build job.
For the bracket, the build's `checks.json` held:

- `drawing.sheet` on `BRK-0001`: `pass`, "drawings/BRK-0001.pdf is painted on A3 at 2:1, with sheet.json attached". The first size, A4, can't hold the views at 2:1.
- `drawing.limit_source` on `project`: `not_applicable` with `drawing.no_stated_limit`, because the sheet draws no limit stated by an interface. A sheet that draws one gets a result per limit, on `<PN>/<IF-nnn>`.
- `cad.document` on `project`: `pass`, since FreeCAD was installed, read the document back, and found the same tree of objects, with the same labels and placements, as the build's planned scene. A document that reads back as another tree fails with `fcstd.tree_mismatch` and isn't published.

The job's `attach.outcome` read `attached`, so the sheets belong to that version's kept build.
A build that plans a sheet and paints none is a failed build: `outputs_present` fails with `output.missing`, and the build is never attached.
`drawing.sheet` establishes no quantity, so no requirement is verified by a drawing.

Without a supported FreeCAD, the build plans no FreeCAD document, and `cad.document` is `unknown`: the release needs a waiver for it, and the release manifest lists the waiver.

## Release the drawings

`release.prepare` lists the sheets in the payload, as `drawings/BRK-0001.pdf` and `drawings/BRK-0002.pdf`, beside the STEP files, the print files, the report and the FreeCAD document.
[Versions and the freeze](/concepts/record/versions-and-freeze/) covers the release.

A later change to the part's model or its `[drawing]` table gives a new version, and that version's build holds its own sheets.
