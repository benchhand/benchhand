// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// cad-app/document-export: its params and result, and what a request carries in `input` and a result in `output`. Part of provider/protocol: protocol.tsp imports it, in order.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

namespace Provider.Protocol;

union CadAppDocumentExportParams {
  HookParamsBase,
}

union CadAppDocumentExportResult {
  HookResultBase,
}

// ---- cad-app/document-export (design-v8.7 §22, O26, C-63) ---------------------------------------------------
// The FreeCAD document of a build. The params and result stay the hook-base unions, as every hook's do, and the
// definitions below are what a request carries in `input` and a result in `output`. The provider writes the
// document at `outDir/cad/<project>.FCStd`, a destination by rule as the kernel's are, and a second FreeCAD job
// reads the saved file back into `output`. Every string and array has a maximum, with the kernel's counts: at most
// 5,000 parts, 5,000 occurrences, 1,000 subassemblies and 5,000 joints.

/** The project's name: the basename of the project path that the version's manifest recorded at save, used verbatim, except that a root project, whose path is `.` and has no basename, is named from its project id. It is the document's Label and the stem of its file name, `cad/<project>.FCStd`, so it is one path segment, as `store/location`'s project path is made of: no `/`, no control character (U+0000 to U+001F, U+007F), and not `.` or `..`. Any other character, such as `:` in `lamp:rev-b`, is kept */
@minLength(1)
@maxLength(128)
@pattern("^[^/\\u0000-\\u001f\\u007f]+$")
@extension("not", #{ pattern: "^\\.{1,2}$" })
scalar CadAppProjectName extends string;

/** A version name, such as 0.1.0 or 2.0.0-quiet.1 */
@minLength(1)
@maxLength(64)
@pattern("^[0-9A-Za-z][0-9A-Za-z.+-]*$")
scalar CadAppVersionName extends string;

/** A full git commit id: 40 lowercase hex digits, or 64 in a SHA-256 repository */
@pattern("^[0-9a-f]{40}([0-9a-f]{24})?$")
@extension("not", #{ pattern: "[\\u0000-\\u001f\\u007f]" })
scalar CadAppCommitId extends string;

/** The id of a subassembly, an occurrence or a joint: a lower-case project entity id of at most 64 characters */
@maxLength(64)
@pattern("^[a-z][a-z0-9_-]*$")
scalar CadAppEntityId extends string;

/** An instance path: the occurrence ids from the top joined with / */
@minLength(1)
@maxLength(4096)
@pattern("^[a-z][a-z0-9_-]*(/[a-z][a-z0-9_-]*)*$")
scalar CadAppInstancePath extends string;

/** An object's Label in the document, such as `LMP-0001 Base plate and pivot boss`: a part number, a space and a title fit, and so does a subassembly's id (64), a space and its title (200), which is 265 */
@minLength(1)
@maxLength(265)
scalar CadAppObjectLabel extends string;

/** A FreeCAD type id, such as App::Part */
@maxLength(128)
@pattern("^[A-Za-z][A-Za-z0-9_]*::[A-Za-z][A-Za-z0-9_]*$")
scalar CadAppTypeId extends string;

/** A point or direction [x, y, z], in mm */
@minItems(3)
@maxItems(3)
model CadAppVec3 is float64[];

/** A rotation by deg degrees about axis */
model CadAppRotation {
  axis: CadAppVec3;
  deg: float64;
}

/** The version the document is built from */
model CadAppDocumentVersion {
  name: CadAppVersionName;
  commit: CadAppCommitId;
}

/** A part's material: its name and its density in g/cm3 */
model CadAppDocumentMaterial {
  name: KernelLabel;

  @minValueExclusive(0)
  density_g_cm3: float64;
}

/** One part of the scene, by part number: its title, how it is sourced, its material and its STEP */
model CadAppDocumentPart {
  pn: KernelPartNumber;
  title: KernelLabel;
  supply: "make" | "buy" | "existing";

  /** Omitted when the record gives the part none */
  material?: CadAppDocumentMaterial;

  /** The part's STEP, built or reused, which the provider reads and never writes */
  step: KernelAbsPath;
}

/** One subassembly: its id, its title and the subassembly it nests in, omitted at the top */
model CadAppDocumentSubassembly {
  id: CadAppEntityId;
  title: KernelLabel;
  parent?: CadAppEntityId;
}

/** One placed instance of a part (pn) or of a subassembly (sub), never both, at its nominal pose in its parent's frame */
@extension("oneOf", #[#{ required: #["pn"] }, #{ required: #["sub"] }])
@extension("x-keyword-order", #["oneOf", "properties"])
model CadAppDocumentOccurrence {
  id: CadAppEntityId;
  pn?: KernelPartNumber;
  `sub`?: CadAppEntityId;

  /** The subassembly it sits in; omitted at the top */
  parent?: CadAppEntityId;

  at: CadAppVec3;
  rot: CadAppRotation;
  role: "product" | "kit" | "context" | "tooling";
}

/** One joint between two instance paths, as the record has it */
model CadAppDocumentJoint {
  id: CadAppEntityId;
  type: "revolute" | "prismatic" | "fixed";
  parent: CadAppInstancePath;
  child: CadAppInstancePath;
  axis: CadAppVec3;
  origin: CadAppVec3;

  /** The pose the scene is built in: degrees for a revolute joint, mm for a prismatic one */
  nominal: float64;

  /** The travel, [min, max] */
  @minItems(2)
  @maxItems(2)
  range: float64[];
}

/**
 * What a `cad-app/document-export` request carries in `input`: the scene of one version, from which the provider
 * writes the FreeCAD document at `outDir/cad/<project>.FCStd` (design-v8.7 §22). The host checks `input` against
 * this definition before it sends the request. That every reference names an entity of the input is a host rule,
 * not a schema rule.
 */
model CadAppDocumentExportInput {
  project: CadAppProjectName;
  version: CadAppDocumentVersion;

  /** The parts of the scene, unique by pn */
  @minItems(1)
  @maxItems(5000)
  parts: CadAppDocumentPart[];

  @maxItems(1000)
  subassemblies: CadAppDocumentSubassembly[];

  @maxItems(5000)
  occurrences: CadAppDocumentOccurrence[];

  @maxItems(5000)
  joints: CadAppDocumentJoint[];
}

/** A 4×4 row-major matrix, in mm, as an `ExportTreeLeaf`'s placement is */
@minItems(16)
@maxItems(16)
model CadAppMatrix4 is float64[];

/** A bounding box [xmin, ymin, zmin, xmax, ymax, zmax], in mm */
@minItems(6)
@maxItems(6)
model CadAppBounds is float64[];

/** What a joint's reference names, as the readback reads it: the Label of the reference's object, the App::Link of the first occurrence of the joint's instance path, then the Label of each object its subname names, in order: the Assembly of each subassembly that no occurrence places and the link of each later occurrence of the path. A reference to an occurrence of the top is its link's Label alone. At most 257 occurrences of a path, with the nesting ceiling of 256, and the 1,000 subassemblies between them */
@minItems(1)
@maxItems(1257)
model CadAppDocumentReference is CadAppObjectLabel[];

/**
 * The properties of a read-back object that the readback reports. `Visibility` is every object's. The others are
 * the object kinds' own and are omitted from any other: an App::Link has `LinkedObject` and `Placement`, an
 * Assembly and an App::Part have a `Placement`, a Part::Feature has its `Placement`, its `ShapeType` and, when it holds a shape, its `BoundBox`, and the
 * solid of a part with a material has `Material`. A joint of the `Joints` group has `JointType`, its references, its
 * frames and its eight limit properties, and a grounded joint has `ObjectToGround`. A construction frame, an
 * `App::Placement` of the `Construction` group, has its `Placement`; a group (`App::DocumentObjectGroup`) has only
 * `Visibility` (M4.20).
 */
model CadAppDocumentProperties {
  /** Whether the object is shown */
  Visibility: boolean;

  /** An App::Link's linked object: its Label */
  LinkedObject?: CadAppObjectLabel;

  /** The Placement of an App::Link, an Assembly, an App::Part, a Part::Feature or a construction frame, as a matrix in its parent's frame: the document's own, so a shifted Assembly, or a solid moved inside its App::Part, reads as shifted. A construction frame's is its joint's frame in world coordinates, as the `Construction` group sits at the document's root */
  Placement?: CadAppMatrix4;

  /** A Part::Feature's shape type, as FreeCAD reports it of the shape the feature holds: `Solid` for a solid, `Null` for a feature that holds no shape */
  ShapeType?:
    | "Null"
    | "Compound"
    | "CompSolid"
    | "Solid"
    | "Shell"
    | "Face"
    | "Wire"
    | "Edge"
    | "Vertex";

  /** A Part::Feature's bounding box, in mm and in the frame of its App::Part: the box of the geometry of the shape the feature holds, without the shape's triangulation and without its tolerance (FreeCAD's `optimalBoundingBox(False, False)`). A translation that is baked into the shape leaves its `Placement`, shape type and volume as they were, and moves this. Omitted when the feature holds no shape or a shape with no extent. A check of the geometry treats an omitted box as a mismatch */
  BoundBox?: CadAppBounds;

  /** A solid's material: the name and the density that the document holds, as FreeCAD stores no material card of a name of its own */
  Material?: CadAppDocumentMaterial;

  /** A joint's type, as FreeCAD 1.1's Assembly names it: the record's `revolute` is `Revolute`, `prismatic` is `Slider` and `fixed` is `Fixed` (design-v8.7 §22, M4.19). Only a joint of the `Joints` group has it, and so the joint's references, frames and limits below */
  JointType?:
    | "Fixed"
    | "Revolute"
    | "Cylindrical"
    | "Slider"
    | "Ball"
    | "Distance"
    | "Parallel"
    | "Perpendicular"
    | "Angle"
    | "RackPinion"
    | "Screw"
    | "Gears"
    | "Belt";

  /** What the joint's first reference names: the joint's `parent` instance. Omitted when a subname of the reference names an element or an object the document lacks, or when its subnames differ */
  Reference1?: CadAppDocumentReference;

  /** What the joint's second reference names: the joint's `child` instance, omitted as `Reference1` is */
  Reference2?: CadAppDocumentReference;

  /** The joint's first coordinate system in world coordinates, as a 4×4 row-major matrix in mm: its `Placement1`, which FreeCAD holds in the frame of `Reference1`'s object, composed with that object's global placement, as FreeCAD's Assembly composes it. The joint turns about, or slides along, its +Z. Omitted when the reference names no object */
  Frame1?: CadAppMatrix4;

  /** The joint's second coordinate system in world coordinates, from `Placement2` and `Reference2`, as `Frame1` is */
  Frame2?: CadAppMatrix4;

  /** Whether the joint is suppressed. A suppressed joint constrains nothing though it keeps every other value, so the document's joints are all `false` */
  Suppressed?: boolean;

  /** Whether the joint's first coordinate system is detached, so FreeCAD never recomputes `Placement1` from the reference's geometry. The document's joints are all `true` */
  Detach1?: boolean;

  /** Whether the joint's second coordinate system is detached, as `Detach1` is for the first */
  Detach2?: boolean;

  /** Whether the joint's lower angle limit is enabled */
  EnableAngleMin?: boolean;

  /** Whether the joint's upper angle limit is enabled */
  EnableAngleMax?: boolean;

  /** Whether the joint's lower length limit is enabled */
  EnableLengthMin?: boolean;

  /** Whether the joint's upper length limit is enabled */
  EnableLengthMax?: boolean;

  /** The joint's lower angle limit, in degrees from the pose the document is built in */
  AngleMin?: float64;

  /** The joint's upper angle limit, in degrees from the pose the document is built in */
  AngleMax?: float64;

  /** The joint's lower length limit, in mm from the pose the document is built in */
  LengthMin?: float64;

  /** The joint's upper length limit, in mm from the pose the document is built in */
  LengthMax?: float64;

  /** A grounded joint's object: the Label of the App::Link it grounds */
  ObjectToGround?: CadAppObjectLabel;
}

/**
 * What the document says of itself, as the readback reads it: the version name and commit of `Meta`'s
 * `benchhand.version` and `benchhand.version_commit`, `benchhand.status` (DRAFT), the document's `CreatedBy` and its
 * `Comment`. The values are as read, so a document whose stamp was changed reads as it is.
 */
model CadAppDocumentMeta {
  @maxLength(64)
  version: string;

  @maxLength(64)
  versionCommit: string;

  @maxLength(64)
  status: string;

  @maxLength(64)
  createdBy: string;

  @maxLength(256)
  comment: string;
}

/** One object of the read-back document: its Label, its type, the Label of the object it sits in, null at the document's root, and its reported properties */
model CadAppDocumentObject {
  label: CadAppObjectLabel;
  typeId: CadAppTypeId;
  parent: CadAppObjectLabel | null;
  properties: CadAppDocumentProperties;
}

/**
 * What a `cad-app/document-export` result carries in `output`: the document's object tree, as a second FreeCAD job
 * read it back from the saved file. FreeCAD's own origin features of an App::Part or an Assembly, which it makes with the object,
 * are left out, and the objects are sorted by Label. A `pass` lists the document as an artifact with role
 * `document` and sets `nondeterministic`, because FreeCAD stamps each save with a fresh Uid and time. An input the
 * provider can't export, such as a part whose STEP isn't a readable file, is `unknown` with no `output`.
 */
model CadAppDocumentExportOutput {
  /** The document's Label */
  label: CadAppProjectName;

  /** What the document says of itself. The FreeCAD provider always reads it back; it is optional so that a result of 2.2.0, which had none, still validates, and the core's expected tree always has it, so a result without it doesn't match */
  meta?: CadAppDocumentMeta;

  @maxItems(100000)
  objects: CadAppDocumentObject[];

  /** The sha256 of the bytes the export job saved, which the readback job checks before it reads this tree from them, so a file changed between the two jobs gives no tree. The FreeCAD provider always reports it, and lists a document only when the artifact it publishes has these bytes; the core credits a document only when its verified artifact's sha256 is this one. It is optional so that a result of 2.12.0, which had none, still validates, and a result without it is never credited */
  sha256?: Sha256;
}

@@example(CadAppRotation, #{ axis: #[1, 0, 0], deg: 90 });

@@example(
  CadAppDocumentVersion,
  #{ name: "0.1.0", commit: "3f2a9c1e7b5d4086a1c2e3f4051627384950a1b2" }
);

@@example(CadAppDocumentMaterial, #{ name: "PETG", density_g_cm3: 1.27 });

@@example(
  CadAppDocumentPart,
  #{
    pn: "LMP-0004",
    title: "Lamp head",
    supply: "buy",
    step: "/work/lamp/out/parts/LMP-0004/part.step",
  }
);

@@example(
  CadAppDocumentSubassembly,
  #{ id: "arm_sub", title: "Arm", parent: "frame_sub" }
);

@@example(
  CadAppDocumentOccurrence,
  #{
    id: "arm",
    `sub`: "arm_sub",
    at: #[160, -11.005, 40],
    rot: #{ axis: #[1, 0, 0], deg: 90 },
    role: "product",
  }
);

@@example(
  CadAppDocumentJoint,
  #{
    id: "j-003",
    type: "revolute",
    parent: "arm/elbow",
    child: "head",
    axis: #[0, 1, 0],
    origin: #[160, 0, 40],
    nominal: 0,
    range: #[-45, 45],
  }
);

@@example(CadAppDocumentProperties, #{ Visibility: false });

@@example(
  CadAppDocumentMeta,
  #{
    version: "0.1.0",
    versionCommit: "3f2a9c1e7b5d4086a1c2e3f4051627384950a1b2",
    status: "DRAFT",
    createdBy: "benchhand",
    comment: "DRAFT, NOT APPROVED",
  }
);

@@example(
  CadAppDocumentObject,
  #{
    label: "LMP-0004 solid",
    typeId: "Part::Feature",
    parent: "LMP-0004 Lamp head",
    properties: #{
      Visibility: true,
      Placement: #[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
      ShapeType: "Solid",
    },
  }
);

@@example(
  CadAppDocumentObject,
  #{
    label: "j-003 revolute",
    typeId: "App::FeaturePython",
    parent: "Joints",
    properties: #{
      Visibility: true,
      JointType: "Revolute",
      Reference1: #["upper-link"],
      Reference2: #["head"],
      Frame1: #[1, 0, 0, 360, 0, 0, 1, 0, 0, -1, 0, 40, 0, 0, 0, 1],
      Frame2: #[1, 0, 0, 360, 0, 0, 1, 0, 0, -1, 0, 40, 0, 0, 0, 1],
      Suppressed: false,
      Detach1: true,
      Detach2: true,
      EnableAngleMin: true,
      EnableAngleMax: true,
      EnableLengthMin: false,
      EnableLengthMax: false,
      AngleMin: -45,
      AngleMax: 45,
      LengthMin: 0,
      LengthMax: 0,
    },
  }
);

