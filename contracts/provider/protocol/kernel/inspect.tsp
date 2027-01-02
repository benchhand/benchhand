// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// kernel/inspect: each operation's `input` and `output`. Part of provider/protocol: protocol.tsp imports it, in order.

import "@typespec/json-schema";
import "../../../model/diff.tsp";
import "../../../drawing/annotations.tsp";
import "../../../drawing/sheet.tsp";
import "../../../project/drawing.tsp";
import "../../../project/shared.tsp";
import "../../../store/features.tsp";

using TypeSpec.JsonSchema;

namespace Provider.Protocol;

/** What a `kernel/inspect` request carries in `input`: one operation. Each takes the geometry of the version the host resolved, and never a version selector; step_query takes one STEP file and its sha256 instead, and diff each undecided part's two geometries and the budget in force (FR-034 to FR-040, FR-065) */
@oneOf
union KernelInspectInput {
  KernelMeasureInput,
  KernelSectionInput,
  KernelMassPropsInput,
  KernelInterferenceInput,
  KernelInspectPartsInput,
  KernelWallThicknessInput,
  KernelJointSweepInput,
  KernelStepQueryInput,
  KernelDiffInput,
  KernelDrawSheetInput,
  KernelMountDistanceInput,
  KernelToolReachInput,
  KernelSupportMapInput,
}

/** The geometry of the version the host resolved (FR-037, FR-065). No inspection names a version: the provider never resolves one */
alias KernelVersionGeometry = {
  @minItems(1)
  @maxItems(5000)
  geometry: PartGeometry[];
};

/** At most 5,000 part numbers */
@extension("x-inline", true)
@maxItems(5000)
model KernelPartNumbers is KernelPartNumber[];

/** What a measure starts or ends at: a part, a face of a part by its B-rep index, or a point */
@oneOf
union KernelMeasureRef {
  KernelPartRef,
  KernelFaceRef,
  KernelPointRef,
}

model KernelPartRef {
  pn: KernelPartNumber;
}

model KernelFaceRef {
  pn: KernelPartNumber;

  @minValue(0)
  face: integer;
}

/** A point, in mm */
model KernelPointRef {
  @minItems(3)
  @maxItems(3)
  point: float64[];
}

model KernelMeasureInput {
  operation: "measure";
  ...KernelVersionGeometry;
  from: KernelMeasureRef;
  to: KernelMeasureRef;
}

model KernelSectionInput {
  operation: "section";
  ...KernelVersionGeometry;
  plane: {
    @minItems(3)
    @maxItems(3)
    origin: float64[];

    @minItems(3)
    @maxItems(3)
    normal: float64[];
  };
  parts?: KernelPartNumbers;

  /** Where the provider writes the section drawing, made by the host under `outDir` before dispatch (FR-069). Without it, no drawing is made */
  svg?: KernelAbsPath;
}

model KernelMassPropsInput {
  operation: "mass_props";
  ...KernelVersionGeometry;
  parts?: KernelPartNumbers;

  /** Each part's density from its record's material; a part without one gets no mass */
  @maxItems(5000)
  densities?: {
    pn: KernelPartNumber;

    @minValueExclusive(0)
    gPerCm3: float64;
  }[];

  /** When true, each part with a density also gets its inertia tensor, `inertia_g_mm2`, for a dynamics scene (provider protocol 2.18.0). Absent or false, no part gets one */
  inertia?: boolean;
}

/** One placed occurrence to check for interference: an ExportTreeLeaf, whose occurrence is an instance path, as the pairs of the request and of its result name it. A subassembly placed twice gives each of its occurrences its own path, so no two occurrences of a request share a name (design-v8 §2, instance paths) */
model KernelInterferenceOccurrence {
  occurrence: KernelInstancePath;
  pn: KernelPartNumber;

  /** A 4×4 row-major matrix, in mm */
  @minItems(16)
  @maxItems(16)
  placement: float64[];
}

model KernelInterferenceInput {
  operation: "interference";
  ...KernelVersionGeometry;

  /** The placed occurrences to check */
  @minItems(2)
  @maxItems(5000)
  occurrences: KernelInterferenceOccurrence[];

  /** The pairs to check, by occurrence; absent checks every pair */
  @maxItems(10000)
  pairs?: {
    a: KernelInstancePath;
    b: KernelInstancePath;

    /** The press fits that name the pair and state their limits but no region, each with the features its two ends meet at (provider protocol 2.31.0; bead `bhn-5ecrd`). The kernel reads each component of the pair's overlap against each of them, as `KernelSurfaceReading`. Absent, none */
    @maxItems(64)
    fits?: KernelInterferenceFit[];
  }[];

  /** A features.json (store/features FeaturesDocument) that holds the entry of each part a pair's `fits` name, with its sha256. Absent, no fit's features resolve */
  features?: KernelFileRef;
}

/** A press fit of a pair, by its interface's id: the occurrence that holds the hole, `a` or `b` of the pair, and the features of the hole's part and of the shaft's part that the fit's ends name */
model KernelInterferenceFit {
  /** The interface's id, as the record has it */
  id: KernelLabel;

  ...KernelFitFeatures;
}

/** The two mating surfaces of a press fit: `hole`, the instance path of the occurrence that holds the bore, its feature `hole_feature`, and the feature `shaft_feature` of the other occurrence of the pair. The bore's faces must be coaxial cylinders of one radius, facing their axis, and its patches of region `lead_in` coaxial cones that face the axis, hold no apex, lie wholly outside that radius and share an edge with the bore or with such a lead-in (protocol 2.32.0), else the fit is unresolved; each is read as it is trimmed */
model KernelFitFeatures {
  hole: KernelInstancePath;
  hole_feature: Store.Features.FeatureSlug;
  shaft_feature: Store.Features.FeatureSlug;

  /** The smallest and the largest hole diameter the fit's limits give, in mm (protocol 2.33.0). A `ribbed_bore`'s measured tip diameter, twice R_tip, must lie within them, to 1e-6 mm, or the fit is unresolved; so is a `ribbed_bore` fit sent without them. A `bore` isn't held to them */
  hole_diameter_mm?: KernelDiameterRange;
}

/** A range of diameters in mm, from `min` to `max` */
model KernelDiameterRange {
  @minValueExclusive(0)
  min: float64;

  @minValueExclusive(0)
  max: float64;
}

/** Whether the kernel resolved a press fit of a pair to its bore and its shaft's faces: `resolved` false with the `reason` when it didn't, and then no component has a reading of it */
model KernelSurfaceFit {
  id: KernelLabel;
  resolved: boolean;
  reason?: KernelText;

  /** For a resolved fit whose hole feature is a `ribbed_bore` (protocol 2.33.0): its rib count, which its rib set's groups were held to, and its measured tip and seat diameters, twice R_tip and R_seat, in mm */
  ribbed?: KernelRibbedBore;
}

/** A resolved `ribbed_bore`: its ribs, and its tip and seat diameters in mm */
model KernelRibbedBore {
  @minValue(1)
  @maxValue(1024)
  ribs: integer;

  @minValueExclusive(0)
  tip_diameter_mm: float64;

  @minValueExclusive(0)
  seat_diameter_mm: float64;
}

/** How one overlap component reads against a resolved press fit. `located` is true only when the component has a face from the bore, its lead-ins among them, and one from the shaft's named feature, as trimmed; no face from another face of the shaft's occurrence; every other face a plane, a cylinder about the bore's axis, or a cone of the shaft's occurrence about that axis that holds no apex (protocol 2.32.0), that never faces the axis over the whole face; each such face of the hole's occurrence that lies along the axis in the plane of one of the bore's edges; and all of it outside the bore's radius. Each point of it then lies out from the bore along its radius with nothing between. `depth_mm`, given when it is located, is an upper bound on its radial penetration: the most it reaches beyond the bore's radius */
model KernelSurfaceReading {
  id: KernelLabel;
  located: boolean;

  @minValue(0)
  depth_mm?: float64;

  /** For a located component of a `ribbed_bore` fit (protocol 2.33.0): the ribs whose tips it has a face from, each by its index from 0, in the order of the lowest B-rep index of each rib's faces */
  @maxItems(1024)
  @uniqueItems
  ribs?: KernelRibIndex[];
}

/** A rib of a `ribbed_bore`, by its index from 0 */
@minValue(0)
@maxValue(1023)
scalar KernelRibIndex extends integer;

model KernelInspectPartsInput {
  operation: "inspect";
  ...KernelVersionGeometry;
  parts?: KernelPartNumbers;

  /** Whether to run OCCT's strict Boolean argument check on each part. `false` skips it: each part's `strict_boolean` is `not_run`, and the coverage reason says the request didn't ask for it. A caller that reads only the bounds, such as the FDM process checks and the plate layout, sends `false`, since the check can take many minutes on a part with a modelled thread. Absent, it is `true` */
  strict_boolean?: boolean;
}

/** The sampled wall thickness of each part, measured over its STEP: points sampled on each face, a ray cast inward along the normal, and the distance to the first opposite face. The sampling is fixed, so the same STEP gives the same values; a request carries no sampling parameters besides the orientation the horizontal skins are listed in */
model KernelWallThicknessInput {
  operation: "wall_thickness";
  ...KernelVersionGeometry;
  parts?: KernelPartNumbers;

  /** The print orientation, a part's `[hints.fdm]` orientation: each part is turned by it about the origin before its horizontal skins are listed, so a face is horizontal when its normal is along z in the turned part. Absent, the parts are as modelled. The wall sample is of the part as modelled. A rotation about an axis of no length is refused with `kernel.query_invalid` */
  rotation?: Project.Shared.ProjectRotation;

  /** A features.json (store/features FeaturesDocument) that holds each requested part's entry, with its sha256 (protocol 2.33.0). Each `ribbed_bore` of a part's entry whose rib set resolves on its STEP sets its rays apart, as `KernelWallRibs`. Absent, no ray is set apart */
  features?: KernelFileRef;
}

/** Where a part's FDM supports would go, in each orientation the request names (design-v8.8 §14 M6.5): the faces past `overhang_max_deg` that need support and, by rays cast from them along -z, the faces those supports land on. The provider resolves each `protect` feature id to the faces of the part's STEP that hold its witness points in `features`, as `draw_sheet` does, and decides those faces exactly or names them unclassified. It measures and never judges: which face may take support is the host's */
model KernelSupportMapInput {
  operation: "support_map";
  ...KernelVersionGeometry;
  parts?: KernelPartNumbers;

  /** A features.json (store/features FeaturesDocument) that holds each requested part's entry, with its sha256 */
  features: KernelFileRef;

  /** The feature ids whose faces the map decides exactly, each once: a part's `[hints.fdm]` protect */
  @minItems(1)
  @maxItems(64)
  @uniqueItems
  protect: Store.Features.FeatureSlug[];

  /** The orientations to map, each a part's print orientation, at most 16: the result has one map for each, in this order. A rotation about an axis of no length is refused with `kernel.query_invalid` before any part is read */
  @minItems(1)
  @maxItems(16)
  orientations: KernelSupportOrientation[];

  /** The steepest overhang that prints without support, in degrees from vertical, over 0 and under 90: a face whose outward normal points down by more than this from horizontal needs support */
  @minValueExclusive(0)
  @maxValueExclusive(90)
  overhang_max_deg: float64;
}

/** How a part lies on the bed: as modelled, or turned about the origin by a rotation */
union KernelSupportOrientation {
  "as-modelled",
  Project.Shared.ProjectRotation,
}

/** The motion sweep of a scene's joints (design-v8.7 §6 Motion sweeps, §14 M3.11): each revolute or prismatic joint moves through its `range` on its own, one side of `nominal` at a time, with every other joint at `nominal`. The kernel poses the scene from the joint table, runs the exact interference of the moving occurrences against the rest at a pose every 1° or 1 mm, and bounds the poses between two samples by the exact distance and how far the moving occurrences can travel, halving a step it can't certify down to 1/64 of it. It gives one result per side of each joint, and one `not_applicable` for each fixed joint. The provider reads no project file: the joints and interfaces are the host's, from the version's snapshot (FR-037) */
model KernelJointSweepInput {
  operation: "joint_sweep";
  ...KernelVersionGeometry;

  /** The scene's occurrences at every joint's `nominal`, placed in the world frame as an interference request has them */
  @minItems(2)
  @maxItems(5000)
  occurrences: KernelInterferenceOccurrence[];

  /** The joint table, by joint id: every joint of the scene, a fixed one included, because a fixed joint's child rides on its parent */
  @minItems(1)
  @maxItems(5000)
  joints: KernelSweepJoint[];

  /** The fit and contact interfaces of the scene, each as the pair of occurrences it names: one entry for each pair of instance paths an interface stands for. An interface's region is a box in the frame of its end's occurrence */
  @maxItems(10000)
  fits?: KernelSweepFit[];

  /** A features.json (store/features FeaturesDocument) that holds the entry of each part a fit's `surfaces` name, with its sha256. Absent, no fit's surfaces resolve */
  features?: KernelFileRef;

  /** The joints to sweep, by id, each a joint of `joints` and each once (provider protocol 2.38.0; bead `bhn-2nzqh`). The kernel still poses the scene from the whole joint table, and gives the subjects of these joints alone, in `joints`' order. A provider lists the feature `sweep-reuse` to be sent it. Absent, every joint */
  @minItems(1)
  @maxItems(5000)
  @uniqueItems
  sweep?: KernelSlug[];
}

/** One joint of the scene, as the record has it (design-v8.7 §2): its `parent` and `child` are instance paths of occurrences, its `axis` and `origin` are in the parent's frame, `nominal` is the pose the scene is built in and `range` the travel, [min, max], with `nominal` inside it. A revolute joint's values are degrees and a prismatic one's mm */
model KernelSweepJoint {
  joint: KernelSlug;
  type: KernelSweepJointType;
  parent: KernelInstancePath;
  child: KernelInstancePath;

  @minItems(3)
  @maxItems(3)
  axis: float64[];

  @minItems(3)
  @maxItems(3)
  origin: float64[];

  nominal: float64;

  @minItems(2)
  @maxItems(2)
  range: float64[];
}

