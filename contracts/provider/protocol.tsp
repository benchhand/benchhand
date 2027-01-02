// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The provider protocol, one published contract written over the files in protocol/, one per hook family
// (bhn-3y56y). This file holds the namespace and the root; each part declares its family's definitions
// and their @@examples. The order of the imports is the order of the published $defs
// (scripts/declarations.mjs), so a new part's import goes after those it follows, and a reordering
// changes the schema. Only this file imports a part. A new definition goes in its family's part, after
// the definitions of the operation it sits beside, and its @@example after that operation's examples:
// two changes to different operations then touch different lines.

import "@typespec/json-schema";
import "./protocol/core.tsp";
import "./protocol/kernel/common.tsp";
import "./protocol/kernel/build.tsp";
import "./protocol/kernel/export.tsp";
import "./protocol/kernel/inspect.tsp";
import "./protocol/cad-app/hooks.tsp";
import "./protocol/cad-app/unfold.tsp";
import "./protocol/cad-app/document-export.tsp";
import "./protocol/solver/hooks.tsp";
import "./protocol/solver/mesh.tsp";
import "./protocol/solver/density.tsp";
import "./protocol/solver/solve.tsp";
import "./protocol/solver/render.tsp";
import "./protocol/dynamics/hooks.tsp";
import "./protocol/dynamics/hold.tsp";
import "./protocol/hooks.tsp";
import "./protocol/cli/run.tsp";
import "./protocol/messages.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}provider/protocol/")
@extension(
  "x-keyword-order",
  #[
    "properties",
    "required",
    "additionalProperties",
    "items",
    "minItems",
    "uniqueItems"
  ]
)
@extension(
  "x-history",
  #[
    #{
      version: "2.41.0",
      note: """
        `provider/protocol.schema.json` 2.41.0, on top of 2.40.0, adds the three contract fields of resident kernel providers (ADR-0028 decisions 5 and 7, ADR-0036; bead `bhn-u2v0i`), each optional:\n
        - `HookResultBase.warm`, a `HookWarm`: whether the hook's job ran on a warm process, `{warm, reason?}`, with `reason` of 1 to 200 characters required when `warm` is false. Every hook result spreads `HookResultBase`, so every hook may send it.
        - `HookDecl.idempotent`: the hook may run again in a fresh process after the process that ran it died without a reply. The manifest's `hooks` share `HookDecl`, so `provider/manifest` 2.1.0 takes it too.
        - `HookParamsBase.deadlineSeconds`, above 0: the seconds left on the host's deadline as the request's first byte went out. The new feature `deadline` carries it: the host sends it only to a provider that lists the feature.\n
        The wire protocol stays 1. Migration note: every 2.40.0 instance still validates and means what it did. Each absent field fails closed: a result without `warm` reads as cold, and the host names the provider in the envelope's `warm_reason`; a hook without `idempotent` isn't idempotent, so nothing replays it; a provider that doesn't list `deadline` gets no `deadlineSeconds`. In `benchhand_contracts.models.provider.protocol_schema`, `HookDecl`, `HookParamsBase` and `HookResultBase` gain the fields and `HookWarm` is a new model.
        """,
    },
    #{
      version: "2.40.0",
      note: """
        `provider/protocol.schema.json` 2.40.0, on top of 2.39.0, lets a `kernel/export` request repeat a part's plate items (bead `bhn-tbmso`): each item is one copy of its part, so a part the BOM counts twice has two items, on one plate or on two, and the plate's 3MF holds a build item for each. The part is still defined once, in `parts` and `geometry`. No key, type or bound changes.
        Migration note: a request that 2.39.0 accepted still validates and means what it did. A provider that predates 2.40.0 refuses a request with a repeated item with `kernel.export_failed`, so the host keeps no plate of it and fails the part's `fdm.print_readback` on the copies no published plate holds; a caller that repeats items needs a provider at 2.40.0 or later.
        """,
    },
    #{
      version: "2.39.0",
      note: """
        `provider/protocol.schema.json` 2.39.0 gives `KernelInspectPartsInput` the optional `strict_boolean` (bead `bhn-zoiar`): `false` skips OCCT's strict Boolean argument check, so each part's `strict_boolean` is `not_run` and the coverage reason says the request didn't ask for it. The host's FDM process checks and plate layout read only the bounds of `inspect`, and send `false`: the check's self-intersection mode takes many minutes on a part with a modelled thread. `KernelStrictBooleanStatus` says `not_run` also means a check that wasn't asked for. No other shape changes; the wire protocol stays 1.
        Migration note: a request that 2.38.0 accepted still validates and means what it did, as an omitted `strict_boolean` is `true`. A kernel provider that predates it would drop the field, as a receiver drops a field its schema doesn't define (section 9), and run the check: the reply is the same shape, only slower.
        """,
    },
    #{
      version: "2.38.0",
      note: """
        `provider/protocol.schema.json` 2.38.0 prepares `kernel/inspect` for reusing sweep sides across builds (bead `bhn-2nzqh`; result cache design, bead `bhn-kagsv`). `KernelJointSweepInput` gains the optional `sweep`, the ids of the joints to sweep, each a joint of `joints` and each once: the kernel still poses the scene from the whole joint table and gives the subjects of those joints alone, in `joints`' order. `KernelSweepRun`, which each swept side spreads, gains the optional `moving`, the occurrences that moved on the side, `engaged`, the static occurrences the kernel took an exact distance or overlap with or halved an interval for, and `envelope`, at most 64 world boxes that hold every box a moving occurrence takes at a pose of the side, grown by the motion bound and the clearance slack; `envelope` is absent when more boxes would be needed. The pair of an `interference` result is now the declaration `KernelInterferencePairRow`, written in place as before, so `store/result-cache-entry` can hold one; its shape is unchanged. A kernel provider lists the new feature `sweep-reuse` when it honours `sweep` and gives the three fields. The wire protocol stays 1.\n
        Migration note: a request that 2.37.0 accepted still validates and means what it did, as an omitted `sweep` is every joint. A provider that predates `sweep` would drop it (section 9) and sweep every joint, so the host sends `sweep` only to a provider that lists `sweep-reuse`, and reuses no side of a provider that doesn't.
        """,
    },
    #{
      version: "2.37.0",
      note: """
        `provider/protocol.schema.json` 2.37.0 lets kernel-build123d's `draw_sheet` draw a part on several sheets (design-v8.8 §M6.4d; bead `bhn-ap1t7`), when the host negotiated the protocol feature `multi-sheet` in `initialize`. A view's `sheet` in the part's `[drawing]` table puts it on that sheet, a detail view goes on its parent's, and the principal view is on sheet 1, with no sheet number skipped. With `multi_sheet = true`, a view that finds no room on its sheet goes to the next one before a larger sheet size is tried. A view off sheet 1 with no letter of its own is named by a reference arrow and its letter, as a rear view out of its place is. The reply's `sheet` holds every sheet, `drawing/sheet.schema.json` 0.5.0's `sheets` after the first, each with its own title block, whose Sheet field reads `n/m`. No shape of this schema changes; the wire protocol stays 1.
        Migration note: a request that 2.36.0 accepted still validates. A 2.36.0 host doesn't offer `multi-sheet`, so a 2.37.0 provider keeps 2.36.0's refusal of a view's `sheet` other than 1 and of `multi_sheet = true`, `drawing.unsupported`, for it. A 2.36.0 provider refuses both the same way under a 2.37.0 host.
        """,
    },
    #{
      version: "2.36.0",
      note: """
        `provider/protocol.schema.json` 2.36.0 gives `KernelReach` the optional `unit_travels` (bead `bhn-i1lhf`): `true` for a part's own insertion path, the host's `assembly.insertion_access`. The envelope is the geometry of an occurrence of the reach's `unit`, which travels with it, so no occurrence of `unit` is an obstacle at any pose and the engagement tolerance doesn't apply; the obstacles are `in_place` less `unit`. The receiver, `receiving`, is an obstacle when the host lists it in `in_place`, with the engagement tolerance, and the new optional `fits` (`KernelReachFit`, at most 16) state the step's intended engagement regions, where an overlap with it is intended; an overlap at the installed pose that no fit explains leaves the receiver unbounded, never clear. A kernel provider lists the feature `reach-insertion` to be sent a reach that sets it.
        Migration note: a request that 2.35.1 accepted still validates and means what it did, as an omitted `unit_travels` is `false`. A kernel provider that predates it would drop the field, as a receiver drops a field its schema doesn't define (section 9), and meet the unit as an obstacle, so the host sends such a reach only to a provider that lists `reach-insertion`.
        """,
    },
    #{
      version: "2.35.1",
      note: """
        `provider/protocol.schema.json` 2.35.1 changes two descriptions only (bead `bhn-g0han`): the print-file and plate readback results say that lib3mf comes from the official `lib3mf` wheel or, on Linux arm64, from `py-lib3mf`. No key, type or bound changes.
        Migration note: none.
        """,
    },
    #{
      version: "2.35.0",
      note: """
        `provider/protocol.schema.json` 2.35.0 lets the `features` select of a `step_query` write a `ribbed_bore` (`store/features` 0.3.0; bead `bhn-2ehl1`, design note bhn-7m48k sections 1 and 3). `KernelStepChosenFeature` gains the optional `ribs`, `tip`, `seat` and `flank`, and its `faces` becomes optional: a `ribbed_bore` names the faces of each region of the hole, `tip`, `seat`, `flank` and optionally `lead_in`, each by `face_list`'s index, and its rib count `ribs`. The kernel writes each face as a patch with its region and the count as `ribs`, and holds the table to what a build holds a `ribbed_bore` to (`kernel.features_invalid`'s checks), so a table it writes is one `recordFeatures` accepts and a press fit reads by its rib set. A `ribbed_bore` without `ribs`, `tip`, `seat` or `flank`, or with `faces`, a bore, shaft or plane_face with the fields of a `ribbed_bore` or without `faces`, a face named in two regions, a face of a kind its region can't take and a count the faces don't make are refused with `kernel.query_invalid`, naming the feature and why: what the schema can't say is the kernel's to refuse. The wire protocol stays 1.
        Migration note: a request that 2.34.0 accepted still validates and means what it did, a `ribbed_bore` with a `faces` list included, which is still refused with `kernel.query_invalid`, now with a message that names the regions. A provider that predates 2.35.0 drops the fields it doesn't know before it validates, so a new field alone doesn't fail: it refuses a `ribbed_bore` choice in the new form with `invalid-params` because the choice has no `faces`, which it still requires, and it still processes a bore with `faces`, dropping any new field. A caller of the new form needs a provider at 2.35.0 or later. Each rib a `ribbed_bore` counts, in a table the kernel writes or one written by hand, must hold a flank and no tip may wrap the whole axis, so a collar at the tips' radius can't be counted as a rib: a build refuses such a table with `kernel.features_invalid`, and a press fit on such a stored feature is unresolved.
        """,
    },
    #{
      version: "2.34.0",
      note: """
        `provider/protocol.schema.json` 2.34.0 adds two selects to a `step_query` (bead `bhn-dyj9j`, design note bhn-7m48k section 1): `face_list`, which lists a STEP file's faces by B-rep index in pages of at most 500 (`KernelStepFaceListValue`), each row with its surface type, its axis and radius where it has them, and a witness point with the face's outward normal that the kernel has checked lies on that face alone, and `features`, which writes the `[features]` table of a part.toml as TOML text for faces the caller chose, each feature a `kind`, its faces and, for a bore, its `lead_in` faces (`KernelStepFeaturesValue`). The authoring aid of the table `recordFeatures` carries (2.32.0): before it, a table's witnesses came from a hand-made face listing. The kernel holds the written table to what a build holds it to (each witness on one face with its normal, each `support_type`, each kind's geometry), and refuses a table that fails with `kernel.query_invalid`, naming the feature and why, so it never writes a table a build would refuse. Both selects read the faces of the shape a build of the file as an imported part checks its table against, the file's one top-level shape as it reads back, and refuse a file that build refuses, with its reason. A page holds no more whole rows than the negotiated `maxMessageBytes` takes, and a table larger than it is refused. It writes no file. The wire protocol stays 1.
        Migration note: a request that 2.33.0 accepted still validates and means what it did. A provider that predates 2.34.0 refuses either select with `invalid-params`, as it refuses any select it doesn't define, so a caller of them needs a provider at 2.34.0 or later.
        """,
    },
    #{
      version: "2.33.0",
      note: """
        `provider/protocol.schema.json` 2.33.0 reads a press fit whose hole feature is a `ribbed_bore` (`store/features` 0.3.0; bead `bhn-gaqnh`, design note bhn-7m48k sections 3 and 4) by its rib set, its tips, flanks and lead-ins: a component is located when it has a face from a tip and one from the shaft's feature, every other face of the hole's occurrence is a rib-set face or a plane across the axis that ends it at the edge of a rib whose tip it meets, in the plane of one of that rib's own edges and within its cross-section, every face of the shaft's occurrence is of its feature and a cylinder or a cone about the axis that faces away from it or a plane across it, it lies outside R_tip and along the axis within the rib set. Its depth is how far it reaches past R_tip. `KernelFitFeatures` gains the optional `hole_diameter_mm`, the smallest and the largest hole the fit's limits give: a `ribbed_bore` whose measured tip diameter lies outside it, or a request that gives none for one, leaves the fit unresolved. A `ribbed_bore` on the shaft's end is unresolved too. `KernelSurfaceFit` gains `ribbed`, the rib count and the tip diameter of a resolved `ribbed_bore`, and `KernelSurfaceReading` gains `ribs`, the ribs whose tips a component meets. `KernelWallThicknessInput` gains the optional `features`, and `KernelWallThicknessPart` the optional `ribs`: the rays that run from one face of a rib of a part's `ribbed_bore` to another face of the same rib, their shortest, and the shortest of every other ray, a ray between two ribs among them, so a host holds a declared rib to a rib limit and every other wall to the wall limit.\n
        Migration note: a request that 2.32.0 accepted still validates. An omitted `hole_diameter_mm` changes nothing for a `bore`; a 2.32.0 host never sends a `ribbed_bore`, which its contract refused in a part.toml. A provider that predates 2.33.0 drops the new request fields, but its features file is held to `store/features` 0.2.0, whose `Feature` allows no `ribs`: it refuses a features file that holds a `ribbed_bore` with `kernel.input_unreadable`, so every `interference` and `joint_sweep` request that sends one fails whole, its other fits and pairs included, not the ribbed fit alone. A features file without a `ribbed_bore` reads as before. Its `wall_thickness` drops `features` and sets no ray apart, so the host judges every ray as a wall. Upgrade the kernel provider with the host. The wire protocol stays 1.
        """,
    },
    #{
      version: "2.32.0",
      note: """
        `provider/protocol.schema.json` 2.32.0 gives `KernelPartRequest` the optional `recordFeatures`, `store/features`' `RecordFeatures`: the `[features]` table of the `part.toml` of a part imported as STEP (bead `bhn-4umo9`). An imported part runs no `drawing_features` hook, so before this its features document held no feature and no press fit on it could resolve. The worker checks each patch against the shape the part's STEP reads back as, as it checks a hook's, and also that its `support_type` is its face's surface type and that each kind's geometry holds, then writes the features with `source` `record`; a table that fails, or one sent with a `script` part, fails the part with `kernel.features_invalid`. A press fit's bore (`KernelFitFeatures`) may also hold patches of region `lead_in`, coaxial cones such as an entry chamfer that face the axis, hold no apex, lie wholly outside the bore's radius and share an edge with the bore or with such a lead-in, and a component's face of a cone of the shaft's occurrence about the bore's axis that holds no apex is read as a cylinder's is, its facing proved over the whole face (`KernelSurfaceReading`); a cone of the hole's occurrence explains nothing unless it is one of the bore's lead-ins. The wire protocol stays 1.
        Migration note: a request that 2.31.0 accepted still validates and means what it did, as an omitted `recordFeatures` is none. A provider that predates it drops it, as a receiver drops a field its schema doesn't define (section 9), and writes no feature, so the part's fits stay unresolved with their reason, as in 2.31.0; nothing is credited.
        """,
    },
    #{
      version: "2.31.0",
      note: """
        `provider/protocol.schema.json` 2.31.0 lets a press fit that states its limits explain each of its overlap components (bead `bhn-5ecrd`, the lead's D18). `KernelInterferenceInput`'s `pairs` gain the optional `fits`, at most 64 `KernelInterferenceFit` each, and the input the optional `features`, a features.json holding each named part's entry. A fit names its interface `id`, the pair's occurrence that holds the bore, `hole`, and the two features its ends meet at (`KernelFitFeatures`). The kernel resolves the bore's faces, which must be coaxial cylinders of one radius that face their axis, read as trimmed, and the shaft feature's faces, and lists each fit in the reply pair's optional `fits`, `KernelSurfaceFit`, resolved or with the reason it isn't. Each component of the reply gains the optional `surfaces`, one `KernelSurfaceReading` for each resolved fit: `located` when it touches the bore and the shaft's named feature, every face it takes from the shaft's occurrence comes from that feature, and each point of it lies out from the bore along its radius with nothing between, outside the bore's radius, with `depth_mm`, an upper bound on how far it reaches beyond the bore's radius. The core credits a located component whose depth is within half the largest shaft less the smallest hole. `KernelSweepFit` gains the optional `surfaces`, `KernelSweepSurfaces`, the same features with that `max_depth_mm`, and `KernelJointSweepInput` the optional `features`: at each sample the kernel reads a component as `interference` does, and one it locates within `max_depth_mm` is intended. Such a fit bounds no interval between samples, and a resolved one is listed in `left_out`. The wire protocol stays 1.
        Migration note: a request that 2.30.0 accepted still validates and means what it did, as an omitted `fits`, `features` or `surfaces` is none. A provider that predates them drops them, as a receiver drops a field its schema doesn't define (section 9), and gives no reading, so the core judges the fit as 2.30.0 did.
        """,
    },
    #{
      version: "2.30.0",
      note: """
        `provider/protocol.schema.json` 2.30.0 changes what kernel-build123d draws for `KernelDrawSheetInput`'s `fits` (design-v8.7 §10 Part sheets; bead `bhn-hdcaj.36`, the lead's D2): a feature that a `KernelSheetFit` names, whose intent is `size = "general"` or `size = "interface"` and whose size no size dimension of the table gives, gets its diameter, with the id `<feature>_diameter`, followed by its fit, when its cylinder faces' trims prove it a whole bore or shaft and the host negotiated the protocol feature `fit-diameter` in `initialize` (PR #1527 review r1, P0). Any other such feature refuses the sheet with `drawing.unsupported`. 2.29.0's provider added no diameter to a feature a fit names, and the core then refused such a sheet before it was drawn. The core now checks the added diameter's painted fit as it checks a table dimension's, and credits it only when the reply's annotation model has exactly one `diameter` of that feature alone, under the added id, reading the painted text. No shape changes; the wire protocol stays 1.
        Migration note: a request that 2.29.0 accepted still validates. A 2.29.0 host doesn't offer `fit-diameter`, so a 2.30.0 provider keeps 2.29.0's refusal for it. A 2.29.0 provider refuses the sheet for a fitted feature no dimension sizes, `drawing.unsupported`, which the core reads as what the layer can't draw yet, never as a pass.
        """,
    },
    #{
      version: "2.29.0",
      note: """
        `provider/protocol.schema.json` 2.29.0 gives `KernelExportInput` the optional `plates` and `KernelExportOutput` the optional `plates` (design-v8.8 §14 M6.6a; bead `bhn-bn3w.9.18`): a `KernelExportPlate` names a print plate, `<machine>-<n>`, its bed, its material, its `KernelPlateItem`s, each a part's own published 3MF and where on the bed the low corner of its turned bounding box goes, and a 3MF and a STEP destination. The provider writes the plate's 3MF from each item's 3MF mesh and the STEP from each part's shape, and gives a `KernelPlateResult` with both files and a `KernelPlateReadback`: lib3mf reads the plate back, each item's triangles held against its part's 3MF under the item's transform, its low corner at its `at_mm`, inside the bed and clear of the other items, and the kernel reads the STEP back. `formats` and `outputs` may be empty, for a request of plates alone.
        Migration note: a request that 2.28.0 accepted still validates and means what it did. A provider that predates `plates` refuses a request that carries them, as the model is closed, and one that asks no format, as it then writes nothing.
        """,
    },
    #{
      version: "2.28.0",
      note: """
        `provider/protocol.schema.json` 2.28.0 gives `ExportTree` the optional `joints` (bead `bhn-bn3w.9.10`; design-v8.8 M6.3b): the scene's joints, each a `KernelSweepJoint` as the record has it, whose `parent` and `child` are both leaves of the scene tree. The `assemble` stage writes each into the scene GLB as a joint frame, a node under a hidden `[Joints]` group whose `viewer/glb-extras` mark holds the joint, and the viewer poses the child's occurrences from them. The product GLB holds none. A joint whose `parent` or `child` isn't a leaf of the scene tree, or a joint given twice, is refused with `kernel.tree_refused`.
        Migration note: a request that 2.27.0 accepted still validates and means what it did, as an omitted `joints` is none. A kernel provider that predates `joints` would drop it, as a receiver drops a field its schema doesn't define (section 9), and write a scene GLB with no joint frame, which the viewer refuses to open when the scene has joints.
        """,
    },
    #{
      version: "2.27.0",
      note: """
        `provider/protocol.schema.json` 2.27.0 gives `KernelDrawSheetInput` the optional `fits`, at most 1,000 `KernelSheetFit` entries (design-v8.7 §10 Part sheets, C-10, C-20; M4.15, bead `bhn-hdcaj.15`). Each names a `feature` of the part and its fit `interface`, with either the ISO 286 tolerance `class` of this part's side, such as `H7` on the hole's part, one of the classes the core's ISO 286 data covers (H, or the shafts c, d, f, g, h, js, k, m, n, p and s, of a grade from 6 to 11), with the nominal `size_mm` its designation names, if any, and no limit deviations; or that side's stated `size_mm`, `lower_mm` and `upper_mm`, and `unconfirmed` when their source isn't known. kernel-build123d follows a size dimension on such a feature with its fit, as `⌀6 H7` or `⌀7.77 ±0.04`, with "unconfirmed" beside limits whose source isn't known, only when the size it draws reads as the fit's `size_mm`, and draws a feature whose intent is `size = "interface"` only with a fit. The same release draws `scale = "auto"` and an `open` surface texture, whose request shape is unchanged.
        Migration note: none: a request that 2.26.0 accepted still validates and draws the same sheet, unless its table asks for `scale = "auto"` or an `open` texture, which 2.26.0's provider refused.
        """,
    },
    #{
      version: "2.26.0",
      note: """
        `provider/protocol.schema.json` 2.26.0 narrows what `kernel/inspect`'s `tool_reach` exempts (design-v8.8 §14 M6.7b; bead `bhn-bn3w.9.21`; PR #1441 review r1, P0). The operated part and every occurrence of a reach's `unit` are obstacles of its envelope at every pose but those within the engagement tolerance of the engaged pose, the first 1/64 mm of travel or the whole reach when it is shorter, and there the envelope may hold them no deeper than that band: the pose at its far end, a short reach's non-engaged start, must overlap none of them (PR #1441 review r2, P0). An envelope that still overlaps the operated part or a member of its unit there or past it, or crosses one further out, is `fail` with `reach.collision` naming it, where 2.24.0 left the unit out of the obstacles over the whole travel and could pass it. The shapes of the request and the result are unchanged, and the wire protocol stays 1, so the feature `reach-engagement` (protocol section 3) tells the peers apart: a kernel provider lists it when its `tool_reach` has this meaning, and the host sends a provider that doesn't no `tool_reach` request, but fails it with `kernel.provider_outdated`, so its reaches stay unknown.
        Migration note: a request that 2.24.0 accepted still validates and a result still validates, but a reach whose envelope meets its unit past the engaged pose, or holds it deeper than the tolerance, now fails, and its collision may name an occurrence of `unit`. A kernel provider before 2.26.0 still exempts the unit over the whole travel and lists no `reach-engagement`, so a 2.26.0 host asks it no tool reach: build with the kernel provider released beside the host.
        """,
    },
    #{
      version: "2.25.0",
      note: """
        `provider/protocol.schema.json` 2.25.0 gives `ExportTreeLeaf` the optional `role` (bead `bhn-bn3w.9.9`; design-v8.8 M6.3a): what the occurrence is to a viewer, a `viewer/glb-extras` `GlbRole`. The `assemble` stage writes it into the mark of the GLB node of the occurrence, and refuses a leaf without one with `kernel.tree_refused`. `kernel/inspect` doesn't read it.
        Migration note: a request that 2.24.0 accepted still validates. A kernel provider that predates `role` would drop it, as a receiver drops a field its schema doesn't define (section 9), and write a GLB whose occurrences hold no role, which the viewer refuses to open.
        """,
    },
    #{
      version: "2.24.0",
      note: """
        `provider/protocol.schema.json` 2.24.0 gives `KernelPartRequest` the optional `modelFormat` (bead `bhn-jathi`): `script`, a `model.py` whose hooks the worker calls, or `step`, the STEP file of an imported part (design-v8.7 §2), whose one top-level shape the worker reads as the part's shape, then writes as AP242 under the request's product name, reads back, measures and depicts as it does a built one. An imported part runs no hook: a `manufacture` fails it with `kernel.manufacture_refused`, and its features document holds no feature. The core sends `step` for a part whose `part.toml` names a `step`, by the path it declares, never a link's target, its file among the request's `sources`, so the provider reads only the saved version's bytes; a `step` request without `sources` fails with `kernel.source_changed`. The wire protocol stays 1, so the feature `step-import` (protocol section 3) tells the peers apart: a kernel provider lists it when it builds a `step` part from its STEP file, and the host sends a provider that doesn't no such part, but fails that part with `kernel.provider_outdated`. A kernel provider also refuses, with `kernel.destination_refused` and before it reads or writes a byte, a part whose output lies outside `outDir`, already holds a file or is a file the part reads, so a failed part removes only files it made.
        Migration note: a request that 2.23.0 accepted still validates and means what it did, as an omitted `modelFormat` is `script`. A provider that predates `modelFormat` would drop it, as a receiver drops a field its schema doesn't define (section 9), and take the STEP file for a model.py, so a kernel provider lists `step-import` to be sent a part imported as STEP; an older provider still builds every part with a model.
        """,
    },
    #{
      version: "2.23.0",
      note: """
        `provider/protocol.schema.json` 2.23.0 adds the hook method `solver/render`, with `SolverRenderParams`, `SolverRenderResult`, `SolverRenderInput` and `SolverRenderOutput` (design-v8.8 §14 M6.8; bead `bhn-bn3w.9.23`): one PNG of the von Mises stress on the deformed mesh of a solve, with the mesh level, `converged` or `not converged`, the displacement scale factor and the model's label drawn in it, written as an artifact of the role `image`. It gives `SolverSolveInput` the optional `results`, where `solver/solve` writes ccx's results file as an artifact of the role `results`, which the render reads. The picture is for a person: no check reads it and it earns no credit. The schema of the hook bodies of the other hooks is unchanged and the wire protocol version stays 1.
        Migration note: none: a request or result that 2.22.0 accepted still validates, and a provider that serves no `solver/render` gets no picture from a core that asks.
        """,
    },
    #{
      version: "2.22.0",
      note: """
        `provider/protocol.schema.json` 2.22.0 gives `KernelPartRequest` the optional `sources` (bead `bhn-zr467`): a `KernelPartSources` with the job's staged source folder `root` and each file below the part's folder but its `part.toml` and each below `lib/`, the model among them, by its `KernelSourcePath` below `root`, with the sha256 the saved version lists, 1 to 10,000 files. The provider reads each once, checks its sha256, writes a verified copy below the part's scratch folder and loads the model from that copy, so neither the model nor what it reads beside it is ever other bytes than the saved version's, whether or not the part can be cached. A file that is missing or isn't its sha256, or a model that isn't among the files, fails the part with `kernel.source_changed`. The core sends `sources` for every part a build asks. Omitted, the model is loaded from its path, as before.
        Migration note: none: a request that 2.21.0 accepted still validates, and a provider that predates `sources` refuses a request that carries it, as the model is closed.
        """,
    },
    #{
      version: "2.21.0",
      note: """
        `provider/protocol.schema.json` 2.21.0 adds the `support_map` operation of `kernel/inspect` (design-v8.8 §14 M6.5; bead `bhn-bn3w.9.16`). `KernelSupportMapInput` names the parts' geometry, a `features` file that holds each part's entry, the `protect` feature ids, 1 to 64, the `orientations` to map, 1 to 16 `KernelSupportOrientation`, each `as-modelled` or a `ProjectRotation`, and `overhang_max_deg`, over 0 and under 90. `KernelSupportMapOutput` gives each part a `KernelSupportMapPart`: `mapped`, with one `KernelSupportMap` per orientation in the request's order, or `unmapped` with a `reason` and no map. Each `protect` id is resolved to its faces or `unresolved`. A map lists the `overhangs` that need support, with each face's area, the `landings` that rays cast along -z from them meet, with the overhangs they came from, the `unclassified` faces with why, `curved`, `boundary`, `shadowed` or `ambiguous`, and the `support_area_mm2`. No tolerance clears a face: one within numerical error of the threshold or the bed is `ambiguous`. A part with a face outside its valid closed solids is `unmapped`. A resolved protected face in none of the three lists is exactly clean. The kernel measures and never judges. The operation is new, so the change is additive.
        Migration note: none: a request or result that 2.20.0 accepted still validates.
        """,
    },
    #{
      version: "2.20.0",
      note: """
        `provider/protocol.schema.json` 2.20.0 adds `bands` to `SolverSolveOutput` (design-v8.7 §6 Strength eligibility, C-06; beads `bhn-vagwp` and `bhn-mvteh`): one `SolverZoneBand` for each held and loaded group, the held groups first, each in the request's order, with the nodes outside the zone that lie within twice `excludeMm` of the group's faces and the largest von Mises stress among them. The core withholds whole-part strength credit unless every band's stress is at most a stated share of the peak, so a stress that rises into a zone, where the part may carry more than any node it reads, gets no credit. `bands` is present only beside `maxVonMisesMpa`, a rule the provider keeps and the core checks, not the schema, so the change is additive. The wire protocol version stays 1.
        Migration note: a result that 2.19.0 accepted still validates; a core that gets a stress without `bands` credits no strength from it.
        """,
    },
    #{
      version: "2.19.0",
      note: """
        `provider/protocol.schema.json` 2.19.0 lets a `wall_thickness` request of `kernel/inspect` name the part's print orientation and gives a sampled part its horizontal skins (design-v8.8 §14 M6.5; bead `bhn-bn3w.9.15`). `KernelWallThicknessInput` gains the optional `rotation`, a `ProjectRotation` that turns each part about the origin before its skins are listed, and `KernelWallThicknessPart` gains the optional `skins`, at most 1,000 `KernelWallSkin`, thinnest first: the `upper_face` that faces up above a `lower_face` that faces down, each a B-rep face index of the part's STEP, with their exact distance in z, `thickness_mm`, never rounded up. With `skins` come, as information that no consumer gives a wall credit on, `unskinned_min_mm`, the shortest ray that doesn't run between the two faces of a listed skin, and `rays_outside_skins`, a `KernelWallRaysOutside` that counts the other rays that lie in no listed skin, `across` and `up` by their direction. The wall sample is still of the part as modelled. The kernel measures and never judges. Each field is optional, so the change is additive.
        Migration note: none: a request or result that 2.18.0 accepted still validates.
        """,
    },
    #{
      version: "2.18.0",
      note: """
        `provider/protocol.schema.json` 2.18.0 gives `DynamicsHoldInput` the optional `bodies`: every part occurrence of the built scene as a `DynamicsBody`, with its world placement at nominal, its mass in grams, its centre of mass in its own frame and, from this version, its inertia tensor about that centre, `inertia_g_mm2`, from the kernel's `mass_props` (design-v8.8 M6.9b; bead `bhn-bn3w.9.25`). `KernelMassPropsInput` gains the optional `inertia`: when true, each part with a density gets its `inertia_g_mm2` in `KernelMassPropsOutput`, the six entries `[xx, yy, zz, xy, xz, yz]` of its inertia tensor about its centre of mass, in its own frame, in g mm^2. A dynamics provider can't run a case without the masses and inertias, and 2.15.0's input carried neither, so a provider refuses a request without `bodies`, or a body without `inertia_g_mm2`, with `invalid-params`; the schema keeps both optional so that the change is a minor one. Migration note: a 2.15.0 request still validates, and a `mass_props` request without `inertia` gets the reply it got before; the core sends `bodies` with their inertias from this version on, and `dynamics-mujoco`, the first shipped provider of `dynamics/hold`, refuses a request without them.
        """,
    },
    #{
      version: "2.17.0",
      note: """
        `provider/protocol.schema.json` 2.17.0 gives `CadAppDocumentProperties` the joints of a `cad-app/document-export` document (design-v8.7 §22, O26; M4.19, bead `bhn-hdcaj.19`): a joint's `JointType`, `Reference1` and `Reference2`, the Labels of what each reference names, `Frame1` and `Frame2`, its two coordinate systems in world coordinates, its `Suppressed` flag, `Detach1` and `Detach2`, its limits `AngleMin`, `AngleMax`, `LengthMin` and `LengthMax` with the four `Enable` flags, and a grounded joint's `ObjectToGround`. Each is optional, so the change is additive. The FreeCAD provider writes a `Joints` group in the Assembly with one joint per record joint and a grounded joint for each occurrence that no joint moves, and reads them back. The schema of the hook bodies is unchanged and the wire protocol version stays 1.
        Migration note: a result that 2.14.0 accepted still validates; one whose document has no `Joints` group isn't the tree the core expects, so its document isn't credited.
        """,
    },
    #{
      version: "2.16.0",
      note: """
        `provider/protocol.schema.json` 2.16.0 adds the `tool_reach` operation of `kernel/inspect`, which both kernels serve (design-v8.8 §14 M6.7; bead `bhn-bn3w.9.20`). `KernelToolReachInput` carries the `geometry`, the scene's placed `occurrences`, the `reaches` to check and an optional `budget` of samples, 20,000 at most and by default. Each `KernelReach` has the host's `id`, the operated `base`, the `unit` that moves with it, the occurrences `in_place` at the step's state, the `receiving` occurrence whose frame `approach` is in, `reach_mm`, and the `envelope`, a part number of the geometry or a sourced STEP file (`KernelReachEnvelope`). `KernelToolReachOutput` holds one `KernelReachSubject` for each reach, in the request's order, with the obstacle sets built, the samples taken and the budget in force. A subject records the base's world placement, the envelope's world bounds at the engaged pose, its samples and its `intervals`, each `clear`, `unbounded` or `collision`, and is `pass`, `fail` with `reach.collision`, or `unknown` with `reach.clearance_unbounded` or `reach.budget_exceeded`. A `KernelReachPass` has two samples at least, positive `measured` travel and exactly one interval, `clear`, from 0 to a travel above 0 and naming no obstacle. The hook's coverage is `unknown`, with a reason that counts them, when a subject is `unknown`. The intervals of a request list at most 1 MiB of obstacle paths, and an interval counts the rest in `obstacles_omitted`. The kernel measures and never judges. `KernelQueryInvalidOutput` may name `tool_reach` as its operation. A new operation is a minor change.
        Migration note: none: a request or result that 2.13.0 accepted still validates.
        """,
    },
    #{
      version: "2.15.0",
      note: """
        `provider/protocol.schema.json` 2.15.0 adds the `dynamics` hook kind and its one method, `dynamics/hold`, with `DynamicsHoldParams` and `DynamicsHoldResult`, and the bodies they carry (design-v8.8 M6.9a; O29 (c); bead `bhn-bn3w.9.24`): `DynamicsHoldInput`, one motion case of the record with every joint of the scene as a `DynamicsJoint` (a `KernelSweepJoint` with its `start`, whether the case holds it, and its `friction_nm` and `damping`; a held joint without `friction_nm` is refused), gravity in m/s^2, `duration_s` and the `payloads`; and `DynamicsHoldOutput`, one `DynamicsDrift` for each held joint, in degrees or mm. A new kind and a new hook are a minor change. Migration note: none, because the kind and the method are new and no shipped provider serves them yet.
        """,
    },
    #{
      version: "2.14.0",
      note: """
        `provider/protocol.schema.json` 2.14.0 gives `CadAppDocumentExportOutput` the optional `sha256`: the sha256 of the saved file's bytes that the readback job of `cad-app/document-export` opened, which binds the read-back tree to one file (design-v8.7 §22, O26; M4.18, bead `bhn-hdcaj.18`). The FreeCAD provider reads the staged document's bytes once, opens a private copy of them, reports their sha256 and lists the document only when the file it publishes has those bytes. The core credits a document only when its verified artifact's sha256 is the output's. The schema of the hook bodies is unchanged and the wire protocol version stays 1.
        Migration note: a result that 2.13.0 accepted still validates; one without `sha256` is never credited by the core, so its document isn't published.
        """,
    },
    #{
      version: "2.13.0",
      note: """
        `provider/protocol.schema.json` 2.13.0 adds `peakClearanceMm` to `SolverSolveOutput` (design-v8.7 §6 Strength eligibility, C-06; M3.17, bead `bhn-ni4ib.18`): a lower bound on the distance in mm from the node of the largest von Mises stress outside the zone to the faces of the held and loaded groups, which the core's eligibility rule reads to tell a peak at the zone's edge from one inside the part. It is present only beside `maxVonMisesMpa`, a rule the provider keeps and the core checks, not the schema, so the change is additive. A core that gets a stress without it can't rule out a peak at the zone's edge, so it gives the stress no strength credit. It also raises the most groups of `SolverMeshInput`, `SolverMeshOutput` and `SolverGroupMap` from 64 to 128, so every load case `project/part` accepts, with 64 held features and 64 forces, reaches gmsh. It adds `solvedSha256` to `SolverSolveOutput`, the identity of what the provider solved: a digest over the bytes of the mesh and the group map it read, the material, the held groups, the forces and `excludeMm`. The core works it out from its own request and credits no level whose reply names another, so a reply replayed for another mesh or another load case is never a level. It is optional in the schema, so the change is additive; a core that gets a solve without it credits nothing from it.
        Migration note: none: a request or result that 2.12.0 accepted still validates.
        """,
    },
    #{
      version: "2.12.0",
      note: """
        `provider/protocol.schema.json` 2.12.0 adds what a `solver/solve` request carries in `input` and its result in `output` (design-v8.7 §6 Static analysis; M3.16, bead `bhn-ni4ib.17`): `SolverSolveInput`, the core's copy of a mesh and its group map, the material, the `held` groups, the `forces`, each a `SolverSolveForce` spread as a uniform traction over its group's faces, the triangles of the mesh's physical surface of the group's id, and `excludeMm`; and `SolverSolveOutput`, with the ccx version, the node count, one `SolverForceCheck` per force, with the deck's loads at the group's nodes that aren't held beside ccx's total there, the reaction, the nodes outside the zone, and the largest displacement and the largest von Mises stress outside the zone. A solve whose loads don't check has the code `fea.load_mismatch` (`SolverSolveCode`) and neither value. `SolverSolveParams` and `SolverSolveResult` are unchanged: the definitions are what `input` and `output` carry, so the change is additive.
        Migration note: none: a request or result that 2.11.0 accepted still validates.
        """,
    },
    #{
      version: "2.11.0",
      note: """
        `provider/protocol.schema.json` 2.11.0 has `kernel/build` measure each solid of a part (design-v8.7 §22, O26; bead `bhn-hdcaj.35`). The `PartBuildRecord` that a passing part's `record` names is `record/part-build` 0.3.0, and its `metrics.per_solid` holds one entry for each solid of the STEP file the kernel wrote, in the order OCC's reader gives them: the box of the solid's geometry in the part's frame, in mm, and its pose, a 4×4 row-major matrix. Both kernels measure it from the written file, so the core's expected document tree (M4.18) holds a box for every solid that is independent of FreeCAD's readback, and no longer only its structure. The schema of the hook bodies is unchanged and the wire protocol version stays 1. A part of more than 1,000 solids has no `per_solid`.\n
        Migration note: a request or result that 2.9.0 accepted still validates. A record from a kernel provider before 2.11.0 has no `per_solid`, and the core builds no expected tree that checks the geometry from it: rebuild the part with a 2.11.0 provider.
        """,
    },
    #{
      version: "2.10.0",
      note: """
        `provider/protocol.schema.json` 2.10.0 gives `SolverMeshOutput` the optional `quality`, a `SolverMeshQuality` of the volume elements' mean ratio, its `worst` and its `mean`, each from 0 to 1 (design-v8.7 §6 Static analysis; M3.15, bead `bhn-ni4ib.16`). `solver-calculix` serves `solver/mesh` and reports it, so two runs of one request can be compared by their counts, groups and quality. `SolverMeshInput`'s description names the two other refusals of a run, `fea.mesh_failed` for a mesh gmsh refuses and `fea.load_unapplied` for a loaded group on whose faces no volume element has a face, each a `fail` with no `output`, that a feature with a witness on no face or on several resolves to none, and that the provider refuses an output path that resolves to an input or to the other output.
        Migration note: none: a request or result that 2.8.0 accepted still validates.
        """,
    },
    #{
      version: "2.9.0",
      note: """
        `provider/protocol.schema.json` 2.9.0 keeps an integer parameter an integer (design-v8.7 §2 Parameters; bead `bhn-ni4ib.43`). `KernelParameter` gains an `integer` member: a part.toml integer such as lamp-fdm's `grip_flutes = 20` reached the model as `20.0`, because the generated model read every number as a float, and `range()` refused it, so the part failed with `kernel.model_failed`. The model now gets `20`, an `int`; a number with a decimal point, such as `20.0`, stays a `float`. A vector stays numbers. The wire protocol version stays 1, so the feature `integer-parameters` (protocol section 3) tells the peers apart: a kernel provider lists it when its model gets an integer as an `int`, and the host sends no integer parameter to a provider that doesn't, but refuses that part with `kernel.provider_outdated`. A host before 2.9.0 turned the integer into `20.0` before it sent it, so a 2.9.0 provider can't tell it from a declared `20.0`.\n
        Migration note: a request that 2.8.0 accepted still validates. A model that read an integer parameter as a float gets an `int`, and a part's cache key, which hashes its request, changes for a part with an integer parameter. A kernel provider lists `integer-parameters` to be sent a part with one; an older provider still builds every part without one.
        """,
    },
    #{
      version: "2.8.0",
      note: """
        `provider/protocol.schema.json` 2.8.0 makes a part's parameters the request's (design-v8.7 §2 Parameters and Input bindings; M3.1, bead `bhn-ni4ib.1`). `KernelPartRequest` gains the optional `parameters`, at most 1,000 `KernelParameter`s by the name the model reads (a number, a vector of 1 to 1,000 numbers, a string of at most 256 characters or a boolean), and the optional `inputs`, at most 64 `KernelFileRef`s by the model parameter that receives each bound input file. The model's hooks get exactly those, with each input's verified copy in place of its ref: the provider no longer merges a model's `PARAMS` under them. A hook that reads a parameter the request lacks fails the part with `parameters.missing`, and a parameter no hook read is a `parameters.unused` warning. The stage's `font` reaches only a part whose `inputs` binds `font_path` to that same ref; a part that binds another fails with `kernel.font_unusable`. The wire protocol version stays 1.\n
        Migration note: a request that 2.7.0 accepted still validates. A model that read a default from its `PARAMS` through the provider now fails with `parameters.missing` until the request carries the parameter, and a part that read `font_path` from the stage's font binds it in `inputs`.
        """,
    },
    #{
      version: "2.7.0",
      note: """
        `provider/protocol.schema.json` 2.7.0 lets `cad-app/document-export`'s read-back tree catch a move that is baked into a solid's geometry (design-v8.7 §22, O26; bead `bhn-hdcaj.30`). `CadAppDocumentProperties` gains `BoundBox`, a `CadAppBounds` of a Part::Feature's bounding box, `[xmin, ymin, zmin, xmax, ymax, zmax]` in mm, in the frame of the feature's App::Part: the box of the geometry of the shape the feature holds, without the shape's triangulation and tolerance (FreeCAD's `optimalBoundingBox(False, False)`). It is omitted from a feature that holds no shape or a shape with no extent, and from any other kind. A translation that is baked into the shape leaves the solid's `Placement`, `ShapeType` and volume as they were; the box moves with it, so the core's expected tree, which holds the box that the caller measured of each solid in its STEP, reads such a document as a mismatch, and so does a box that is omitted. It is optional, so a 2.5.0 result still validates.\n
        Migration note: none: a request or result that 2.6.0 accepted still validates.
        """,
    },
    #{
      version: "2.6.0",
      note: """
        `provider/protocol.schema.json` 2.6.0 gives `kernel/export` the print orientation and the print-file readback (design-v8.7 §6 FDM, C-12; M3.20a, bead `bhn-ni4ib.34`). Each entry of `KernelExportInput`'s `parts` gains an optional `rotation`, a `project/shared` `ProjectRotation`: the STL's corners are turned by it about the origin, and the 3MF keeps the mesh as modelled with the rotation as its build item's transform. `KernelExportOutput` gains an optional `readback`, one `KernelPrintReadback` per part exported in both formats whose two files were written: lib3mf reads the 3MF and trimesh the STL, each file is held against the request's STEP shell by shell, by its figures and in space both ways, and the STL against the 3MF as its transform places it, and each wrong field is a `KernelReadbackField`, or the status is `unknown` with `readback.oracle_missing` on Linux arm64 or where lib3mf or trimesh isn't installed, or with `readback.not_compared` when the files' bodies are past the bounded comparison. A `pass` carries no `reason`. Both fields are optional, so the change is minor. Migration note: none: a request or result that 2.5.0 accepted still validates, and a request without `rotation` exports as before.
        """,
    },
    #{
      version: "2.5.0",
      note: """
        `provider/protocol.schema.json` 2.5.0 adds the `mount_distance` operation of `kernel/inspect`, which both kernels serve (design-v8.7 §2 Assembly operations; M4.22a, bead `bhn-hdcaj.28`). `KernelMountDistanceInput` carries the `geometry`, the scene's placed `occurrences` and the `mounts` to measure, each a `KernelMountPoint`: the `joint`, the instance paths of its `parent` and `child`, and the `point` in the parent's frame. `KernelMountDistanceOutput` holds one `KernelMountMeasure` for each mount, in the request's order: the point in the world frame and, for each side, a `KernelMountSide` with the occurrence, its part number and the exact distance in mm from the point to the nearest face of the placed shape, 0 where the point lies on a face. The kernel measures and never judges; the `mount` check reads the distances. `KernelQueryInvalidOutput` may name `mount_distance` as its operation. A new operation is a minor change.\n
        Migration note: none: a request or result that 2.4.0 accepted still validates.
        """,
    },
    #{
      version: "2.4.0",
      note: """
        `provider/protocol.schema.json` 2.4.0 widens the bodies of `cad-app/unfold` for the sheet-flatmat provider (design-v8.7 §6 Sheet metal; M3.24a, bead `bhn-ni4ib.32`). `CadAppUnfoldInput.kFactor` is now optional: the K model is one of `kFactor`, `kTable` (rows of `rOverT` and `k`, at most 64) or `kStandard` (`din6935`), and the host refuses to send, and the provider refuses, a request with none or more than one. The input gains the optional `check`, a `CadAppUnfoldCheckInput`: the material's figures, the press brake's `tooling` and `maxForceKn`, `rollingDirectionDeg`, `ruleOverrides`, `disabledRules` and `sequence`, whose bend-order search needs `tooling`. `CadAppUnfoldOutput` gains the optional `kModel`, `readback` (what the provider read back from its own DXF with ezdxf, including the outline's box and net area against `flatSize` and `flatArea`) and `check` (flatmat's findings with their codes and places, the measured flanges of each bend, the bend plan with its order, collisions, unchecked bends and node count, and `notRun`, the rules that lacked an input). `CadAppUnfoldBend` gains the optional `id`. The host holds three more rules the schema can't: a `readback` agrees exactly when it has no problems, a `pass` has no `readback` that disagrees, and an `output` has the `check` its input asked for. The wire protocol version stays 1.\n
        Migration note: a request or result that 2.3.0 accepted still validates, except that a request with neither `kFactor` nor another K model is now valid by schema and refused by the host and the provider as `invalid-params`. A receiver drops the new properties it doesn't know. An absent `readback` or `check` is never read as agreement or as no findings: the host hands over an older provider's `pass` without a `readback` as `unknown`, and refuses an output without a requested `check`.
        """,
    },
    #{
      version: "2.3.0",
      note: """
        `provider/protocol.schema.json` 2.3.0 completes `cad-app/document-export`'s read-back tree (design-v8.7 §22, O26; M4.18a, bead `bhn-hdcaj.27`). `CadAppDocumentExportOutput` gains `meta`, a `CadAppDocumentMeta` of the document's version name and commit, its status, `CreatedBy` and `Comment`, as the readback reads them. The FreeCAD provider always reports it, and the core's expected tree has it, so a result without it doesn't match; it is optional so that a 2.2.0 result still validates. `CadAppDocumentProperties` gains the kinds' own properties, each omitted from any other kind: an App::Link's `LinkedObject`; the `Placement`, a 4×4 row-major `CadAppMatrix4` in the parent's frame, of an App::Link, an Assembly, an App::Part and a Part::Feature, so a solid moved inside its App::Part reads as moved; a Part::Feature's `ShapeType`, `Null` for one that holds no shape; and a solid's `Material`. `CadAppObjectLabel`'s maximum is 265 characters, the length of a 64-character subassembly id, a space and a 200-character title. Migration note: none: a request or result that 2.2.0 accepted still validates.
        """,
    },
    #{
      version: "2.2.0",
      note: """
        `provider/protocol.schema.json` 2.2.0 adds the `draw_sheet` operation of `kernel/inspect`, which kernel-build123d serves (design-v8.7 §10 Part sheets; M4.11, bead `bhn-hdcaj.11`). `KernelDrawSheetInput` names the part's `pn`, its `step` and a `features` file, each a `KernelFileRef` with its sha256, the part's `[drawing]` table (`project/drawing`'s `ProjectPartDrawing`), `benchhand.toml`'s `[drawing]` defaults (`ProjectProductDrawing`) and the `title_block` fields the version and the part give: `title`, `material`, an optional `finish`, the `revision` (the version name) and the `date`. `KernelDrawSheetOutput` carries its `kernel` and `values`, `KernelDrawSheetValues`: a drawn sheet's `sheet`, the painted list (`drawing/sheet`'s `DrawingSheet`), and `annotations`, the annotation model (`drawing/annotations`' `DrawingAnnotations`), or `KernelSheetRefused`, 1 to 1,000 `SheetFinding`s and no sheet. `KernelQueryInvalidOutput`'s `operation` gains `draw_sheet`, for an input file the provider can't use. kernel-cadquery answers the operation `unknown`. A new operation is a minor change. Migration note: none, because the operation is new.
        """,
    },
    #{
      version: "2.1.0",
      note: """
        `provider/protocol.schema.json` 2.1.0 adds the `cad-app/document-export` method, with `CadAppDocumentExportParams` and `CadAppDocumentExportResult`, the hook-base unions, and the bodies `CadAppDocumentExportInput` and `CadAppDocumentExportOutput` (design-v8.7 §22, O26, C-63; bead bhn-hdcaj.17). The id is `document-export`, not the design plan's `document.export`, because a `HookId` has no dot. The input is one version's scene: the `project` name, the `version` name and commit, and the `parts`, `subassemblies`, `occurrences` and `joints`, each with a maximum. The output is the document's object tree as a second FreeCAD job reads it back: its `label` and each object's `label`, `typeId`, `parent` and `properties`. The provider writes the document at `outDir/cad/<project>.FCStd`, and refuses with `unknown`, writing and deleting nothing, when that destination is already taken. The `project` name is one path segment used verbatim, as `store/location`'s project path is made of: it holds no `/` or control character and isn't `.` or `..`, so `lamp:rev-b` is valid. A new hook is a minor change (provider protocol, section 9), so the protocol version stays 1.\n
        Migration note: none: a request or result that 2.0.0 accepted still validates.\n
        `provider/protocol.schema.json` 2.1.0 adds the two hook methods of the topology handoff, `solver/mesh` and `solver/density`, with `SolverMeshParams`, `SolverMeshResult`, `SolverDensityParams` and `SolverDensityResult`, and the bodies they carry (design-v8.7 §6 Topology optimisation; M3.13, C-25, bead `bhn-ni4ib.14`). A new hook is a minor change. `solver/mesh`, served by `solver-calculix`, takes a `SolverMeshInput` (the STEP, `features.json`, an element size and order, and the groups to mark, each a `SolverGroupId`, a role of `held`, `loaded` or `keep`, and a feature) and answers a `SolverMeshOutput` with counts per group. It writes the mesh and a `SolverGroupMap`, the nodes and volume elements of each group, under `outDir`. `solver/density`, served by `topopt-scikit`, takes the core's own copy of both and a `SolverDensityInput` (the material, the load cases in terms of the map's groups, the keep groups, the volume fraction, the filter radius and an iteration limit of at most 200) and answers a `SolverDensityOutput`. A run that reaches the limit has `topopt.not_converged` and its field, and a refusal, `topopt.no_support` or `topopt.cases_unsupported`, has no run figures. A group or element id that the map doesn't hold is refused with `invalid-params`. `HookKind` is unchanged, since both methods are in the `solver` kind. Migration note: none, because the methods are new and no provider serves them yet.
        """,
    },
    #{
      version: "2.0.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `provider/protocol.schema.json` moves from 1.5.0 to 2.0.0.
        """,
    },
    #{
      version: "1.5.0",
      note: """
        `provider/protocol.schema.json` 1.5.0 gives the three `kernel` hooks their bodies (spec 016, FR-001 to FR-005, FR-034, FR-039, FR-058; bead bhn-bam64). `KernelBuildParams`, `KernelBuildResult`, `KernelExportParams`, `KernelExportResult`, `KernelInspectParams` and `KernelInspectResult` stay the hook-base unions, and `KernelBuildPart` and `KernelBuildPartResult` keep their fields: 1.2.1 is in a release tag, and closing them would be a major change during the rc series, the lead's ruling for `cad-app/unfold` (2026-12-16). Only new `$defs` are added, so the change is minor, and each is what a request carries in `input` or a result in `output`:\n
        - Every new string, array and map has a maximum. The shared `AbsPath` keeps its released definition, and `KernelAbsPath` is its bounded variant, at most 4,096 characters. A message or warning (`KernelText`) is 1 to 4,000 characters, a label 1 to 200, a tree key or occurrence (`KernelSlug`) at most 64, a code (`KernelCode`) at most 128, and a version label at most 16. A request holds at most 5,000 parts, 8,000 trees and 10,000 export destinations or interference pairs, after spec 006 FR-055's record budget. Each message stays inside the protocol's `maxMessageBytes`.
        - `KernelBuildInput` is a `oneOf` on `stage`. `KernelBuildPartsInput` (`parts`) holds the `KernelPartRequest` entries, 1 to 5,000, with `workers` from 1 to 64 and the optional pinned `font`. A `KernelPartRequest` names its `pn`, `model`, `kernel` (`cadquery` or `build123d`), its `outputs` (`step`, `glb`, the optional `manufactureStep`, the `record`, the part's `PartBuildRecord`, and the optional `features`, the part's `store/features` document, which the provider lists under the role `features`), the optional `name`, `modelFrame` and `manufacture`, and `expectedSolids`, an integer of 1 or more with no ceiling. `KernelBuildAssembleInput` (`assemble`) holds the `trees`, the `geometry` (`PartGeometry`, each part's STEP and GLB as a `KernelFileRef` with its sha256, and its `source`, `built` or `reused`) and one set of output paths per tree (FR-058). An `ExportTree` holds a product and a scene `ExportTreeNode`, the data model's `TreeNode`: a `key`, `label`, `hidden` and `children`, each child an `ExportTreeChild`, another node or an `ExportTreeLeaf` (`occurrence`, `pn` and `placement`). A tree has two bounds, stated in the schema description and as `x-max-depth` and `x-max-nodes`: its children nest at most 288 deep below the root, and it holds at most 20,000 nodes and leaves. JSON Schema can't count either across a recursive tree, so the schema holds each node to 20,000 children, and the host and the provider refuse a tree past either bound. The generated Python model stops at pydantic-core's recursion limit, about 250 levels in a full request, so a reader validates a deep tree as a raw message with `benchhand_contracts.violations`, which accepts a tree at both bounds.
        - Every output path is a destination the host made before dispatch, under `outDir`, by part or model and role (FR-066, FR-069): a part's `outDir/parts/<pn>/`, a model's `outDir/models/<model>/`, an export's `outDir/exports/`, and a section's `svg`.
        - `KernelBuildOutput` is a `oneOf` on `stage`. Each carries `kernel`, a `KernelIdentity`: the kernel's name and version only. The pinned distributions come from the host's resolved environment inputs, never from the reply (FR-005, FR-072), and a reply that names `pins` is refused. `KernelBuildPartsOutput` lists one `KernelPartResult` per requested part. A `fail` requires its `error`, with a `code` such as `kernel.glb_disagrees` or `kernel.worker_died` and never `kernel.agreement_unknown`, its `message` and its optional `file` and `line`, and refuses a `record`. A `pass` requires its `record`, relative to `outDir`, refuses an `error`, and may list `findings`: an agreement that abstained is a `pass` with a `kernel.agreement_unknown` finding (FR-003, FR-024). `KernelBuildAssembleOutput` lists each tree's files.
        - `KernelExportInput` requires the `geometry` of the version the host resolved, a sealed version or a staged build, and names no version: the provider never resolves one, and the selector stays on `model.export`. It also requires the `parts` with their colour and material, the `formats` and the `outputs`, one destination per part and format. `KernelExportOutput` lists the `files` and the mesh `checks` (FR-033). The server moves the verified files to `.benchhand/exports/<version>/` (FR-065).
        - `KernelInspectInput` is a `oneOf` on `operation`: `measure`, `section`, `mass_props`, `interference`, `inspect`, `wall_thickness`, `joint_sweep`, `step_query` and `diff`. Each but `step_query` and `diff` requires the `geometry` of the version the host resolved, and none names a version. `step_query` requires `step`, a `KernelFileRef` with its sha256, and `select`, one `KernelStepSelect`: `faces`, `bounds`, or `distance` between two endpoints, each a face index or a point (FR-035, FR-070). `diff` requires the versions `a` and `b`, the budget in force `budget_s`, above 0 and at most 480, and the `pairs` the host's fast path couldn't decide, each a `KernelDiffPair` of `pn` and the `PartGeometry` of each version that has the part (FR-040, FR-065). `KernelInspectOutput` has one output per operation, each with its `kernel` and its measured values, the `diff` one with a `model/diff` `VersionDiffResult`, and `KernelQueryInvalidOutput`, one finding for a refused inspection: `kernel.query_invalid`, `kernel.input_missing`, `kernel.input_unreadable`, `kernel.input_too_large` or `kernel.geometry_mismatch`. No output holds a verdict (FR-034).\n
        `KernelPartDiagnostics` holds what a part's result says of itself, `pn`, `status`, `seconds`, `error` and `warnings`, and `KernelPartResult` adds its `record` to it, so its fields and rules are those it had. `KernelModelName` is a definition of its own, no longer `x-inline`, so `kernel/build-jobs` references it; every place that named it still accepts the same names. The wire protocol version stays 1. Migration note: none in the schema: a request or result that 1.4.0 accepted still validates against the unions. No provider implements the kernel hooks yet, and the host doesn't check their bodies yet, so nothing has to move.
        """,
    },
    #{
      version: "1.4.0",
      note: """
        `provider/protocol.schema.json` 1.4.0 gives `InitializeResult` the optional `runtime`, a `$ref` to `common/runtime`'s `RuntimeReport` (spec 010, FR-029 and the runtime report of spec 015, FR-033; lead ruling D2; bead bhn-mol-psm3.12). It is the runtime report of the provider's process, such as FreeCAD's version and each addon's commit, sent once per process, beside the top-level `needs`. The provider reports it and the host doesn't verify it. The host keeps it for that process on `ProviderUse`, and spec 011's provenance step copies it into the stamp's provider entry. The field is optional, so the change is additive and raises the minor version, and the wire protocol version stays 1: a receiver of protocol 1 ignores the unknown `runtime` ([provider protocol, section 9](../../../provider-protocol.md#9-compatibility)).\n
        Migration note: a provider may add `runtime`. A provider that sends none is stamped with no `runtime`, as before.
        """,
    },
    #{
      version: "1.3.0",
      note: """
        `provider/protocol.schema.json` 1.3.0 gives `cad-app/unfold` its bodies, for flatmat as the unfold engine (CAD-libraries D-44 as amended 2026-12-16, bhn-9tzlm). The new `CadAppUnfoldInput` is what a request carries in `input`: the part's folded `step`, a `kFactor` from 0 to 1, the `dxf` path and an optional `flatStep` path. The new `CadAppUnfoldOutput` is what a result carries in `output`: the measured `thickness`, the `flatSize` (`CadAppUnfoldFlatSize`, `x` and `y`), the `flatArea`, the `bends` (`CadAppUnfoldBend`, one bend table row each) and the `warnings` (`CadAppUnfoldWarning`, flatmat's code and message). Every number in the output is rounded to 6 decimal places. `CadAppUnfoldParams` and `CadAppUnfoldResult` stay the hook-base unions: 1.2.1 is in a release tag, and closing them would be a major change during the rc series (lead ruling 2026-12-16). Only new `$defs` are added, so the change is minor. The host's `cad-app/unfold` check (`benchhand_core.providers.unfold`) judges `input` and `output` against the new definitions. Before it sends a request, it also refuses a `dxf` or `flatStep` that isn't a plain path beneath `outDir`, by the rule artifacts are held to. It holds three rules that join `coverage` with `output` and the artifacts, which a schema of `output` alone can't. A `pass` has an `output`. A `pass` has no warnings. A `pass` lists a verified artifact at the input's `dxf` with role `dxf`, and at its `flatStep`, when given, with role `flat-step`.\n
        Migration note: none in the schema: a request or result that 1.2.1 accepted still validates against the unions. The host now refuses a `cad-app/unfold` call whose `input` or `output` breaks the new definitions. No provider implements the hook, so nothing has to move.
        """,
    },
    #{
      version: "1.2.1",
      note: """
        The record folder rename from `hw/` to `design/` (spec 003, FR-001) changed the descriptions, summaries and `@@example` values that named `hw/`, in every other contract that did. Each of these files raised its patch version once: `common/finding`, `env/setup`, `envelope/envelope`, `flow/activation`, `flow/migration`, `flow/view`, `provider/protocol`, `tool/audit`, `tool/provenance`, and under `record/` the `assembly`, `bom-row`, `bundle-manifest`, `decision`, `drawing`, `evidence-assessment`, `interfaces`, `manufacturing-capabilities`, `manufacturing-check-result`, `manufacturing-evidence`, `manufacturing-findings`, `manufacturing-guideline`, `manufacturing-materials`, `manufacturing-selection`, `part`, `policy`, `product`, `requirements`, `trial` and `verification-row` contracts. No accepted instance changed. The generated Python models take their class names from the summaries, so `BenchhandProductRecordHwProductYaml` is now `BenchhandProductRecordDesignProductYaml`, and the same holds for every record document model. An example that shows a prototype value keeps `hw/`. These are a sealed bundle or a producer bundle in a prototype project (`decision`, `evidence-assessment` and `manufacturing-findings`), and the descriptions that name a legacy `hw/` path (`bundle-manifest`, `manufacturing-findings` and `trial`). A sealed path in a description moved to `.benchhand/sealed/` (`evidence-assessment`, `manufacturing-check-result` and `envelope`). Migration note: none for instances. Code that imports a generated record model by its class name takes the new name.
        """,
    },
    #{
      version: "1.2.0",
      note: """
        `provider/protocol.schema.json` 1.2.0 makes these changes for spec 010 (FR-029, FR-051, FR-052):\n
        - `InitializeResult.provider` gains the optional `codeDigest`, a `Sha256`. It is the provider's code digest, computed once per provider process. The provider reports it, and the host doesn't verify it. Spec 010's research, R14, says what it hashes.
        - The new scalar `CliCommandName`, `^[a-z][a-z0-9-]*$`, is a `cli` entry's name. The manifest's `cli[].name` has the same pattern.
        - `CliRunParams` changes from a union over `HookParamsBase` to a model. It keeps `projectRoot` and `outDir`. Its `input` is a closed `CliRunInput`: `command` is a `CliCommandName`, and `args` is a list of strings that may be empty. `CliRunResult` stays `HookResultBase`.\n
        The `CliRunParams` change is a narrowing. The breaking-change check against `main` reports `required-added`, `type-narrowed` and `schema-closed` on it. Before the first release a narrowing keeps its version (the first rule of this section), so the schema raises only its minor version. With no release tag reachable the check skips. The params that 1.1.1 accepted for `cli/run`, such as `HookParamsBase`'s example `input: {"parts": ["LMP-0003"]}`, are refused now.\n
        The wire protocol version stays 1. No implemented `cli/run` peer exists to migrate, and a receiver of protocol 1 ignores the unknown `codeDigest` ([provider protocol, section 9](../../../provider-protocol.md#9-compatibility)).\n
        Migration note:\n
        - A host sends `cli/run` params whose `input` holds exactly `command` and `args`. Both are required, and `args` may be empty.
        - A provider may add `codeDigest`. A provider that implements `cli/run` reads `input.command` and `input.args`.
        - In `benchhand_contracts.models.provider.protocol_schema`, `CliRunParams` was a `RootModel` over `HookParamsBase`, read through `.root`. It is now a model with `project_root`, `out_dir` and `input`, a `CliRunInput`. No code in this repository used the old model.
        - The generated model admits `codeDigest: null`, which the schema refuses. A reader validates the raw message with `benchhand_contracts.violations` at the boundary.
        """,
    },
    #{
      version: "1.1.1",
      note: """
        `provider/protocol.schema.json` 1.1.1 adds a `not` to `Sha256` that refuses a control character. Python's `re.search`, which the stock `jsonschema` library uses for `pattern`, lets the pattern's `$` match before a final newline, so a stock validator accepted a digest with a trailing newline. Ajv, the generated models and `benchhand_contracts.validate` refused it already. The change refuses no instance that they accepted, so it raises the patch version. Migration note: none.
        """,
    },
    #{
      version: "1.1.0",
      note: """
        `provider/protocol.schema.json` 1.1.0 added the `cad-app/unfold` method, with `CadAppUnfoldParams` and `CadAppUnfoldResult` (CAD-libraries decision D-44). A new hook is a minor change (provider protocol, section 9), so the protocol version stays 1.
        """,
    }
  ]
)
namespace Provider.Protocol;

/** Message shapes of the benchhand provider protocol. Prose rules: docs/contract/provider-protocol.md. */
@summary("benchhand provider protocol")
@id("${ID_PREFIX}provider/protocol.schema.json")
@oneOf
@extension("x-version", "2.41.0")
@extension("x-protocol-version", 1)
union Protocol {
  Request,
  Notification,
  SuccessResponse,
  ErrorResponse,
}

@@example(
  Protocol,
  #{
    jsonrpc: "2.0",
    id: 1,
    method: "initialize",
    params: #{
      protocolVersion: 1,
      minProtocolVersion: 1,
      host: #{ name: "benchhand", version: "0.1.0" },
      capabilities: #{
        hooks: #["kernel"],
        features: #["progress", "artifacts", "cancel"],
      },
      limits: #{ maxMessageBytes: 16777216, maxInFlight: 16 },
      projectRoot: "/work/lamp",
    },
  }
);

@@example(
  Protocol,
  #{
    jsonrpc: "2.0",
    method: "$/progress",
    params: #{ id: 2, fraction: 0.5, message: "LMP-0003 built" },
  }
);

@@example(
  Protocol,
  #{
    jsonrpc: "2.0",
    id: 3,
    error: #{
      code: -32007,
      message: "FreeCAD 1.0.2 is not a supported version",
      data: #{
        code: "external-missing",
        fix: "Run `benchhand setup` to install FreeCAD 1.1.4.",
      },
    },
  }
);
