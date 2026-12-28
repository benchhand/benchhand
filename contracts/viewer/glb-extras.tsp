// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The `extras.benchhand` object of a node of the product and scene GLB (design-v8.8 M6.3a; bead bhn-bn3w.9.9).
// The kernel's assemble stage writes it (providers/kernel/src/benchhand_kernel/assembly_glb.py) and the viewer
// reads it (ui/viewer), each from the model and the type generated from this contract, so neither side keeps a copy.

import "@typespec/json-schema";
import "../project/shared.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/viewer/glb-extras/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `viewer/glb-extras.schema.json` 0.2.0 makes a `joint` mark the whole joint (design-v8.8 M6.3b; bead `bhn-bn3w.9.10`): its `type`, the instance paths of its `parent` and `child`, its `axis` and `origin` in the parent's frame, its `nominal` and its `range`, each as the record has it, so the viewer poses the child's occurrences from the mark alone. The assemble stage writes one for each joint of the scene, on a node under the hidden `[Joints]` group of the scene GLB.
        Migration note: none, because no GLB held a joint mark before 0.2.0 and nothing reads a stored GLB's marks back: each build writes its own.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `viewer/glb-extras.schema.json` (version `0.1.0`) is provisional and new (design-v8.8 M6.3a; bead `bhn-bn3w.9.9`). Its root, `GlbMark`, is the `extras.benchhand` object of one node of the GLB the kernel's assemble stage writes. It holds one of three marks, told apart by `kind`: a `group` for a node of the tree, with its `key` and `hidden`; an `occurrence` for a placed part, with its `pn`, `occurrence` (the instance path), `role` and `hidden`; and a `joint` for a joint frame, with its `joint` and `hidden`. A `role` is one of `make`, `buy`, `existing`, `context`, `tooling` and `construction`.
        Migration note: none, because nothing reads a stored GLB's marks back: each build writes its own. A mark that the kernel wrote before this contract had no `role`.
        """,
    }
  ]
)
namespace Viewer.GlbExtras;

/** Provisional: the `extras.benchhand` object of one node of the product or scene GLB. The viewer shows, hides and isolates occurrences by their role, and starts each one hidden when its mark says `hidden`. The object is closed */
@summary("GlbMark")
@id("https://benchhand.dev/contracts/viewer/glb-extras.schema.json")
@oneOf
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
union GlbMark {
  GlbGroupMark,
  GlbOccurrenceMark,
  GlbJointMark,
}

/** What an occurrence is to a viewer: a make or a buy part that ships, an existing part, context that is checked against and never ships, tooling that builds the product and never ships, or a construction item such as a joint frame */
union GlbRole {
  "make",
  "buy",
  "existing",
  "context",
  "tooling",
  "construction",
}

/** A joint's kind, as the record has it: revolute, prismatic or fixed */
union GlbJointType {
  "revolute",
  "prismatic",
  "fixed",
}

/** A node of the tree: a subassembly instance, or the root. `hidden` is the tree's own flag, as the STEP file marks it */
model GlbGroupMark {
  kind: "group";

  /** The subassembly id, or the name of the root */
  @minLength(1)
  @maxLength(64)
  key: string;

  hidden: boolean;
}

/** The instance path of an occurrence: the ids of the occurrences that place its subassemblies, then its own, joined with / */
@minLength(1)
@maxLength(16704)
@pattern("^[a-z][a-z0-9_-]{0,63}(/[a-z][a-z0-9_-]{0,63})*$")
scalar GlbInstancePath extends string;

/** One occurrence of a part: its part number, its instance path, its role, and whether it starts hidden, which is true for a leaf under a hidden node */
model GlbOccurrenceMark {
  kind: "occurrence";
  pn: Project.Shared.ProjectPartNumber;

  /** The instance path of the occurrence: the ids of the occurrences that place its subassemblies, then its own, joined with / */
  occurrence: GlbInstancePath;

  role: GlbRole;
  hidden: boolean;
}

/** A joint frame, as the record has the joint: its kind, its parent's and its child's instance paths, its axis and its origin in the parent occurrence's frame, in mm, the pose the scene is built in, `nominal`, and its travel, `range`, [min, max]; degrees for a revolute joint, mm for a prismatic one. A viewer turns or slides the child's occurrences, and those that ride on them, about the axis through the origin by a value less `nominal`, within `range`. `hidden` is true under the hidden `[Joints]` group */
model GlbJointMark {
  kind: "joint";
  joint: Project.Shared.ProjectEntityId;
  type: GlbJointType;
  parent: GlbInstancePath;
  child: GlbInstancePath;
  axis: Project.Shared.ProjectVec3;
  origin: Project.Shared.ProjectVec3;
  nominal: float64;

  @minItems(2)
  @maxItems(2)
  range: float64[];

  hidden: boolean;
}

@@example(GlbMark, #{ kind: "group", key: "product", hidden: false });
@@example(
  GlbMark,
  #{
    kind: "occurrence",
    pn: "LMP-0008",
    occurrence: "base-bushing",
    role: "buy",
    hidden: false,
  }
);
@@example(
  GlbMark,
  #{
    kind: "joint",
    joint: "j-003",
    type: "revolute",
    parent: "upper-link",
    child: "head",
    axis: #[0, 1, 0],
    origin: #[360, 0, 40],
    nominal: 0,
    range: #[-45, 45],
    hidden: true,
  }
);