/** A joint's kind: revolute, prismatic or fixed */
union KernelSweepJointType {
  "revolute",
  "prismatic",
  "fixed",
}

/** A `fit` or `contact` interface between the occurrences `a` and `b`. Where its regions all contain a joint's `origin`, the pair touches at every pose by design, as a pin does in its bushing, and only those regions are left out of that joint's clearance bound. A region is a box in the frame of its end's occurrence, in mm; an interface without one leaves nothing out */
model KernelSweepFit {
  /** The interface's id, as the record has it */
  id: KernelLabel;

  kind: KernelSweepFitKind;
  a: KernelInstancePath;
  b: KernelInstancePath;
  a_region?: KernelBounds;
  b_region?: KernelBounds;

  /** A press fit that states its limits and no region: its mating surfaces, and the most a component may reach beyond the bore's radius, half the largest shaft less the smallest hole (provider protocol 2.31.0). At each sample a component that lies on them within it is intended, as `interference` reads it (`KernelSurfaceReading`); it bounds no interval between samples */
  surfaces?: KernelSweepSurfaces;
}

/** A press fit's mating surfaces in a sweep, with the most penetration it explains, in mm */
model KernelSweepSurfaces {
  ...KernelFitFeatures;

  @minValueExclusive(0)
  max_depth_mm: float64;
}

/** An interface's kind that can touch by design: fit or contact */
union KernelSweepFitKind {
  "fit",
  "contact",
}

/** The reach of the tools of assembly steps (design-v8.8 §14 M6.7): for each tool access, the kernel places the tool's envelope in the operated part's model frame at the engaged pose and backs it out along `approach` by `reach_mm`, against the occurrences in place at the step's state, the operated part and what moves with it among them past the engagement tolerance: within 1/64 mm of the engaged pose, or the whole reach when it is shorter, the envelope may meet the occurrences of its `unit`, but no deeper than that band, so the pose at its far end must overlap none of them. A provider lists the feature `reach-engagement` to be sent this request (schema 2.26.0). It takes the envelope's exact overlap with each obstacle at the engaged pose and every 1 mm from it, the end itself last, and bounds the poses between two samples by the exact distance, halving a step it can't certify down to 1/64 mm, as `joint_sweep` does (M3.11). Reaches whose obstacles are the same occurrences share one obstacle set, and the request's samples together stay within its budget. The provider reads no project file: the steps, their states and the tools are the host's, from the version's snapshot (FR-037) */
model KernelToolReachInput {
  operation: "tool_reach";
  ...KernelVersionGeometry;

  /** The scene's occurrences, each placed in the world frame at its engaged pose, as an interference request has them: every occurrence a reach names */
  @minItems(1)
  @maxItems(5000)
  occurrences: KernelInterferenceOccurrence[];

  /** The tool accesses to check, each in the state of its step */
  @minItems(1)
  @maxItems(2000)
  reaches: KernelReach[];

  /** The most poses the kernel samples over the whole request, the halved ones included. The reach the budget runs out on, and every reach after it, is `unknown` with `reach.budget_exceeded`. Absent, it is 20,000 */
  @minValue(1)
  @maxValue(20000)
  budget?: integer;
}

/** One tool access of a step, in the step's state. `base` is the operated part: the step's `part`, or for a step that installs a sub-build's unit the unit's base, the part its bench step names. The envelope is in `base`'s model frame at the engaged pose, and only `base`'s placement moves it into the world frame. `unit` is what moves with `base`: `base` alone for a part, every occurrence of the unit for a unit. Every occurrence of `in_place` and of `unit` is an obstacle, except that over the first 1/64 mm of travel from the engaged pose, the engagement tolerance, or over the whole reach when it is shorter, an occurrence of `unit` is one only where the envelope holds it deeper than that band: the envelope engages the operated part there, the pose at the band's far end, the reach's non-engaged start for a short reach, that overlaps the part or its unit is a `reach.collision` with it, and so is any pose past it that meets them */
model KernelReach {
  /** The host's id of the tool access, such as its step's id and the entry's index, which the result repeats */
  id: KernelLabel;

  base: KernelInstancePath;

  /** The occurrences that move with `base`, `base` among them: obstacles past the engagement tolerance */
  @minItems(1)
  @maxItems(5000)
  unit: KernelInstancePath[];

  /** The occurrences in place at the step's state */
  @maxItems(5000)
  in_place: KernelInstancePath[];

  /** The occurrence whose model frame `approach` is in: the step's `into` */
  receiving: KernelInstancePath;

  /** The direction the tool travels along to the engaged pose, in `receiving`'s model frame, of any length but 0 */
  @minItems(3)
  @maxItems(3)
  approach: float64[];

  /** How far the envelope is backed out along `approach` from the engaged pose, in mm: the tool access's `reach` */
  @minValueExclusive(0)
  @maxValue(10000)
  reach_mm: float64;

  envelope: KernelReachEnvelope;

  /** `true` for a part's own insertion path (provider protocol 2.36.0): the envelope is the geometry of an occurrence of `unit`, and the whole unit travels with it, so no occurrence of `unit` is an obstacle at any pose and the engagement tolerance doesn't apply to it. The obstacles are `in_place` less `unit`, and `receiving`, the receiver the part ends engaged in, is one of them when the host lists it in `in_place`. The receiver takes the engagement tolerance instead: over the first 1/64 mm of travel the envelope may meet it, and the pose at the band's far end must show no overlap with it that a fit of `fits` doesn't explain. An overlap with the receiver at the installed pose that no fit explains can't be told from a wall the part is pressed through, so the receiver is then left unbounded over the whole travel, `reach.clearance_unbounded`, never clear. A provider lists the feature `reach-insertion` to be sent a reach that sets it. Absent, `false` */
  unit_travels?: boolean;

  /** The intended engagement regions of a part's own insertion path (provider protocol 2.36.0): the step's `fit` or `contact` interface, once for each pair of instance paths it names, `a` or `b` the reach's `base` and the other an obstacle. At each sample an overlap component of that pair inside every region the fit states is intended, one on a region's boundary and outside none is ambiguous and leaves the reach `unknown` with `reach.clearance_unbounded`, and any other is a `reach.collision`; between samples the pair is certified on what is left of each region's occurrence once the region's interior is cut, as `joint_sweep` reads a fit region. A fit that states no region explains nothing. Only a reach that sets `unit_travels` may carry them */
  @maxItems(16)
  fits?: KernelReachFit[];
}

/** A fit or contact interface of a part's own insertion path: its id as the record has it, its two ends' instance paths and the region each end states, a box in that end's occurrence's frame, in mm */
model KernelReachFit {
  id: KernelLabel;
  a: KernelInstancePath;
  b: KernelInstancePath;
  a_region?: KernelBounds;
  b_region?: KernelBounds;
}

/** The tool's envelope: a project part's built geometry, by its part number among the request's `geometry` (the tool access's `envelope_part`), or a sourced STEP file with its sha256 (its `envelope`). It holds at least one solid */
@oneOf
union KernelReachEnvelope {
  KernelPartRef,
  KernelReachEnvelopeFile,
}

/** An envelope from a sourced STEP file, read from its verified bytes as a part's STEP is */
model KernelReachEnvelopeFile {
  step: KernelFileRef;
}

/** The mount distance of a scene's fixed joints (design-v8.7 §2 Assembly operations, §14 M4.22a; O28): for each declared mount, the exact distance from the mount point to the boundary of the parent's solid and to the boundary of the child's, each placed as the request places it. The boundary is the solid's faces, so a point inside a solid isn't on it. The kernel measures and never judges: whether the point lies on both within 0.01 mm is the host's. The provider reads no project file: the occurrences and mounts are the host's, from the version's snapshot (FR-037) */
model KernelMountDistanceInput {
  operation: "mount_distance";
  ...KernelVersionGeometry;

  /** The scene's occurrences, placed in the world frame as an interference request has them */
  @minItems(2)
  @maxItems(5000)
  occurrences: KernelInterferenceOccurrence[];

  /** The mounts to measure, one for each fixed joint that declares one, in the request's order; each joint at most once */
  @minItems(1)
  @maxItems(5000)
  mounts: KernelMountPoint[];
}

/** One mount: the joint that declares it, the occurrences of its two sides, and its point in the frame of the parent's placement, in mm */
model KernelMountPoint {
  joint: KernelSlug;
  parent: KernelInstancePath;
  child: KernelInstancePath;

  @minItems(3)
  @maxItems(3)
  point: float64[];
}

/** A read-only query of a STEP file outside the record (FR-035). Its path passed spec 011's allowed-root and regular-file checks (011 FR-065), and the provider reads it once and checks its sha256 (FR-070). A query the provider can't answer, such as a face index the file doesn't hold, gives one kernel.query_invalid */
model KernelStepQueryInput {
  operation: "step_query";
  step: KernelFileRef;
  select: KernelStepSelect;
}

/** What a STEP query asks for: the count of the file's faces, its bounds, the distance between two endpoints, a listing of its faces (`face_list`), or a `[features]` table written for faces chosen from that listing (`features`) */
@oneOf
union KernelStepSelect {
  KernelStepFaces,
  KernelStepBounds,
  KernelStepDistance,
  KernelStepFaceList,
  KernelStepFeatures,
}

model KernelStepFaces {
  kind: "faces";
}

model KernelStepBounds {
  kind: "bounds";
}

model KernelStepDistance {
  kind: "distance";
  from: KernelStepEndpoint;
  to: KernelStepEndpoint;
}

/** A distance's endpoint: a B-rep face of the file by its index, or a point */
@oneOf
union KernelStepEndpoint {
  KernelStepFace,
  KernelPointRef,
}

model KernelStepFace {
  @minValue(0)
  face: integer;
}

/** A B-rep face of the file by its index, counted from 0 as `distance` counts them and as the kernel's checks of a part.toml `[features]` table count the faces of the shape its STEP reads back as */
@minValue(0)
scalar KernelStepFaceIndex extends integer;

/** Lists the faces of the file in B-rep order, `limit` of them from index `first`, so a file of more faces than a reply holds is read in pages. `first` is 0 and `limit` 100 when absent. The authoring aid of a `[features]` table (design note bhn-7m48k section 1): each row gives what an author needs to pick a face, and a witness the kernel has checked lies on that face alone, with its outward normal, so that citing it in a table validates. The faces are those of the shape a build of the file as an imported part checks its table against: the file's one top-level shape as it reads back once written as STEP. A file that build refuses, one of two top-level shapes say, is refused with `kernel.query_invalid` and the build's reason, and lists no face. A `first` past the last face gives no row */
model KernelStepFaceList {
  kind: "face_list";

  @minValue(0)
  @maxValue(10000000)
  first?: integer;

  @minValue(1)
  @maxValue(500)
  limit?: integer;
}

/** Writes the part.toml `[features]` table for the faces the caller chose from `face_list`: for each feature id, its kind and the faces that carry it, or for a `ribbed_bore` the faces of each region and its rib count. The kernel takes each face's witness and normal as `face_list` gives them, then holds the table to what a build holds it to: each witness on one face with the face's outward normal, each `support_type` the face's surface type, and each kind's geometry (`kernel.features_invalid`'s checks), on the faces `face_list` lists, and a file a build refuses is refused as `face_list` refuses it. A table that fails any of them is refused with `kernel.query_invalid` naming the feature and why; the kernel writes no table it knows the build would refuse. So is a table larger than the reply the negotiated `maxMessageBytes` holds: write fewer features at a time. It writes no file: the table is in the reply, to be placed in the part's part.toml */
model KernelStepFeatures {
  kind: "features";
  features: KernelStepChosenFeatures;
}