@@example(
  CadAppDocumentExportInput,
  #{
    project: "lamp-fdm",
    version: #{
      name: "0.1.0",
      commit: "3f2a9c1e7b5d4086a1c2e3f4051627384950a1b2",
    },
    parts: #[
      #{
        pn: "LMP-0001",
        title: "Base plate and pivot boss",
        supply: "make",
        material: #{ name: "PETG", density_g_cm3: 1.27 },
        step: "/work/lamp/out/parts/LMP-0001/part.step",
      }
    ],
    subassemblies: #[],
    occurrences: #[
      #{
        id: "base",
        pn: "LMP-0001",
        at: #[0, 0, 0],
        rot: #{ axis: #[0, 0, 1], deg: 0 },
        role: "product",
      }
    ],
    joints: #[],
  }
);

@@example(
  CadAppDocumentExportOutput,
  #{
    label: "lamp-fdm",
    meta: #{
      version: "0.1.0",
      versionCommit: "3f2a9c1e7b5d4086a1c2e3f4051627384950a1b2",
      status: "DRAFT",
      createdBy: "benchhand",
      comment: "DRAFT, NOT APPROVED",
    },
    objects: #[
      #{
        label: "Assembly",
        typeId: "Assembly::AssemblyObject",
        parent: null,
        properties: #{
          Visibility: true,
          Placement: #[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        },
      },
      #{
        label: "LMP-0001 Base plate and pivot boss",
        typeId: "App::Part",
        parent: null,
        properties: #{
          Visibility: false,
          Placement: #[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        },
      },
      #{
        label: "LMP-0001 solid",
        typeId: "Part::Feature",
        parent: "LMP-0001 Base plate and pivot boss",
        properties: #{
          Visibility: true,
          Placement: #[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
          ShapeType: "Solid",
          Material: #{ name: "PETG", density_g_cm3: 1.27 },
        },
      },
      #{
        label: "base",
        typeId: "App::Link",
        parent: "Assembly",
        properties: #{
          Visibility: true,
          LinkedObject: "LMP-0001 Base plate and pivot boss",
          Placement: #[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        },
      }
    ],
    sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
  }
);