/** 1 to 16 features by lower_snake_case id */
@minProperties(1)
@maxProperties(16)
@extension("propertyNames", #{ maxLength: 64, pattern: "^[a-z][a-z0-9_]*$" })
model KernelStepChosenFeatures is Record<KernelStepChosenFeature>;

/** One feature to write: its kind and the faces that carry it, by `face_list`'s index, each list of 1 to 64 faces, each face once. A `bore`, `shaft` or `plane_face` names its `faces`, and a `bore` its `lead_in` ones among them, the bore's entry cones, each written with the patch region `lead_in`. A `ribbed_bore` (store/features 0.3.0) names no `faces`: it names the faces of each region, `tip`, `seat`, `flank` and `lead_in`, and states its rib count `ribs`, and the kernel writes each face as a patch with its region, in that order, and the count as `ribs`. The tips are cylinders on the bore's axis of one radius, R_tip, that face it, the seats such cylinders of one larger radius, R_seat, the flanks planes whose normal isn't along the axis, and the lead-ins cones about the axis that face it and hold no apex; the count is the caller's, for there is no rib recogniser. A request that names the fields of another kind, leaves a field of its kind out, or names a face in two regions is refused with `kernel.query_invalid` and the reason, as is one whose faces aren't the kinds their regions need or don't fall into `ribs` ribs, as `kernel.features_invalid` would refuse it at a build */
model KernelStepChosenFeature {
  kind: Store.Features.RecordFeatureKind;

  @minItems(1)
  @maxItems(64)
  @uniqueItems
  faces?: KernelStepFaceIndex[];

  @maxItems(64)
  @uniqueItems
  lead_in?: KernelStepFaceIndex[];

  /** A `ribbed_bore`'s rib count: its tips, flanks and lead-ins fall into exactly this many groups joined by shared edges */
  ribs?: Store.Features.FeatureRibCount;

  /** A `ribbed_bore`'s tips */
  @minItems(1)
  @maxItems(64)
  @uniqueItems
  tip?: KernelStepFaceIndex[];

  /** A `ribbed_bore`'s seats */
  @minItems(1)
  @maxItems(64)
  @uniqueItems
  seat?: KernelStepFaceIndex[];

  /** A `ribbed_bore`'s flanks */
  @minItems(1)
  @maxItems(64)
  @uniqueItems
  flank?: KernelStepFaceIndex[];
}

/** The diff operation: the parts the host's fast path couldn't decide, each with its geometry in either version, and the budget in force, above 0 (FR-039, FR-040, FR-065; research R13). It names no version and has no top-level geometry: each pair carries its resolved geometry, and the host keeps the version labels */
model KernelDiffInput {
  operation: "diff";

  @minValueExclusive(0)
  @maxValue(480)
  budget_s: float64;

  @minItems(1)
  @maxItems(10000)
  pairs: KernelDiffPair[];
}

/** The draw_sheet operation, which kernel-build123d serves: one part's sheet from its STEP, built or reused, so the sheet shows the geometry the zip ships (design-v8.7 §10 Part sheets, M4.11). It resolves each [drawing] feature id to the faces of the STEP that hold that id's witness points in features.json, measures every value on the STEP, draws the views with build123d's drawing_view, lays out the annotations, composes the smallest of the product's sheet sizes that holds them and runs the sheet's checks. A file the provider can't use gives one KernelQueryInvalidOutput finding, as step_query's does */
model KernelDrawSheetInput {
  operation: "draw_sheet";
  pn: KernelPartNumber;

  /** The part's STEP file, with its sha256 */
  step: KernelFileRef;

  /** A features.json (store/features FeaturesDocument) that holds the part's entry, with its sha256 */
  features: KernelFileRef;

  /** The part's [drawing] table */
  drawing: Project.Drawing.ProjectPartDrawing;

  /** benchhand.toml's [drawing] defaults */
  defaults: Project.Drawing.ProjectProductDrawing;

  title_block: KernelSheetTitle;

  /** The fit of each feature that a fit interface of the version names on this part, from the interface's ISO 286 designation or its stated limits for this part's side (design-v8.7 §10 Part sheets, C-10, C-20; M4.15). A size dimension on such a feature is followed by its fit, and a feature whose intent is size interface needs one. A feature whose intent is size general or size interface, that no size dimension of the table gives, gets its diameter `<feature>_diameter` followed by its fit when it is a whole bore or shaft and the host negotiated the protocol feature `fit-diameter`, and refuses the sheet otherwise (provider/protocol 2.30.0; bead `bhn-hdcaj.36`) */
  @maxItems(1000)
  fits?: KernelSheetFit[];
}

/** One fit of a feature of the part: the ISO 286 tolerance class of this part's side, such as H7 on the hole's part, with the nominal size its designation names, if any; or the side's stated size and limit deviations in millimetres, unconfirmed when their source isn't known. A class carries no limit deviations and no unconfirmed */
@extension(
  "oneOf",
  #[
    #{
      required: #["class"],
      not: #{
        anyOf: #[
          #{ required: #["lower_mm"] },
          #{ required: #["upper_mm"] },
          #{ required: #["unconfirmed"] }
        ],
      },
    },
    #{
      required: #["size_mm", "lower_mm", "upper_mm"],
      not: #{ required: #["class"] },
    }
  ]
)
model KernelSheetFit {
  feature: Records.Common.semantic_id;

  /** The fit interface, IF and three digits */
  @pattern("^IF-[0-9]{3}$")
  `interface`: string;

  /** The ISO 286 tolerance class of this side, one the core's ISO 286 data covers: H on the hole's side, or c, d, f, g, h, js, k, m, n, p or s on the shaft's, of a grade from 6 to 11 */
  @pattern("^(?:H|[cdfghkmnps]|js)(?:[6-9]|1[01])$")
  class?: string;

  /** The size the fit applies to, in millimetres: the stated limits' size, or the nominal size a designation such as 6 H7/g6 names with its class. The sheet draws the fit only after a size it measures as this one, to the digits it draws */
  @minValueExclusive(0)
  size_mm?: float64;

  lower_mm?: float64;
  upper_mm?: float64;

  /** True when the limits' source isn't known: the sheet draws "unconfirmed" beside them */
  unconfirmed?: boolean;
}

/** The title block fields that come from the version and the part (design-v8.7 §10, Title block). The sheet reads DRAFT and NOT APPROVED, creator benchhand and a blank legal owner whatever the request says, so the request carries none of them */
model KernelSheetTitle {
  title: KernelLabel;

  /** The material's name */
  material: KernelLabel;

  /** The part's finish; omitted, the field is blank and the sheet is refused with title.placeholder */
  finish?: KernelLabel;

  /** The version's semver, such as 0.1.0: never its tag name, whose prefix would overflow the Rev. cell */
  @minLength(1)
  @maxLength(32)
  revision: string;

  /** The version commit's committer date in UTC */
  @pattern("^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
  date: string;
}

/** One part's two geometries, as the host resolved them: a in version a, b in version b, each absent where that version lacks the part, and at least one present (FR-065) */
@extension("anyOf", #[#{ required: #["a"] }, #{ required: #["b"] }])
model KernelDiffPair {
  pn: KernelPartNumber;
  a?: PartGeometry;
  b?: PartGeometry;
}

/** OCCT's strict Boolean argument check: pass, fail, or not_run when the part has no Boolean to check or the request didn't ask for the check */
union KernelStrictBooleanStatus {
  "pass",
  "fail",
  "not_run",
}

/** What a `kernel/inspect` result carries in `output`: the operation's measured values, each with its unit in its name, or the diff, or one refusal finding. No output holds a verdict over the record (FR-034, FR-035) */
@oneOf
union KernelInspectOutput {
  KernelMeasureOutput,
  KernelSectionOutput,
  KernelMassPropsOutput,
  KernelInterferenceOutput,
  KernelInspectPartsOutput,
  KernelWallThicknessOutput,
  KernelJointSweepOutput,
  KernelStepQueryOutput,
  KernelDiffOutput,
  KernelQueryInvalidOutput,
  KernelDrawSheetOutput,
  KernelMountDistanceOutput,
  KernelToolReachOutput,
  KernelSupportMapOutput,
}

/** Axis-aligned bounds, in mm */
@extension("x-inline", true)
model KernelBounds {
  @minItems(3)
  @maxItems(3)
  min: float64[];

  @minItems(3)
  @maxItems(3)
  max: float64[];
}

model KernelMeasureOutput {
  operation: "measure";
  kernel: KernelIdentity;
  values: {
    @minValue(0)
    distance_mm: float64;

    method: "exact";
  };
}

model KernelSectionOutput {
  operation: "section";
  kernel: KernelIdentity;
  values: {
    @minValue(0)
    area_mm2: float64;

    @minValue(0)
    perimeter_mm: float64;

    /** The section drawing at the request's svg, also listed as an artifact */
    svg?: KernelAbsPath;
  };
}

model KernelMassPropsOutput {
  operation: "mass_props";
  kernel: KernelIdentity;
  values: {
    @maxItems(5000)
    parts: {
      pn: KernelPartNumber;

      @minValue(0)
      volume_mm3: float64;

      /** Absent when the part has no density */
      @minValue(0)
      mass_g?: float64;

      @minItems(3)
      @maxItems(3)
      centre_mm: float64[];

      /** The inertia tensor about `centre_mm`, in the part's frame, in g mm^2, for a part with a density when the request asks for `inertia`: the entries `[xx, yy, zz, xy, xz, yz]` of OCCT's matrix of inertia, an off-diagonal one the negated product of inertia, times the density */
      @minItems(6)
      @maxItems(6)
      inertia_g_mm2?: float64[];
    }[];
  };
}

model KernelInterferenceOutput {
  operation: "interference";
  kernel: KernelIdentity;
  values: {
    /** Each requested pair, or each overlapping pair when the request named none; at most 10,000 */
    @maxItems(10000)
    pairs: KernelInterferencePairRow[];
  };
}

// One pair of an `interference` result: its two occurrences, the volume of its overlap, each component of the overlap
// and each press fit the request named for it. A result-cache entry (store/result-cache-entry) holds one as it came.
@extension("x-inline", true)
model KernelInterferencePairRow {
  a: KernelInstancePath;
  b: KernelInstancePath;

  /** The volume of every component together */
  @minValue(0)
  overlap_mm3: float64;

  /** The pair's overlap, one entry for each disjoint solid of the common part, largest volume first, empty when the pair doesn't overlap; at most 256. A bbox is the component's axis-aligned bounds in world coordinates, in mm (design-v8 §14, M3.3b) */
  @maxItems(256)
  components: {
    @minValue(0)
    volume_mm3: float64;

    bbox: KernelBounds;

    /** The component's reading against each press fit of the pair that resolved, in the request's order (provider protocol 2.31.0) */
    @maxItems(64)
    surfaces?: KernelSurfaceReading[];
  }[];

  /** Each press fit the request named for the pair, in its order, resolved or not (provider protocol 2.31.0) */
  @maxItems(64)
  fits?: KernelSurfaceFit[];
}

model KernelInspectPartsOutput {
  operation: "inspect";
  kernel: KernelIdentity;
  values: {
    @maxItems(5000)
    parts: {
      pn: KernelPartNumber;
      valid: boolean;

      @minValue(0)
      solids: integer;

      /** OCCT's strict Boolean argument check, a report and never a gate (FR-036) */
      strict_boolean: {
        status: KernelStrictBooleanStatus;

        @maxItems(64)
        failures: KernelText[];
      };

      @minValue(0)
      faces: integer;

      bounds_mm: KernelBounds;
    }[];
  };
}

/** Whether a part's sampled thickness is a measurement: sampled when every face of the part belongs to a valid closed solid and has a sample point, and at least 95 % of the rays hit an opposite face; indeterminate otherwise. Neither is exact, and a region between samples can be thinner than any sample (design v8.7, section 14) */
union KernelWallThicknessStatus {
  "sampled",
  "indeterminate",
}

/** One part's sampled wall thickness. `sampled_min_mm` is the shortest distance any ray travelled to an opposite face, and `at` the sample point on the face it started from: both are present when a ray hit, and a thin wall they show is real in either status. `samples` rays were cast, each from inside a valid closed solid of the part against that solid's own boundary, and `coverage` is the fraction of them that hit an opposite face, from 0 to 1; a face outside every such solid casts none. A sampled part has cast at least one ray and has a coverage of at least 0.95. A sample is a lower-bound witness only: it bounds nothing from below, so no consumer may pass a wall on it. `skins` lists the part's horizontal skins, which a consumer may fail by their exact thickness, but a skin is no bound on the walls around it, so `sampled_min_mm` stays the wall's figure over every ray, a skin's own too. `unskinned_min_mm` and `rays_outside_skins` are information only, and no consumer may give a wall credit on them */
@extension(
  "if",
  #{ properties: #{ status: #{ `enum`: #["sampled"] } }, required: #["status"] }
)
@extension(
  "then",
  #{
    required: #["sampled_min_mm", "at"],
    properties: #{ samples: #{ minimum: 1 }, coverage: #{ minimum: 0.95 } },
  }
)
@extension(
  "dependentRequired",
  #{ at: #["sampled_min_mm"], sampled_min_mm: #["at"] }
)
model KernelWallThicknessPart {
  pn: KernelPartNumber;
  status: KernelWallThicknessStatus;

  /** The horizontal skins of a sampled part, thinnest first: at most 1,000, so a pair that isn't listed is thicker than each that is. Absent when the part isn't sampled, or has more than 400 horizontal planar faces, which the provider doesn't pair; absence lists nothing, and no consumer may read it as a part with no skin */
  @maxItems(1000)
  skins?: KernelWallSkin[];

  /** With `skins`: the shortest ray of the sample that doesn't run from one face of a listed skin to its other face, the first face it leaves the material through. Absent when every ray that hit runs so. A ray is never set apart by its length: one inside a skin's region, or a skin's own ray of a pair that isn't listed, is counted here */
  @minValue(0)
  unskinned_min_mm?: float64;

  /** With `skins`: the rays of the sample, besides each listed skin's own, that lie in no listed skin. The provider gives it with every `skins`; a consumer that finds `skins` without it sets no ray apart and judges every ray as a wall */
  rays_outside_skins?: KernelWallRaysOutside;

  ribs?: KernelWallRibs;

  @minValue(0)
  sampled_min_mm?: float64;

  @minItems(3)
  @maxItems(3)
  at?: float64[];

  @minValue(0)
  samples: integer;

  @minValue(0)
  @maxValue(1)
  coverage: float64;
}

/** One pair of opposed horizontal planar faces of a valid closed solid, in the orientation the request names: `upper_face` faces up (its outward normal is +z) above `lower_face`, which faces down, with their regions overlapping in x and y. `thickness_mm` is the exact distance between the two planes in z, never a sample, and never rounded up: the float nearest the exact difference of the two heights, or the next one down when that is above it. A face is named by its B-rep index in the part's STEP, as a `KernelFaceRef` names it. A pair may span a cavity between its faces, and each skin of the cavity is its own pair. A face that is part of a curved or sloped surface is in no pair */
model KernelWallSkin {
  @minValue(0)
  lower_face: integer;

  @minValue(0)
  upper_face: integer;

  @minValueExclusive(0)
  thickness_mm: float64;
}

/** The rays of a sampled part, besides each listed skin's own, that lie in no listed skin of their solid, counted by their direction in the orientation the request names. A ray lies in a skin when both its ends are between the skin's two planes and over the region its two faces share in x and y, to 1e-6 mm, and it is at least as long as the skin is thick, so the skin is the thinner way across there: a ray across a plate lies in the plate's skin, and one across an upright wall lies in none */
model KernelWallRaysOutside {
  /** The rays that run more across than up or down, as through a wall */
  @minValue(0)
  across: integer;

  /** The rays that run at least as much up or down as across, as through a curved or sloped skin */
  @minValue(0)
  up: integer;
}

/** A sampled part's rays set apart by its `ribbed_bore` features (protocol 2.33.0), given when the request names `features` and the part's entry holds one. A *rib ray* starts on a face of one rib of a resolved rib set, its tips, flanks and lead-ins, and leaves the material through a face of the same rib: a ray between two ribs, such as one across a web at their common root, is no rib ray. `features` names the `ribbed_bore`s whose rib sets resolved, and `unresolved` each that didn't, with why: no ray is set apart by one of those. `rays` counts the rib rays, `min_mm` is the shortest of them, and `unribbed_min_mm` the shortest of every other ray that hit, a skin's own too; each is absent when no such ray hit. A consumer holds `min_mm` to a rib limit and `unribbed_min_mm` to the wall limit, and judges every ray as a wall when `ribs` is absent */
model KernelWallRibs {
  @maxItems(1024)
  features: Store.Features.FeatureSlug[];

  @maxItems(1024)
  unresolved?: {
    feature: Store.Features.FeatureSlug;
    reason: KernelText;
  }[];

  @minValue(0)
  rays: integer;

  @minValue(0)
  min_mm?: float64;

  @minValue(0)
  unribbed_min_mm?: float64;
}

model KernelWallThicknessOutput {
  operation: "wall_thickness";
  kernel: KernelIdentity;
  values: {
    @maxItems(5000)
    parts: KernelWallThicknessPart[];
  };
}

model KernelSupportMapOutput {
  operation: "support_map";
  kernel: KernelIdentity;
  values: {
    @maxItems(5000)
    parts: KernelSupportMapPart[];
  };
}

/** One part's support map. `mapped` when the part has at most 2,000 faces and holds a valid closed solid, and every face of its STEP belongs to one, with one `maps` entry for each requested orientation, in the request's order; otherwise `unmapped`, with `reason` and no map, which says nothing about where supports go. `features` resolves each requested `protect` id, and none of an unmapped part */
@extension(
  "if",
  #{ properties: #{ status: #{ `enum`: #["mapped"] } }, required: #["status"] }
)
@extension("then", #{ required: #["maps"] })
@extension("else", #{ required: #["reason"], not: #{ required: #["maps"] } })
model KernelSupportMapPart {
  pn: KernelPartNumber;
  status: KernelSupportMapStatus;

  @minLength(1)
  @maxLength(4000)
  reason?: string;

  @maxItems(64)
  features: KernelSupportFeature[];

  @maxItems(16)
  maps?: KernelSupportMap[];
}

/** Whether a part is mapped */
union KernelSupportMapStatus {
  "mapped",
  "unmapped",
}

/** A `protect` feature id with the B-rep faces of the part's STEP that hold its witness points, each once: `faces` when every witness lies on exactly one face whose outward normal there is the witness's, else `unresolved`, which says why, and no face */
@extension(
  "oneOf",
  #[#{ required: #["faces"] }, #{ required: #["unresolved"] }]
)
model KernelSupportFeature {
  id: Store.Features.FeatureSlug;

  @minItems(1)
  @maxItems(4096)
  faces?: KernelFaceIndex[];

  @minLength(1)
  @maxLength(4000)
  unresolved?: string;
}

/** A face's B-rep index in the part's STEP, counted from 0 as a KernelFaceRef counts */
@minValue(0)
scalar KernelFaceIndex extends integer;

/** Where supports go with the part in `orientation`, turned about the origin and resting on the bed, the plane of its lowest point. `overhangs` lists each face that needs support: a planar face whose outward normal points down past the threshold, or a curved face where a sample point's normal does, either off the bed. `landings` lists each face a ray cast along the print files' -z from an overhang's sample points first meets, entering the material from above, with the overhangs whose rays met it. `unclassified` lists each face the provider can't decide: a curved face no sample shows to need support and no exact rule clears, a face a ray met on its boundary or from inside, a face whose normal or height lies within numerical error of the threshold or the bed, or that the print files' precision (the 3MF's six decimals and the agreement its export check allows with the STL) could tilt across the threshold, and a resolved protected face that lies under an overhang or an undecided face, by the exact projection of that face along -z, where no ray was seen to land. A face is out of reach of the projections only when every normal of it, bounded over the whole face, points down by more than that precision can tilt it. No tolerance clears a face, and the map decides the part as the print files' six-decimal matrix places it: turned by that matrix when it is a rotation, else read through the linear map from the exact rotation to it, with a vertical cylinder's or cone's normal and a height banded by what the rounding can still move. A resolved protected face in none of the three lists needs no support and receives none: exact. Every other face is decided only as far as its samples go. `support_area_mm2` is the summed area of the overhang faces, whole faces, to order orientations by */
model KernelSupportMap {
  orientation: KernelSupportOrientation;

  @maxItems(2000)
  overhangs: KernelSupportOverhang[];

  @maxItems(2000)
  landings: KernelSupportLanding[];

  @maxItems(2000)
  unclassified: KernelSupportUnclassified[];

  @minValue(0)
  support_area_mm2: float64;
}

/** A face that needs support, and its area */
model KernelSupportOverhang {
  face: KernelFaceIndex;

  @minValue(0)
  area_mm2: float64;
}

/** A face supports land on, and the overhang faces whose rays landed there, each once */
model KernelSupportLanding {
  face: KernelFaceIndex;

  @minItems(1)
  @maxItems(2000)
  from: KernelFaceIndex[];
}

/** A face the provider can't decide, and why: `curved` for a curved face whose need of support no sample or exact rule decides, `boundary` for one a ray met on its edge or from inside, `shadowed` for a protected face under any area of an overhang's or an undecided face's projection where no ray was seen to land, `ambiguous` for a face whose normal lies within numerical error of the threshold, either side, or that the print files' precision could tilt across it, or a downward face whose top lies above the bed by no more than that error, or on it where the print files' matrix isn't a rotation, so the rounding may lift it */
model KernelSupportUnclassified {
  face: KernelFaceIndex;
  reason: KernelSupportUnclassifiedReason;
}

/** Why a face is unclassified */
union KernelSupportUnclassifiedReason {
  "curved",
  "boundary",
  "shadowed",
  "ambiguous",
}

/** What a `joint_sweep` result carries in `values`: one subject for each side of each revolute or prismatic joint, `low` before `high`, and one for each fixed joint, in the request's joint order. A subject is a measurement of the joint's travel and never a verdict over the record: the host reads it (design-v8.7 §6 Motion sweeps) */
model KernelJointSweepOutput {
  operation: "joint_sweep";
  kernel: KernelIdentity;
  values: {
    @maxItems(10000)
    subjects: KernelSweepSubject[];
  };
}

/** One side of a joint, or a fixed joint: `pass` when every interval from `nominal` to the range's end is certified clear, `fail` with `sweep.collision` at a pose with an unintended overlap, `unknown` with `sweep.fit_boundary` when, with no collision, an overlap at a sample reaches a fit region's face, `unknown` with `sweep.clearance_unbounded` when the halving reached its floor with neither a collision nor a clear bound, and `not_applicable` with `fixed_joint` for a fixed joint */
@oneOf
union KernelSweepSubject {
  KernelSweepPass,
  KernelSweepFail,
  KernelSweepBoundary,
  KernelSweepUnknown,
  KernelSweepFixed,
}

/** What every swept side records: the joint and side, the unit of its travel, the linear deflection δ in mm of the collision meshes that ordered its pairs, the poses the kernel took, and each fit region left out of its clearance bound, as the request gave it. The collision mesh orders pairs and never clears one: every overlap and distance is the kernel's exact one. A provider that lists the feature `sweep-reuse` also gives the side's `moving`, `engaged` and `envelope` (provider protocol 2.38.0), which let the host reuse the side while no occurrence they leave out changes */
model KernelSweepRun {
  joint: KernelSlug;
  side: KernelSweepSide;
  unit: KernelSweepUnit;

  @minValueExclusive(0)
  deflection_mm: float64;

  /** The poses whose interference the kernel took, the halved ones included */
  @minValue(1)
  samples: integer;

  @maxItems(10000)
  left_out: KernelSweepFit[];

  /** The occurrences that moved on this side: those that ride on the joint or on a joint below it, each once, in the request's occurrence order (provider protocol 2.38.0) */
  @maxItems(5000)
  @uniqueItems
  moving?: KernelInstancePath[];

  /** The static occurrences the kernel took an exact distance or an exact overlap with, or halved an interval for, on this side, each once, in the request's occurrence order: every static occurrence the side's result depends on beyond a box gap (provider protocol 2.38.0). The kernel reads a static occurrence by its part's tight bounds, its build record's `bounds_mm`, placed at nominal: the box round the eight placed corners, never OCCT's plain box, which for an unmeshed spline can reach far past the geometry. A static occurrence whose box, so read, misses the envelope is never engaged */
  @maxItems(5000)
  @uniqueItems
  engaged?: KernelInstancePath[];

  /** The side's swept envelope in the world frame, in mm, at most 64 boxes (provider protocol 2.38.0): each the union of the moving occurrences' boxes over consecutive first-step samples, from `nominal` to the side's last sample, grown by the motion bound of those intervals and by the kernel's clearance slack. Every box a moving occurrence takes at a pose of the side lies inside one of them. Past 64 first-step intervals, consecutive ones share a box, so no side needs more. Absent when a motion of the side has no finite bound, and then the side can't be reused. A side's `moving`, `engaged` and `envelope` are given side by side in order while the whole reply fits the negotiated message limit: the side they first don't fit and every later side keep their results without them, and can't be reused */
  @maxItems(64)
  envelope?: KernelBounds[];
}

/** The side of `nominal` a sweep covers: `low` toward the range's minimum, `high` toward its maximum */
union KernelSweepSide {
  "low",
  "high",
}

/** The unit of a travel: degrees for a revolute joint, mm for a prismatic one */
union KernelSweepUnit {
  "deg",
  "mm",
}

model KernelSweepPass {
  ...KernelSweepRun;
  status: "pass";

  /** The authored travel, |end of the range - nominal| */
  @minValue(0)
  measured: float64;
}

model KernelSweepFail {
  ...KernelSweepRun;
  status: "fail";
  reason: "sweep.collision";

  /** The travel of the last first-step sample up to which every interval is certified clear */
  @minValue(0)
  measured: float64;

  collision: {
    /** The travel, from `nominal`, of the pose with an unintended overlap */
    @minValue(0)
    pose: float64;

    /** The pair of occurrences that overlap, the moving one first */
    a: KernelInstancePath;

    b: KernelInstancePath;

    /** The volume of the pair's unintended components together */
    @minValue(0)
    overlap_mm3: float64;
  };
}

model KernelSweepUnknown {
  ...KernelSweepRun;
  status: "unknown";
  reason: "sweep.clearance_unbounded";

  /** The pairs and travel intervals that no clearance bound covers, nearest `nominal` first, at most 64; no `measured` is set */
  @minItems(1)
  @maxItems(64)
  unbounded: {
    a: KernelInstancePath;
    b: KernelInstancePath;

    /** The interval's travel from `nominal` */
    @minValue(0)
    from: float64;

    @minValue(0)
    to: float64;
  }[];
}

/** A side with no collision where an overlap at a sample reaches the face of a fit region, or comes within 1e-6 mm of it, the rounding of the kernel's bounds: it can't be told inside the region, so it is neither intended nor a collision, as `no_interference` reads it (design-v8.7 §2, `interference.fit_boundary`). No `measured` is set */
model KernelSweepBoundary {
  ...KernelSweepRun;
  status: "unknown";
  reason: "sweep.fit_boundary";

  /** The samples with an overlap on a fit region's boundary, nearest `nominal` first, at most 64: each sample's first pair, the pairs nearest first, and the first interface whose region the overlap is on the boundary of */
  @minItems(1)
  @maxItems(64)
  boundary: {
    /** The travel, from `nominal`, of the sample */
    @minValue(0)
    pose: float64;

    /** The pair of occurrences that overlap, the moving one first */
    a: KernelInstancePath;

    b: KernelInstancePath;
    `interface`: KernelLabel;
  }[];

  /** Any intervals that no clearance bound covers as well, as `sweep.clearance_unbounded` lists them */
  @maxItems(64)
  unbounded?: {
    a: KernelInstancePath;
    b: KernelInstancePath;

    /** The interval's travel from `nominal` */
    @minValue(0)
    from: float64;

    @minValue(0)
    to: float64;
  }[];
}

model KernelSweepFixed {
  joint: KernelSlug;
  status: "not_applicable";
  reason: "fixed_joint";
}

/** What a `tool_reach` result carries in `values`: one subject for each reach, in the request's order, the obstacle sets the kernel built, the poses it sampled and the budget in force. A subject is a measurement of the tool's path and never a verdict over the record: the host reads it. The hook's coverage is `pass` only when every subject is `pass` or `fail`; a subject left `unknown` makes it `unknown`, with a reason that counts them. The result's size is bounded: the intervals of the whole request list at most 1 MiB of obstacle paths, each path's bytes and 3 for its quotes and comma, and an interval past that lists the rest only as `obstacles_omitted`; a subject lists no more intervals than its samples, besides its collision, so the budget bounds the intervals too. Besides those, a subject repeats only its reach's `id` and the one obstacle of its collision, each named in the request */
model KernelToolReachOutput {
  operation: "tool_reach";
  kernel: KernelIdentity;
  values: {
    @minItems(1)
    @maxItems(2000)
    reaches: KernelReachSubject[];

    /** The distinct obstacle sets the kernel built: the reaches whose obstacles are the same occurrences share one */
    @minValue(0)
    obstacle_sets: integer;

    /** The poses the kernel sampled over the request, the halved ones included */
    @minValue(0)
    samples: integer;

    @minValue(1)
    @maxValue(20000)
    budget: integer;
  };
}

/** One reach: `pass` when every interval from the engaged pose to `reach_mm` is certified clear, `fail` with `reach.collision` at a pose where the envelope overlaps an obstacle, `unknown` with `reach.clearance_unbounded` when the halving reached its floor with neither a collision nor a clear bound, and `unknown` with `reach.budget_exceeded` when the request's budget ran out before the reach was answered. The schema can't hold a pass's one interval against the request, so the host checks that it ends at the reach's `reach_mm`, as `measured` does */
@oneOf
union KernelReachSubject {
  KernelReachPass,
  KernelReachFail,
  KernelReachUnbounded,
  KernelReachBudget,
}

/** What every reach records: its id, `base_placement`, the world placement of the reach's `base` as the request places it, which places the envelope at the engaged pose, and `envelope_mm`, the bounds in the world frame of the envelope placed there, in mm */
model KernelReachRun {
  id: KernelLabel;

  /** A 4×4 row-major matrix, in mm */
  @minItems(16)
  @maxItems(16)
  base_placement: float64[];

  envelope_mm: KernelBounds;
}

/** What a reach that isn't a pass records beside its `KernelReachRun`: the poses the kernel took for it and what it found of each interval of the travel */
model KernelReachWalk {
  ...KernelReachRun;

  /** The poses whose overlap the kernel took, the halved ones included */
  @minValue(0)
  samples: integer;

  /** The travel from the engaged pose, nearest first, at most 256 entries: each interval certified clear or left unbounded, adjacent ones of a status joined, and last the collision of a failed reach. The walk stops at the first collision, so the travel past it isn't listed */
  @maxItems(256)
  intervals: KernelReachInterval[];
}

/** A stretch of the travel from the engaged pose, in mm: `clear` when every pose in it is certified clear of every obstacle, `unbounded` when no clearance bound covers it for `obstacles`, and `collision` for the pose, `from` and `to` both, where the envelope overlaps the one obstacle `obstacles` names */
model KernelReachInterval {
  @minValue(0)
  from: float64;

  @minValue(0)
  to: float64;

  status: KernelReachIntervalStatus;

  /** The obstacles the interval concerns, in order of their paths: none for a clear one */
  @maxItems(5000)
  obstacles: KernelInstancePath[];

  /** How many more obstacles the interval concerns, past the paths the request's result lists (`KernelToolReachOutput`). Absent when `obstacles` lists every one */
  @minValue(1)
  @maxValue(5000)
  obstacles_omitted?: integer;
}

/** What the kernel found of a stretch of the travel */
union KernelReachIntervalStatus {
  "clear",
  "unbounded",
  "collision",
}

/** The one stretch of a passing reach's travel, from the engaged pose at 0 to a travel above 0, certified clear of every obstacle: it names none */
model KernelReachClearInterval {
  from: 0;

  @minValueExclusive(0)
  to: float64;

  status: "clear";

  @maxItems(0)
  obstacles: KernelInstancePath[];
}

/** A reach whose whole travel is certified clear: a sample at the engaged pose and one at the end at least, and one clear interval from 0 */
model KernelReachPass {
  ...KernelReachRun;

  /** The poses whose overlap the kernel took, the halved ones included: the engaged pose and the end at least */
  @minValue(2)
  samples: integer;

  /** The travel from the engaged pose to `reach_mm`, joined into one interval: certified clear from 0 to a travel above 0 */
  @minItems(1)
  @maxItems(1)
  intervals: KernelReachClearInterval[];

  status: "pass";

  /** The travel certified clear: the whole of `reach_mm` */
  @minValueExclusive(0)
  measured: float64;
}

model KernelReachFail {
  ...KernelReachWalk;
  status: "fail";
  reason: "reach.collision";

  /** The travel from the engaged pose up to which every interval is certified clear */
  @minValue(0)
  measured: float64;

  collision: {
    /** The travel, from the engaged pose, of the earliest pose the search reached where the envelope overlaps an obstacle */
    @minValue(0)
    pose: float64;

    obstacle: KernelInstancePath;

    /** The volume of the envelope's overlap with the obstacle */
    @minValue(0)
    overlap_mm3: float64;
  };
}

/** A reach with no collision and an interval no clearance bound covers. No `measured` is set */
model KernelReachUnbounded {
  ...KernelReachWalk;
  status: "unknown";
  reason: "reach.clearance_unbounded";
}

/** A reach the request's budget ran out on, or that came after it ran out: what it had found is listed and no `measured` is set */
model KernelReachBudget {
  ...KernelReachWalk;
  status: "unknown";
  reason: "reach.budget_exceeded";
}

/** What a `mount_distance` result carries in `values`: one measurement for each requested mount, in the request's order. A measurement is a distance and never a verdict over the record: the host reads it (design-v8.7 §2, M4.22a) */
model KernelMountDistanceOutput {
  operation: "mount_distance";
  kernel: KernelIdentity;
  values: {
    @maxItems(5000)
    mounts: KernelMountMeasure[];
  };
}

/** One mount's measurement: the point in the world frame, and its distance to each side */
model KernelMountMeasure {
  joint: KernelSlug;

  /** The mount point in the world frame, mm: the request's point taken through the parent's placement */
  @minItems(3)
  @maxItems(3)
  world_mm: float64[];

  parent: KernelMountSide;
  child: KernelMountSide;
}

/** The distance from a mount point to one side's placed occurrence: the exact distance to its nearest face, 0 where the point lies on a face, and positive both for a point in the open and for one inside the solid, which no face holds */
model KernelMountSide {
  occurrence: KernelInstancePath;
  pn: KernelPartNumber;

  @minValue(0)
  distance_mm: float64;
}

model KernelStepQueryOutput {
  operation: "step_query";
  kernel: KernelIdentity;
  values: KernelStepQueryValues;
}

/** The answer to the query's select: the face count, the bounds, the distance, the face listing or the written table */
@oneOf
union KernelStepQueryValues {
  KernelStepFacesValue,
  KernelStepBoundsValue,
  KernelStepDistanceValue,
  KernelStepFaceListValue,
  KernelStepFeaturesValue,
}

model KernelStepFacesValue {
  @minValue(0)
  faces: integer;
}

model KernelStepBoundsValue {
  bounds_mm: KernelBounds;
}

model KernelStepDistanceValue {
  @minValue(0)
  distance_mm: float64;
}

/** The page of faces a `face_list` asked for, with the file's face count so a caller knows whether another page follows: the faces from index `first`, at most `limit` of them, in index order, and fewer when the reply the negotiated `maxMessageBytes` holds takes fewer whole rows, though at least one while any remains. The next page starts at `first` plus the rows given */
model KernelStepFaceListValue {
  @minValue(0)
  total_faces: integer;

  @minValue(0)
  first: integer;

  @maxItems(500)
  face_list: KernelStepFaceRow[];
}

/** One face of the file. `type` is its surface type as OCCT names it, a `FeatureSupport`. `axis` is given for a cylinder, a cone and a torus: a point on it and its unit direction. `radius_mm` is given for a cylinder, a cone, a sphere and a torus: a cylinder's or a sphere's radius, a cone's where the axis point lies on it, a torus's major radius. `witness` is a point of the face with its unit outward normal there, and is absent when the kernel's bounded search, a few points of the face, found no point that lies on this face alone within 1e-6 mm with that normal: the kernel offers no witness to cite for such a face, and `features` refuses it. Every number is in the coordinates of the STEP file, in mm */
model KernelStepFaceRow {
  @minValue(0)
  face: integer;

  type: Store.Features.FeatureSupport;
  axis?: KernelStepAxis;

  @minValueExclusive(0)
  radius_mm?: float64;

  witness?: KernelStepWitness;
}

/** A line through `point_mm` along the unit vector `direction` */
model KernelStepAxis {
  point_mm: Project.Shared.ProjectVec3;
  direction: Project.Shared.ProjectVec3;
}

/** A point of a face and the face's unit outward normal there, as a `[features]` patch's `point_mm` and `normal` */
model KernelStepWitness {
  point_mm: Project.Shared.ProjectVec3;
  normal: Project.Shared.ProjectVec3;
}

/** The `[features]` table of a part.toml as TOML text: one `[features.<id>]` table for each feature, with its `kind` and one `[[features.<id>.patches]]` for each face, in the order the request gave them. It holds the faces of a STEP the kernel read, and says nothing of any other file */
model KernelStepFeaturesValue {
  @minLength(1)
  @maxLength(524288)
  toml: string;
}

/** The diff's rows, one per pair the host sent, and nothing else. The host builds model.diff's VersionDiffResult: it merges these rows with its fast-path rows in part-number order, and adds the version labels a and b, the budget in force and complete (FR-039 to FR-041) */
model KernelDiffOutput {
  operation: "diff";
  kernel: KernelIdentity;

  @minItems(1)
  @maxItems(10000)
  rows: Models.Diff.DiffRow[];
}

/** A drawn sheet: the painted list and its annotation model; or a refused one: the findings that refused it, at least one. A refused sheet is never painted (design-v8.7 §10 Part sheets) */
model KernelDrawSheetOutput {
  operation: "draw_sheet";
  kernel: KernelIdentity;
  values: KernelDrawSheetValues;
}

/** A drawn sheet's painted list and annotation model, or a refused sheet's findings and no sheet */
@oneOf
union KernelDrawSheetValues {
  {
    sheet: Drawing.Sheet.DrawingSheet,
    annotations: Drawing.Annotations.DrawingAnnotations,
  },
  KernelSheetRefused,
}

model KernelSheetRefused {
  @minItems(1)
  @maxItems(1000)
  findings: Drawing.Sheet.SheetFinding[];
}

/** The code of an inspection the provider refused */
union KernelRefusalCode {
  "kernel.query_invalid",
  "kernel.input_missing",
  "kernel.input_unreadable",
  "kernel.input_too_large",
  "kernel.geometry_mismatch",
}

/** An inspection the provider refused: one finding, and no value. kernel.query_invalid for a malformed query (FR-035), and kernel.input_missing, kernel.input_unreadable, kernel.input_too_large or kernel.geometry_mismatch for an input file it couldn't use (FR-070) */
model KernelQueryInvalidOutput {
  operation:
    | "measure"
    | "section"
    | "mass_props"
    | "interference"
    | "inspect"
    | "wall_thickness"
    | "joint_sweep"
    | "mount_distance"
    | "step_query"
    | "diff"
    | "draw_sheet"
    | "tool_reach";
  kernel: KernelIdentity;
  invalid: {
    code: KernelRefusalCode;
    message: KernelText;
  };
}

@@example(
  KernelReachFit,
  #{
    id: "IF-005",
    a: "head",
    b: "head/insert",
    a_region: #{ min: #[-6.3, -6.3, 0.0], max: #[6.3, 6.3, 12.7] },
  }
);

@@example(
  KernelInterferenceOccurrence,
  #{
    occurrence: "arm-upper",
    pn: "LMP-0003",
    placement: #[
      0.0,
      -1.0,
      0.0,
      10.0,
      1.0,
      0.0,
      0.0,
      0.0,
      0.0,
      0.0,
      1.0,
      120.0,
      0.0,
      0.0,
      0.0,
      1.0
    ],
  }
);

@@example(
  KernelInspectInput,
  #{
    operation: "step_query",
    step: #{
      path: "/work/study/bracket.step",
      sha256: "7777777777777777777777777777777777777777777777777777777777777777",
    },
    select: #{ kind: "bounds" },
  }
);

@@example(
  KernelInspectInput,
  #{
    operation: "diff",
    budget_s: 25.0,
    pairs: #[
      #{
        pn: "LMP-0003",
        a: #{
          pn: "LMP-0003",
          step: #{
            path: "/work/lamp/.benchhand/objects/9f/9f86.step",
            sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
          },
          glb: #{
            path: "/work/lamp/.benchhand/objects/fd/fd61.glb",
            sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
          },
          source: "reused",
        },
        b: #{
          pn: "LMP-0003",
          step: #{
            path: "/work/lamp/.benchhand/objects/44/4444.step",
            sha256: "4444444444444444444444444444444444444444444444444444444444444444",
          },
          glb: #{
            path: "/work/lamp/.benchhand/objects/55/5555.glb",
            sha256: "5555555555555555555555555555555555555555555555555555555555555555",
          },
          source: "reused",
        },
      }
    ],
  }
);

@@example(KernelPartRef, #{ pn: "LMP-0003" });

@@example(KernelFaceRef, #{ pn: "LMP-0003", face: 12 });

@@example(KernelPointRef, #{ point: #[0.0, 0.0, 12.5] });

@@example(
  KernelMeasureInput,
  #{
    operation: "measure",
    geometry: #[
      #{
        pn: "LMP-0003",
        step: #{
          path: "/work/lamp/.benchhand/objects/9f/9f86.step",
          sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        },
        glb: #{
          path: "/work/lamp/.benchhand/objects/fd/fd61.glb",
          sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
        },
        source: "reused",
      }
    ],
    from: #{ pn: "LMP-0003", face: 12 },
    to: #{ point: #[0.0, 0.0, 12.5] },
  }
);

@@example(
  KernelSectionInput,
  #{
    operation: "section",
    geometry: #[
      #{
        pn: "LMP-0003",
        step: #{
          path: "/work/lamp/out/verified/LMP-0003.step",
          sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        },
        glb: #{
          path: "/work/lamp/out/verified/LMP-0003.glb",
          sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
        },
        source: "built",
      }
    ],
    plane: #{ origin: #[0.0, 0.0, 6.0], normal: #[0.0, 0.0, 1.0] },
    parts: #["LMP-0003"],
    svg: "/work/lamp/out/section.svg",
  }
);

@@example(
  KernelMassPropsInput,
  #{
    operation: "mass_props",
    geometry: #[
      #{
        pn: "LMP-0003",
        step: #{
          path: "/work/lamp/.benchhand/objects/9f/9f86.step",
          sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        },
        glb: #{
          path: "/work/lamp/.benchhand/objects/fd/fd61.glb",
          sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
        },
        source: "reused",
      }
    ],
    densities: #[#{ pn: "LMP-0003", gPerCm3: 1.27 }],
    inertia: true,
  }
);

@@example(
  KernelInterferenceInput,
  #{
    operation: "interference",
    geometry: #[
      #{
        pn: "LMP-0003",
        step: #{
          path: "/work/lamp/.benchhand/objects/9f/9f86.step",
          sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        },
        glb: #{
          path: "/work/lamp/.benchhand/objects/fd/fd61.glb",
          sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
        },
        source: "reused",
      }
    ],
    occurrences: #[
      #{
        occurrence: "arm-lower",
        pn: "LMP-0003",
        placement: #[
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0
        ],
      },
      #{
        occurrence: "arm-upper",
        pn: "LMP-0003",
        placement: #[
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0,
          11.0,
          0.0,
          0.0,
          0.0,
          1.0
        ],
      }
    ],
    pairs: #[#{ a: "arm-lower", b: "arm-upper" }],
  }
);

@@example(
  KernelInterferenceInput,
  #{
    operation: "interference",
    geometry: #[
      #{
        pn: "GT-0002",
        step: #{
          path: "/work/gate/.benchhand/objects/9f/9f86.step",
          sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        },
        glb: #{
          path: "/work/gate/.benchhand/objects/fd/fd61.glb",
          sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
        },
        source: "built",
      }
    ],
    occurrences: #[
      #{
        occurrence: "bearing",
        pn: "GT-0002",
        placement: #[
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0
        ],
      },
      #{
        occurrence: "collar",
        pn: "GT-0002",
        placement: #[
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0
        ],
      }
    ],
    pairs: #[
      #{
        a: "bearing",
        b: "collar",
        fits: #[
          #{
            id: "IF-012",
            hole: "bearing",
            hole_feature: "bore",
            shaft_feature: "crush_ribs",
          }
        ],
      }
    ],
    features: #{
      path: "/work/gate/.benchhand/jobs/j1/interference/features.json",
      sha256: "2c26b46b68ffc68ff99b453c1d30413413422d706483bfa0f98a5e886266e7ae",
    },
  }
);

@@example(
  KernelInspectPartsInput,
  #{
    operation: "inspect",
    geometry: #[
      #{
        pn: "LMP-0003",
        step: #{
          path: "/work/lamp/.benchhand/objects/9f/9f86.step",
          sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        },
        glb: #{
          path: "/work/lamp/.benchhand/objects/fd/fd61.glb",
          sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
        },
        source: "reused",
      }
    ],
  }
);

@@example(
  KernelWallThicknessInput,
  #{
    operation: "wall_thickness",
    geometry: #[
      #{
        pn: "LMP-0003",
        step: #{
          path: "/work/lamp/.benchhand/objects/9f/9f86.step",
          sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        },
        glb: #{
          path: "/work/lamp/.benchhand/objects/fd/fd61.glb",
          sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
        },
        source: "reused",
      }
    ],
    parts: #["LMP-0003"],
  }
);

@@example(
  KernelJointSweepInput,
  #{
    operation: "joint_sweep",
    geometry: #[
      #{
        pn: "HSW-0001",
        step: #{
          path: "/work/hinge/.benchhand/objects/3a/3a7b.step",
          sha256: "3a7bd3e2360a3d29eea436fcfd7e7c35b9d1b8a6c0f1b4a6f1e8b1a1e2f9c001",
        },
        glb: #{
          path: "/work/hinge/.benchhand/objects/c4/c4d2.glb",
          sha256: "c4d2b9a1f0e8d7c6b5a4938271605f4e3d2c1b0a99887766554433221100aabb",
        },
        source: "reused",
      },
      #{
        pn: "HSW-0002",
        step: #{
          path: "/work/hinge/.benchhand/objects/5e/5e91.step",
          sha256: "5e91c0ffee0123456789abcdef0123456789abcdef0123456789abcdef012345",
        },
        glb: #{
          path: "/work/hinge/.benchhand/objects/71/7140.glb",
          sha256: "7140aabbccddeeff00112233445566778899aabbccddeeff0011223344556677",
        },
        source: "built",
      }
    ],
    occurrences: #[
      #{
        occurrence: "fixed",
        pn: "HSW-0001",
        placement: #[
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0
        ],
      },
      #{
        occurrence: "moving",
        pn: "HSW-0002",
        placement: #[
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0
        ],
      }
    ],
    joints: #[
      #{
        joint: "j-001",
        type: "revolute",
        parent: "fixed",
        child: "moving",
        axis: #[1.0, 0.0, 0.0],
        origin: #[0.0, 0.0, 0.0],
        nominal: 0.0,
        range: #[-45.0, 90.0],
      }
    ],
    fits: #[
      #{
        id: "IF-001",
        kind: "fit",
        a: "moving",
        b: "fixed",
        a_region: #{ min: #[-15.0, -4.5, -4.5], max: #[15.0, 4.5, 4.5] },
      }
    ],
    sweep: #["j-001"],
  }
);

@@example(
  KernelReachEnvelopeFile,
  #{
    step: #{
      path: "/work/housing/.benchhand/sources/socket.step",
      sha256: "b5bb9d8014a0f9b1d61e21e796d78dccdf1352f23cd32812f4850b878ae4944c",
    },
  }
);

@@example(
  KernelReach,
  #{
    id: "fasten-cover/0",
    base: "screw",
    unit: #["screw"],
    in_place: #["housing", "bearing", "cover", "screw", "bracket"],
    receiving: "cover",
    approach: #[0.0, 0.0, -1.0],
    reach_mm: 50.0,
    envelope: #{
      step: #{
        path: "/work/housing/.benchhand/sources/socket.step",
        sha256: "b5bb9d8014a0f9b1d61e21e796d78dccdf1352f23cd32812f4850b878ae4944c",
      },
    },
  }
);

@@example(
  KernelReach,
  #{
    id: "s-body/0",
    base: "body",
    unit: #["body", "cap"],
    in_place: #["frame", "body", "cap"],
    receiving: "frame",
    approach: #[0.0, 0.0, -1.0],
    reach_mm: 20.0,
    envelope: #{ pn: "TST-0209" },
  }
);

@@example(
  KernelToolReachInput,
  #{
    operation: "tool_reach",
    geometry: #[
      #{
        pn: "TST-0104",
        step: #{
          path: "/work/housing/.benchhand/objects/2c/2c26.step",
          sha256: "2c26b46b68ffc68ff99b453c1d30413413422d706483bfa0f98a5e886266e7ae",
        },
        glb: #{
          path: "/work/housing/.benchhand/objects/fc/fcde.glb",
          sha256: "fcde2b2edba56bf408601fb721fe9b5c338d10ee429ea04fae5511b68fbf8fb9",
        },
        source: "built",
      },
      #{
        pn: "TST-0105",
        step: #{
          path: "/work/housing/.benchhand/objects/ba/baa5.step",
          sha256: "baa5a0964d3320fbc0c6a922140453c8513ea24ab8fd0577034804a967248096",
        },
        glb: #{
          path: "/work/housing/.benchhand/objects/e3/e3b0.glb",
          sha256: "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        },
        source: "reused",
      }
    ],
    occurrences: #[
      #{
        occurrence: "screw",
        pn: "TST-0104",
        placement: #[
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0
        ],
      },
      #{
        occurrence: "bracket",
        pn: "TST-0105",
        placement: #[
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0
        ],
      }
    ],
    reaches: #[
      #{
        id: "fasten-cover/0",
        base: "screw",
        unit: #["screw"],
        in_place: #["screw", "bracket"],
        receiving: "screw",
        approach: #[0.0, 0.0, -1.0],
        reach_mm: 50.0,
        envelope: #{
          step: #{
            path: "/work/housing/.benchhand/sources/socket.step",
            sha256: "b5bb9d8014a0f9b1d61e21e796d78dccdf1352f23cd32812f4850b878ae4944c",
          },
        },
      }
    ],
    budget: 5000,
  }
);

@@example(
  KernelMountPoint,
  #{
    joint: "j-007",
    parent: "base",
    child: "base-bushing",
    point: #[3.935, 0.0, 21.5],
  }
);

@@example(
  KernelMountDistanceInput,
  #{
    operation: "mount_distance",
    geometry: #[
      #{
        pn: "LMP-0001",
        step: #{
          path: "/work/lamp/.benchhand/objects/9f/9f86.step",
          sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        },
        glb: #{
          path: "/work/lamp/.benchhand/objects/fd/fd61.glb",
          sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
        },
        source: "reused",
      },
      #{
        pn: "LMP-0008",
        step: #{
          path: "/work/lamp/.benchhand/objects/3a/3a7b.step",
          sha256: "3a7bd3e2360a3d29eea436fcfd7e7c35b9d1b8a6c0f1b4a6f1e8b1a1e2f9c001",
        },
        glb: #{
          path: "/work/lamp/.benchhand/objects/c4/c4d2.glb",
          sha256: "c4d2b9a1f0e8d7c6b5a4938271605f4e3d2c1b0a99887766554433221100aabb",
        },
        source: "reused",
      }
    ],
    occurrences: #[
      #{
        occurrence: "base",
        pn: "LMP-0001",
        placement: #[
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0
        ],
      },
      #{
        occurrence: "base-bushing",
        pn: "LMP-0008",
        placement: #[
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0,
          0.0,
          0.0,
          0.0,
          0.0,
          1.0
        ],
      }
    ],
    mounts: #[
      #{
        joint: "j-007",
        parent: "base",
        child: "base-bushing",
        point: #[3.935, 0.0, 21.5],
      }
    ],
  }
);

@@example(
  KernelStepQueryInput,
  #{
    operation: "step_query",
    step: #{
      path: "/work/study/bracket.step",
      sha256: "7777777777777777777777777777777777777777777777777777777777777777",
    },
    select: #{
      kind: "distance",
      from: #{ face: 3 },
      to: #{ point: #[0.0, 0.0, 12.5] },
    },
  }
);

@@example(
  KernelStepQueryInput,
  #{
    operation: "step_query",
    step: #{
      path: "/work/study/bracket.step",
      sha256: "7777777777777777777777777777777777777777777777777777777777777777",
    },
    select: #{ kind: "faces" },
  }
);

@@example(
  KernelStepDistance,
  #{ kind: "distance", from: #{ face: 3 }, to: #{ face: 8 } }
);

@@example(KernelStepFace, #{ face: 3 });

@@example(KernelStepFaces, #{ kind: "faces" });

@@example(KernelStepBounds, #{ kind: "bounds" });

@@example(KernelStepFacesValue, #{ faces: 18 });

@@example(
  KernelStepBoundsValue,
  #{ bounds_mm: #{ min: #[0.0, 0.0, 0.0], max: #[40.0, 20.0, 3.0] } }
);

@@example(KernelStepDistanceValue, #{ distance_mm: 17.0 });

@@example(KernelStepFaceList, #{ kind: "face_list", first: 0, limit: 100 });

// The examples of `face_list` and `features` are one listing: that of providers/kernel/conformance/geometry/holed.step,
// a 10 by 20 by 30 mm block with a bore of radius 3 mm along z, and the table written for its bore, face 6, and its
// top, face 2.
@@example(
  KernelStepFeatures,
  #{
    kind: "features",
    features: #{
      press_bore: #{ kind: "bore", faces: #[6] },
      top_face: #{ kind: "plane_face", faces: #[2] },
    },
  }
);

@@example(
  KernelStepChosenFeatures,
  #{
    press_bore: #{ kind: "bore", faces: #[6] },
    top_face: #{ kind: "plane_face", faces: #[2] },
  }
);

@@example(KernelStepChosenFeature, #{ kind: "bore", faces: #[6] });

@@example(
  KernelStepFaceListValue,
  #{
    total_faces: 7,
    first: 0,
    face_list: #[
      #{
        face: 0,
        type: "plane",
        witness: #{ point_mm: #[-5.0, 0.0, 0.0], normal: #[-1.0, -0.0, 0.0] },
      },
      #{
        face: 1,
        type: "plane",
        witness: #{ point_mm: #[0.0, -10.0, 0.0], normal: #[-0.0, -1.0, -0.0] },
      },
      #{
        face: 2,
        type: "plane",
        witness: #{ point_mm: #[0.0, 4.0, 15.0], normal: #[0.0, 0.0, 1.0] },
      },
      #{
        face: 3,
        type: "plane",
        witness: #{ point_mm: #[0.0, 10.0, 0.0], normal: #[0.0, 1.0, 0.0] },
      },
      #{
        face: 4,
        type: "plane",
        witness: #{ point_mm: #[0.0, 4.0, -15.0], normal: #[-0.0, -0.0, -1.0] },
      },
      #{
        face: 5,
        type: "plane",
        witness: #{ point_mm: #[5.0, 0.0, 0.0], normal: #[1.0, 0.0, -0.0] },
      },
      #{
        face: 6,
        type: "cylinder",
        axis: #{ point_mm: #[0.0, 0.0, 15.0], direction: #[0.0, 0.0, -1.0] },
        radius_mm: 3.0,
        witness: #{
          point_mm: #[3.0, -6.204693213306434e-13, 0.0],
          normal: #[-1.0, 2.0637901790036438e-13, -0.0],
        },
      }
    ],
  }
);

@@example(
  KernelStepFaceRow,
  #{
    face: 6,
    type: "cylinder",
    axis: #{ point_mm: #[0.0, 0.0, 15.0], direction: #[0.0, 0.0, -1.0] },
    radius_mm: 3.0,
    witness: #{
      point_mm: #[3.0, -6.204693213306434e-13, 0.0],
      normal: #[-1.0, 2.0637901790036438e-13, -0.0],
    },
  }
);

@@example(
  KernelStepAxis,
  #{ point_mm: #[0.0, 0.0, 15.0], direction: #[0.0, 0.0, -1.0] }
);

@@example(
  KernelStepWitness,
  #{
    point_mm: #[3.0, -6.204693213306434e-13, 0.0],
    normal: #[-1.0, 2.0637901790036438e-13, -0.0],
  }
);

@@example(
  KernelStepFeaturesValue,
  #{
    toml: "[features.press_bore]\nkind = \"bore\"\n\n[[features.press_bore.patches]]\nsupport_type = \"cylinder\"\npoint_mm = [3.0, -6.204693213306434e-13, 0.0]\nnormal = [-1.0, 2.0637901790036438e-13, -0.0]\n\n[features.top_face]\nkind = \"plane_face\"\n\n[[features.top_face.patches]]\nsupport_type = \"plane\"\npoint_mm = [0.0, 4.0, 15.0]\nnormal = [0.0, 0.0, 1.0]\n",
  }
);

@@example(
  KernelDiffInput,
  #{
    operation: "diff",
    budget_s: 3.0,
    pairs: #[
      #{
        pn: "LMP-0003",
        a: #{
          pn: "LMP-0003",
          step: #{
            path: "/work/lamp/.benchhand/objects/9f/9f86.step",
            sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
          },
          glb: #{
            path: "/work/lamp/.benchhand/objects/fd/fd61.glb",
            sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
          },
          source: "reused",
        },
        b: #{
          pn: "LMP-0003",
          step: #{
            path: "/work/lamp/.benchhand/objects/44/4444.step",
            sha256: "4444444444444444444444444444444444444444444444444444444444444444",
          },
          glb: #{
            path: "/work/lamp/.benchhand/objects/55/5555.glb",
            sha256: "5555555555555555555555555555555555555555555555555555555555555555",
          },
          source: "reused",
        },
      },
      #{
        pn: "LMP-0010",
        b: #{
          pn: "LMP-0010",
          step: #{
            path: "/work/lamp/out/verified/LMP-0010.step",
            sha256: "8888888888888888888888888888888888888888888888888888888888888888",
          },
          glb: #{
            path: "/work/lamp/out/verified/LMP-0010.glb",
            sha256: "9999999999999999999999999999999999999999999999999999999999999999",
          },
          source: "built",
        },
      }
    ],
  }
);

@@example(
  KernelDiffPair,
  #{
    pn: "LMP-0003",
    a: #{
      pn: "LMP-0003",
      step: #{
        path: "/work/lamp/.benchhand/objects/9f/9f86.step",
        sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
      },
      glb: #{
        path: "/work/lamp/.benchhand/objects/fd/fd61.glb",
        sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
      },
      source: "reused",
    },
    b: #{
      pn: "LMP-0003",
      step: #{
        path: "/work/lamp/.benchhand/objects/44/4444.step",
        sha256: "4444444444444444444444444444444444444444444444444444444444444444",
      },
      glb: #{
        path: "/work/lamp/.benchhand/objects/55/5555.glb",
        sha256: "5555555555555555555555555555555555555555555555555555555555555555",
      },
      source: "reused",
    },
  }
);

@@example(
  KernelMeasureOutput,
  #{
    operation: "measure",
    kernel: #{ name: "build123d", version: "0.9.1" },
    values: #{ distance_mm: 12.5, method: "exact" },
  }
);

@@example(
  KernelSectionOutput,
  #{
    operation: "section",
    kernel: #{ name: "build123d", version: "0.9.1" },
    values: #{
      area_mm2: 480.0,
      perimeter_mm: 104.0,
      svg: "/work/lamp/out/section.svg",
    },
  }
);

@@example(
  KernelMassPropsOutput,
  #{
    operation: "mass_props",
    kernel: #{ name: "build123d", version: "0.9.1" },
    values: #{
      parts: #[
        #{
          pn: "LMP-0003",
          volume_mm3: 43070.75,
          mass_g: 54.7,
          centre_mm: #[50.0, 0.0, 6.0],
          inertia_g_mm2: #[52000.0, 61000.0, 98000.0, 0.0, -120.0, 0.0],
        },
        #{ pn: "LMP-0004", volume_mm3: 1200.0, centre_mm: #[10.0, 5.0, 3.0] }
      ],
    },
  }
);

@@example(
  KernelInterferenceOutput,
  #{
    operation: "interference",
    kernel: #{ name: "build123d", version: "0.9.1" },
    values: #{
      pairs: #[
        #{
          a: "arm-lower",
          b: "arm-upper",
          overlap_mm3: 3.75,
          components: #[
            #{
              volume_mm3: 3.75,
              bbox: #{ min: #[9.0, -1.0, 118.0], max: #[11.0, 1.0, 120.0] },
            }
          ],
        }
      ],
    },
  }
);

@@example(
  KernelInterferenceOutput,
  #{
    operation: "interference",
    kernel: #{ name: "build123d", version: "0.9.1" },
    values: #{
      pairs: #[
        #{
          a: "bearing",
          b: "collar",
          overlap_mm3: 1.5,
          components: #[
            #{
              volume_mm3: 0.75,
              bbox: #{ min: #[3.9, -0.5, 0.0], max: #[4.4, 0.5, 7.0] },
              surfaces: #[#{ id: "IF-012", located: true, depth_mm: 0.4 }],
            },
            #{
              volume_mm3: 0.75,
              bbox: #{ min: #[-4.4, -0.5, 0.0], max: #[-3.9, 0.5, 7.0] },
              surfaces: #[#{ id: "IF-012", located: false }],
            }
          ],
          fits: #[#{ id: "IF-012", resolved: true }],
        }
      ],
    },
  }
);

@@example(
  KernelInspectPartsOutput,
  #{
    operation: "inspect",
    kernel: #{ name: "build123d", version: "0.9.1" },
    values: #{
      parts: #[
        #{
          pn: "LMP-0003",
          valid: true,
          solids: 1,
          strict_boolean: #{
            status: "fail",
            failures: #["BOPAlgo_AlertSelfInterferingShape on the thread"],
          },
          faces: 42,
          bounds_mm: #{ min: #[-20.0, -6.0, 0.0], max: #[120.0, 6.0, 12.0] },
        }
      ],
    },
  }
);

@@example(
  KernelWallThicknessPart,
  #{
    pn: "LMP-0003",
    status: "sampled",
    sampled_min_mm: 2.4,
    at: #[12.5, 0.0, 6.0],
    samples: 150,
    coverage: 1.0,
  }
);

@@example(KernelWallSkin, #{ lower_face: 2, upper_face: 3, thickness_mm: 0.6 });

@@example(
  KernelWallThicknessPart,
  #{
    pn: "LMP-0005",
    status: "sampled",
    sampled_min_mm: 0.6,
    at: #[10.0, 10.0, 0.0],
    samples: 150,
    coverage: 1.0,
    skins: #[#{ lower_face: 4, upper_face: 5, thickness_mm: 0.6 }],
    unskinned_min_mm: 20.0,
    rays_outside_skins: #{ across: 0, up: 0 },
  }
);

@@example(KernelWallRaysOutside, #{ across: 0, up: 0 });

@@example(
  KernelSupportMapPart,
  #{
    pn: "LMP-0004",
    status: "unmapped",
    reason: "the part holds no valid closed solid",
    features: #[
      #{
        id: "seat_bore",
        unresolved: "the part isn't mapped: the part holds no valid closed solid",
      }
    ],
  }
);

@@example(KernelSupportFeature, #{ id: "seat_bore", faces: #[6, 7] });

@@example(
  KernelSupportMap,
  #{
    orientation: "as-modelled",
    overhangs: #[#{ face: 7, area_mm2: 28.274333882308138 }],
    landings: #[#{ face: 2, from: #[7] }],
    unclassified: #[#{ face: 9, reason: "ambiguous" }],
    support_area_mm2: 28.274333882308138,
  }
);

@@example(KernelSupportOverhang, #{ face: 7, area_mm2: 28.274333882308138 });

@@example(KernelSupportLanding, #{ face: 2, from: #[7] });

@@example(KernelSupportUnclassified, #{ face: 9, reason: "shadowed" });

@@example(
  KernelSupportMapInput,
  #{
    operation: "support_map",
    geometry: #[
      #{
        pn: "LMP-0003",
        step: #{
          path: "/work/lamp/.benchhand/jobs/01J/kernel/build123d/parts/LMP-0003/part.step",
          sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        },
        glb: #{
          path: "/work/lamp/.benchhand/jobs/01J/kernel/build123d/parts/LMP-0003/part.glb",
          sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
        },
        source: "built",
      }
    ],
    parts: #["LMP-0003"],
    features: #{
      path: "/work/lamp/.benchhand/jobs/01J/kernel/build123d/parts/LMP-0003/features.json",
      sha256: "4444444444444444444444444444444444444444444444444444444444444444",
    },
    protect: #["seat_bore"],
    orientations: #[#{ axis: #[1, 0, 0], deg: 180 }, "as-modelled"],
    overhang_max_deg: 45,
  }
);

@@example(
  KernelSupportMapOutput,
  #{
    operation: "support_map",
    kernel: #{ name: "build123d", version: "0.9.1" },
    values: #{
      parts: #[
        #{
          pn: "LMP-0003",
          status: "mapped",
          features: #[#{ id: "seat_bore", faces: #[6, 7] }],
          maps: #[
            #{
              orientation: #{ axis: #[1, 0, 0], deg: 180 },
              overhangs: #[#{ face: 7, area_mm2: 28.274333882308138 }],
              landings: #[],
              unclassified: #[],
              support_area_mm2: 28.274333882308138,
            },
            #{
              orientation: "as-modelled",
              overhangs: #[],
              landings: #[],
              unclassified: #[],
              support_area_mm2: 0,
            }
          ],
        },
        #{
          pn: "LMP-0004",
          status: "unmapped",
          reason: "the part holds no valid closed solid",
          features: #[
            #{
              id: "seat_bore",
              unresolved: "the part isn't mapped: the part holds no valid closed solid",
            }
          ],
        }
      ],
    },
  }
);

@@example(
  KernelWallThicknessPart,
  #{ pn: "LMP-0004", status: "indeterminate", samples: 0, coverage: 0.0 }
);

@@example(
  KernelWallThicknessOutput,
  #{
    operation: "wall_thickness",
    kernel: #{ name: "build123d", version: "0.9.1" },
    values: #{
      parts: #[
        #{
          pn: "LMP-0003",
          status: "sampled",
          sampled_min_mm: 2.4,
          at: #[12.5, 0.0, 6.0],
          samples: 150,
          coverage: 1.0,
        },
        #{ pn: "LMP-0004", status: "indeterminate", samples: 0, coverage: 0.0 }
      ],
    },
  }
);

@@example(
  KernelSweepJoint,
  #{
    joint: "j-001",
    type: "revolute",
    parent: "fixed",
    child: "moving",
    axis: #[1.0, 0.0, 0.0],
    origin: #[0.0, 0.0, 0.0],
    nominal: 0.0,
    range: #[-45.0, 90.0],
  }
);

@@example(
  KernelSweepFit,
  #{
    id: "IF-001",
    kind: "fit",
    a: "moving",
    b: "fixed",
    a_region: #{ min: #[-15.0, -4.5, -4.5], max: #[15.0, 4.5, 4.5] },
  }
);

@@example(
  KernelSweepFit,
  #{
    id: "IF-011",
    kind: "fit",
    a: "bearing",
    b: "ring",
    surfaces: #{
      hole: "ring",
      hole_feature: "seat",
      shaft_feature: "outer_race",
      max_depth_mm: 0.5065,
    },
  }
);

@@example(
  KernelSweepSurfaces,
  #{
    hole: "ring",
    hole_feature: "seat",
    shaft_feature: "outer_race",
    max_depth_mm: 0.5065,
  }
);

@@example(
  KernelFitFeatures,
  #{ hole: "collar", hole_feature: "journal_bore", shaft_feature: "crush_ribs" }
);

@@example(
  KernelInterferenceFit,
  #{
    id: "IF-012",
    hole: "bearing",
    hole_feature: "bore",
    shaft_feature: "crush_ribs",
  }
);

@@example(KernelSurfaceFit, #{ id: "IF-012", resolved: true });
@@example(
  KernelSurfaceFit,
  #{
    id: "IF-011",
    resolved: true,
    ribbed: #{ ribs: 10, tip_diameter_mm: 51.5, seat_diameter_mm: 53.0 },
  }
);
@@example(KernelDiameterRange, #{ min: 51.0, max: 52.0 });
@@example(
  KernelRibbedBore,
  #{ ribs: 10, tip_diameter_mm: 51.5, seat_diameter_mm: 53.0 }
);
@@example(
  KernelWallRibs,
  #{
    features: #["bearing_seat"],
    rays: 120,
    min_mm: 0.33,
    unribbed_min_mm: 1.8,
  }
);
@@example(
  KernelWallRibs,
  #{
    features: #[],
    unresolved: #[
      #{ feature: "bearing_seat", reason: "the ribbed bore names no seat" }
    ],
    rays: 0,
    unribbed_min_mm: 0.33,
  }
);
@@example(
  KernelSurfaceFit,
  #{
    id: "IF-012",
    resolved: false,
    reason: "the bore's faces aren't coaxial cylinders of one radius",
  }
);

@@example(
  KernelSurfaceReading,
  #{ id: "IF-012", located: true, depth_mm: 0.42 }
);
@@example(KernelSurfaceReading, #{ id: "IF-012", located: false });

@@example(
  KernelSweepRun,
  #{
    joint: "j-001",
    side: "low",
    unit: "deg",
    deflection_mm: 0.05,
    samples: 46,
    left_out: #[
      #{
        id: "IF-001",
        kind: "fit",
        a: "moving",
        b: "fixed",
        a_region: #{ min: #[-15.0, -4.5, -4.5], max: #[15.0, 4.5, 4.5] },
      }
    ],
  }
);

@@example(
  KernelSweepPass,
  #{
    joint: "j-001",
    side: "low",
    unit: "deg",
    deflection_mm: 0.05,
    samples: 46,
    left_out: #[
      #{
        id: "IF-001",
        kind: "fit",
        a: "moving",
        b: "fixed",
        a_region: #{ min: #[-15.0, -4.5, -4.5], max: #[15.0, 4.5, 4.5] },
      }
    ],
    status: "pass",
    measured: 45.0,
  }
);

@@example(
  KernelSweepPass,
  #{
    joint: "j-001",
    side: "low",
    unit: "deg",
    deflection_mm: 0.05,
    samples: 46,
    left_out: #[],
    moving: #["moving"],
    engaged: #["fixed"],
    envelope: #[
      #{ min: #[-15.1, -20.3, -4.6], max: #[15.1, 4.6, 12.8] },
      #{ min: #[-15.1, -31.9, -4.6], max: #[15.1, -14.2, 24.7] }
    ],
    status: "pass",
    measured: 45.0,
  }
);

@@example(
  KernelSweepFail,
  #{
    joint: "j-001",
    side: "high",
    unit: "deg",
    deflection_mm: 0.05,
    samples: 52,
    left_out: #[
      #{
        id: "IF-001",
        kind: "fit",
        a: "moving",
        b: "fixed",
        a_region: #{ min: #[-15.0, -4.5, -4.5], max: #[15.0, 4.5, 4.5] },
      }
    ],
    status: "fail",
    reason: "sweep.collision",
    measured: 59.0,
    collision: #{
      pose: 61.0,
      a: "moving",
      b: "stop-block",
      overlap_mm3: 2.873294,
    },
  }
);

@@example(
  KernelSweepUnknown,
  #{
    joint: "j-001",
    side: "high",
    unit: "deg",
    deflection_mm: 0.05,
    samples: 130,
    left_out: #[
      #{
        id: "IF-001",
        kind: "fit",
        a: "moving",
        b: "fixed",
        a_region: #{ min: #[-15.0, -4.5, -4.5], max: #[15.0, 4.5, 4.5] },
      }
    ],
    status: "unknown",
    reason: "sweep.clearance_unbounded",
    unbounded: #[#{ a: "moving", b: "stop-block", from: 59.984375, to: 60.0 }],
  }
);

@@example(
  KernelSweepBoundary,
  #{
    joint: "j-001",
    side: "low",
    unit: "mm",
    deflection_mm: 0.05,
    samples: 41,
    left_out: #[
      #{
        id: "IF-001",
        kind: "fit",
        a: "carriage",
        b: "rail",
        a_region: #{ min: #[-10.0, -5.5, -5.5], max: #[10.0, 5.5, 5.5] },
      }
    ],
    status: "unknown",
    reason: "sweep.fit_boundary",
    boundary: #[
      #{ pose: 0.0, a: "carriage", b: "rail", `interface`: "IF-001" },
      #{ pose: 0.5, a: "carriage", b: "rail", `interface`: "IF-001" },
      #{ pose: 1.0, a: "carriage", b: "rail", `interface`: "IF-001" }
    ],
  }
);

@@example(
  KernelSweepFixed,
  #{ joint: "j-002", status: "not_applicable", reason: "fixed_joint" }
);

@@example(
  KernelJointSweepOutput,
  #{
    operation: "joint_sweep",
    kernel: #{ name: "build123d", version: "0.14.0" },
    values: #{
      subjects: #[
        #{
          joint: "j-001",
          side: "low",
          unit: "deg",
          deflection_mm: 0.05,
          samples: 46,
          left_out: #[
            #{
              id: "IF-001",
              kind: "fit",
              a: "moving",
              b: "fixed",
              a_region: #{ min: #[-15.0, -4.5, -4.5], max: #[15.0, 4.5, 4.5] },
            }
          ],
          status: "pass",
          measured: 45.0,
        },
        #{ joint: "j-002", status: "not_applicable", reason: "fixed_joint" }
      ],
    },
  }
);

@@example(
  KernelReachInterval,
  #{ from: 0.0, to: 9.984375, status: "clear", obstacles: #[] }
);

@@example(
  KernelReachInterval,
  #{
    from: 9.984375,
    to: 10.015625,
    status: "unbounded",
    obstacles: #["bracket"],
  }
);

@@example(
  KernelReachInterval,
  #{
    from: 10.015625,
    to: 10.015625,
    status: "collision",
    obstacles: #["bracket"],
  }
);

@@example(
  KernelReachInterval,
  #{
    from: 9.984375,
    to: 10.015625,
    status: "unbounded",
    obstacles: #["bracket"],
    obstacles_omitted: 2,
  }
);

@@example(
  KernelReachClearInterval,
  #{ from: 0.0, to: 50.0, status: "clear", obstacles: #[] }
);

@@example(
  KernelReachRun,
  #{
    id: "fasten-cover/0",
    base_placement: #[
      1.0,
      0.0,
      0.0,
      0.0,
      0.0,
      1.0,
      0.0,
      0.0,
      0.0,
      0.0,
      1.0,
      0.0,
      0.0,
      0.0,
      0.0,
      1.0
    ],
    envelope_mm: #{ min: #[15.5, -4.5, 24.5], max: #[24.5, 4.5, 30.0] },
  }
);

@@example(
  KernelReachWalk,
  #{
    id: "fasten-cover/0",
    base_placement: #[
      1.0,
      0.0,
      0.0,
      0.0,
      0.0,
      1.0,
      0.0,
      0.0,
      0.0,
      0.0,
      1.0,
      0.0,
      0.0,
      0.0,
      0.0,
      1.0
    ],
    envelope_mm: #{ min: #[15.5, -4.5, 24.5], max: #[24.5, 4.5, 30.0] },
    samples: 3,
    intervals: #[#{ from: 0.0, to: 2.0, status: "clear", obstacles: #[] }],
  }
);

@@example(
  KernelReachPass,
  #{
    id: "fasten-cover/0",
    base_placement: #[
      1.0,
      0.0,
      0.0,
      0.0,
      0.0,
      1.0,
      0.0,
      0.0,
      0.0,
      0.0,
      1.0,
      0.0,
      0.0,
      0.0,
      0.0,
      1.0
    ],
    envelope_mm: #{ min: #[15.5, -4.5, 24.5], max: #[24.5, 4.5, 30.0] },
    samples: 52,
    intervals: #[#{ from: 0.0, to: 50.0, status: "clear", obstacles: #[] }],
    status: "pass",
    measured: 50.0,
  }
);

@@example(
  KernelReachFail,
  #{
    id: "fasten-cover/0",
    base_placement: #[
      1.0,
      0.0,
      0.0,
      0.0,
      0.0,
      1.0,
      0.0,
      0.0,
      0.0,
      0.0,
      1.0,
      0.0,
      0.0,
      0.0,
      0.0,
      1.0
    ],
    envelope_mm: #{ min: #[15.5, -4.5, 24.5], max: #[24.5, 4.5, 30.0] },
    samples: 24,
    intervals: #[
      #{ from: 0.0, to: 9.984375, status: "clear", obstacles: #[] },
      #{
        from: 9.984375,
        to: 10.015625,
        status: "unbounded",
        obstacles: #["bracket"],
      },
      #{
        from: 10.015625,
        to: 10.015625,
        status: "collision",
        obstacles: #["bracket"],
      }
    ],
    status: "fail",
    reason: "reach.collision",
    measured: 9.984375,
    collision: #{ pose: 10.015625, obstacle: "bracket", overlap_mm3: 0.3927 },
  }
);

@@example(
  KernelReachUnbounded,
  #{
    id: "fasten-cover/0",
    base_placement: #[
      1.0,
      0.0,
      0.0,
      0.0,
      0.0,
      1.0,
      0.0,
      0.0,
      0.0,
      0.0,
      1.0,
      0.0,
      0.0,
      0.0,
      0.0,
      1.0
    ],
    envelope_mm: #{ min: #[15.5, -4.5, 24.0], max: #[24.5, 4.5, 29.5] },
    samples: 9,
    intervals: #[
      #{ from: 0.0, to: 0.015625, status: "unbounded", obstacles: #["cover"] },
      #{ from: 0.015625, to: 50.0, status: "clear", obstacles: #[] }
    ],
    status: "unknown",
    reason: "reach.clearance_unbounded",
  }
);

@@example(
  KernelReachBudget,
  #{
    id: "fasten-cover/0",
    base_placement: #[
      1.0,
      0.0,
      0.0,
      0.0,
      0.0,
      1.0,
      0.0,
      0.0,
      0.0,
      0.0,
      1.0,
      0.0,
      0.0,
      0.0,
      0.0,
      1.0
    ],
    envelope_mm: #{ min: #[15.5, -4.5, 24.5], max: #[24.5, 4.5, 30.0] },
    samples: 3,
    intervals: #[#{ from: 0.0, to: 2.0, status: "clear", obstacles: #[] }],
    status: "unknown",
    reason: "reach.budget_exceeded",
  }
);

@@example(
  KernelToolReachOutput,
  #{
    operation: "tool_reach",
    kernel: #{ name: "build123d", version: "0.14.0" },
    values: #{
      reaches: #[
        #{
          id: "fasten-cover/0",
          base_placement: #[
            1.0,
            0.0,
            0.0,
            0.0,
            0.0,
            1.0,
            0.0,
            0.0,
            0.0,
            0.0,
            1.0,
            0.0,
            0.0,
            0.0,
            0.0,
            1.0
          ],
          envelope_mm: #{ min: #[15.5, -4.5, 24.5], max: #[24.5, 4.5, 30.0] },
          samples: 52,
          intervals: #[
            #{ from: 0.0, to: 50.0, status: "clear", obstacles: #[] }
          ],
          status: "pass",
          measured: 50.0,
        }
      ],
      obstacle_sets: 1,
      samples: 52,
      budget: 20000,
    },
  }
);

@@example(
  KernelMountSide,
  #{ occurrence: "base", pn: "LMP-0001", distance_mm: 0.0 }
);

@@example(
  KernelMountMeasure,
  #{
    joint: "j-007",
    world_mm: #[3.935, 0.0, 21.5],
    parent: #{ occurrence: "base", pn: "LMP-0001", distance_mm: 0.0 },
    child: #{ occurrence: "base-bushing", pn: "LMP-0008", distance_mm: 0.0 },
  }
);

@@example(
  KernelMountDistanceOutput,
  #{
    operation: "mount_distance",
    kernel: #{ name: "cadquery", version: "2.5.2" },
    values: #{
      mounts: #[
        #{
          joint: "j-007",
          world_mm: #[3.935, 0.0, 21.4],
          parent: #{ occurrence: "base", pn: "LMP-0001", distance_mm: 0.1 },
          child: #{
            occurrence: "base-bushing",
            pn: "LMP-0008",
            distance_mm: 0.1,
          },
        }
      ],
    },
  }
);

@@example(
  KernelStepQueryOutput,
  #{
    operation: "step_query",
    kernel: #{ name: "cadquery", version: "2.5.2" },
    values: #{ bounds_mm: #{ min: #[0.0, 0.0, 0.0], max: #[40.0, 20.0, 3.0] } },
  }
);

@@example(
  KernelStepQueryOutput,
  #{
    operation: "step_query",
    kernel: #{ name: "cadquery", version: "2.5.2" },
    values: #{ distance_mm: 17.0 },
  }
);

@@example(
  KernelDiffOutput,
  #{
    operation: "diff",
    kernel: #{ name: "build123d", version: "0.9.1" },
    rows: #[
      #{
        pn: "LMP-0003",
        state: "changed",
        method: "exact",
        shared_mm3: 41250.5,
        a_only_mm3: 0.0,
        b_only_mm3: 1820.25,
      },
      #{ pn: "LMP-0010", state: "unknown", method: "unknown", reason: "budget" }
    ],
  }
);

@@example(
  KernelQueryInvalidOutput,
  #{
    operation: "step_query",
    kernel: #{ name: "cadquery", version: "2.5.2" },
    invalid: #{
      code: "kernel.query_invalid",
      message: "face 40 is not in the file, which has 18 faces",
    },
  }
);

@@example(
  KernelQueryInvalidOutput,
  #{
    operation: "diff",
    kernel: #{ name: "build123d", version: "0.9.1" },
    invalid: #{
      code: "kernel.geometry_mismatch",
      message: "the STEP of LMP-0003 on side A does not hash to its sha256",
    },
  }
);

@@example(
  KernelDrawSheetInput,
  #{
    operation: "draw_sheet",
    pn: "BRK-0001",
    step: #{
      path: "/work/bracket/out/parts/BRK-0001/part.step",
      sha256: "8888888888888888888888888888888888888888888888888888888888888888",
    },
    features: #{
      path: "/work/bracket/out/features.json",
      sha256: "9999999999999999999999999999999999999999999999999999999999999999",
    },
    drawing: #{
      type: Records.Drawing.DrawingPartDrawingType.detail,
      views: #[
        #{
          id: "front",
          kind: Records.Drawing.DrawingViewKind.orthographic,
          normal_to: "front_face",
        }
      ],
      dimensions: #[
        #{
          id: "width",
          operation: Records.Drawing.DrawingDimensionRequestOperation.width,
          features: #["front_face", "back_face"],
        }
      ],
      sheet: #{
        sizes: #[Records.Drawing.sheet_size.A4, Records.Drawing.sheet_size.A3],
        scale: "2:1",
      },
    },
    defaults: #{
      definition: "model_and_drawing",
      `projection`: Records.Drawing.DrawingProductDrawingProjection.first_angle,
      standards: #{ dimensioning: "ISO 129-1" },
      default_sheet: #{ sizes: #["A3"] },
      tolerance_policies: #{
        fdm_general: #{
          kind: "standard",
          standard: "ISO 2768-1:1989",
          class: Records.Drawing.DrawingTolerancePolicy0Class.m,
          applies_to: #["fdm"],
        },
      },
      general_tolerance_policy: "fdm_general",
    },
    title_block: #{
      title: "L-bracket 2 mm",
      material: "PETG",
      finish: "As printed; deburred",
      revision: "v0.1.0",
      date: "2026-12-23",
    },
  }
);

@@example(
  KernelSheetTitle,
  #{
    title: "L-bracket 2 mm",
    material: "PETG",
    revision: "v0.1.0",
    date: "2026-12-23",
  }
);

@@example(
  KernelSheetFit,
  #{ `interface`: "IF-001", feature: "hole", class: "H7", size_mm: 6.0 }
);

@@example(
  KernelSheetFit,
  #{
    `interface`: "IF-001",
    feature: "hole",
    size_mm: 6.0,
    lower_mm: 0.0,
    upper_mm: 0.012,
    unconfirmed: true,
  }
);

@@example(
  KernelSheetRefused,
  #{
    findings: #[
      #{
        code: "drawing.unsupported",
        message: "feature hole: thread: the sheet draws no thread until M4.15",
      }
    ],
  }
);

@@example(
  KernelDrawSheetOutput,
  #{
    operation: "draw_sheet",
    kernel: #{ name: "build123d", version: "0.14.0" },
    values: #{
      findings: #[
        #{
          code: "drawing.feature_unknown",
          message: "feature slot: features.json names no such feature of the part",
        }
      ],
    },
  }
);

@@example(
  KernelDrawSheetOutput,
  #{
    operation: "draw_sheet",
    kernel: #{ name: "build123d", version: "0.14.0" },
    values: #{
      sheet: #{
        format: "benchhand.sheet/1",
        pn: "BRK-0001",
        page: #{ size: "A3", width_mm: 420.0, height_mm: 297.0 },
        scale: "2:1",
        `projection`: "first_angle",
        font: "DejaVu Sans Mono",
        fields: #[#{ key: "scale", label: "Scale", value: "2:1" }],
        views: #[
          #{
            id: "front",
            beside: "principal",
            direction: #[0.0, -1.0, 0.0],
            up: #[0.0, 0.0, 1.0],
            origin_mm: #[100.0, 120.0],
            box: #{ x0: 100.0, y0: 60.0, x1: 180.0, y1: 120.0 },
            svg: "<svg xmlns=\"http://www.w3.org/2000/svg\"/>",
          }
        ],
        items: #[],
      },
      annotations: #{
        format: "benchhand.annotations/1",
        dimensions: #[],
        frames: #[],
        datums: #[],
        notes: #[],
      },
    },
  }
);
