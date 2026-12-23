// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// assembly.toml and assembly/<sub>.toml (design-v8.3 §2; bead bhn-yxm1r.3): keyed tables of subassemblies,
// occurrences, joints and kit lines. Ids are unique across the files; a duplicate and a cycle through parent
// or sub are unrepresentable input, which the loader refuses (M1.4), not the schema. The operations of
// ADR-0021, [[operation]], arrive in M4.8.

import "@typespec/json-schema";
import "./shared.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/project/assembly/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `project/assembly.schema.json` (version `0.1.0`) is provisional and new. Its root, `AssemblyFile`, is `assembly.toml` or `assembly/<sub>.toml` (design-v8.3 §2; bead `bhn-yxm1r.3`): keyed tables `subassembly` (`title`, `parent`, `role`), `occurrence` (`pn` or `sub`, never both, `parent`, `at`, `rot`, `role` of `product`, `kit`, `context` or `tooling`), `joint` (`type`, `parent`, `child`, `axis`, `origin`, `nominal` and `range`, each required) and `kit` (`pn`, `qty`, `note`). A duplicate id and a cycle are the loader's refusals (M1.4). ADR-0021's `[[operation]]` arrives in M4.8, so this version refuses it. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Project.Assembly;

/** Provisional: one assembly file, assembly.toml or assembly/<sub>.toml. Every table is keyed by its entity's id, so an edit touches one table. The object is closed (design-v8.3 §2) */
@summary("AssemblyFile")
@id("https://benchhand.dev/contracts/project/assembly.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model AssemblyFile {
  /** The subassemblies, by id */
  @extension("propertyNames", Project.Shared.ProjectEntityId)
  subassembly?: Record<ProjectSubassembly>;

  /** The occurrences, by id */
  @extension("propertyNames", Project.Shared.ProjectEntityId)
  occurrence?: Record<ProjectOccurrence>;

  /** The joints, by id */
  @extension("propertyNames", Project.Shared.ProjectEntityId)
  joint?: Record<ProjectJoint>;

  /** The kit lines, unplaced items that ship with the product, by id */
  @extension("propertyNames", Project.Shared.ProjectEntityId)
  kit?: Record<ProjectKitLine>;
}

/** What an occurrence is to the product: product is built and ships, kit ships with it, context is checked against and never ships, and tooling is used to build it and never ships (design-v8.3 §2) */
union ProjectRole {
  "product",
  "kit",
  "context",
  "tooling",
}

/** A subassembly */
model ProjectSubassembly {
  @minLength(1)
  title: string;

  /** The subassembly it nests in; omitted at the top */
  parent?: Project.Shared.ProjectEntityId;

  /** The role its occurrences take when they state none */
  role?: ProjectRole;
}

/** One placed instance of a part (pn) or of a subassembly (sub), never both. Its instance path joins the ids from the top with / */
@extension("oneOf", #[#{ required: #["pn"] }, #{ required: #["sub"] }])
@extension("x-keyword-order", #["oneOf", "properties"])
model ProjectOccurrence {
  pn?: Project.Shared.ProjectPartNumber;

  /** The subassembly this occurrence places */
  `sub`?: Project.Shared.ProjectEntityId;

  /** The subassembly it sits in; omitted at the top */
  parent?: Project.Shared.ProjectEntityId;

  /** The position in the parent's frame, in project units; omitted, the origin */
  at?: Project.Shared.ProjectVec3;

  /** The rotation in the parent's frame; omitted, none */
  rot?: Project.Shared.ProjectRotation;

  /** Omitted, the subassembly's role, else context for an existing part and product for any other */
  role?: ProjectRole;
}

/** A joint between two instance paths. Every field is required (design-v8.3 §2): nominal is the pose the scene is built in, and range is only its travel */
model ProjectJoint {
  type: ProjectJointType;

  /** The instance path of the parent side */
  @minLength(1)
  parent: string;

  /** The instance path of the child side */
  @minLength(1)
  child: string;

  /** The axis direction, in the parent's frame */
  axis: Project.Shared.ProjectVec3;

  /** The axis origin, in the parent's frame */
  origin: Project.Shared.ProjectVec3;

  /** The pose the scene is built in: degrees for a revolute joint, project units for a prismatic one */
  nominal: float64;

  /** The travel, [min, max] */
  @minItems(2)
  @maxItems(2)
  range: float64[];

  /** Where the child is mounted on the parent, for a fixed joint. Any other joint type, or a mount without point, is refused by the schema save check (design-v8.7 §2, O28) */
  mount?: ProjectMount;
}

/** The point of a mount, in the parent occurrence's frame */
model ProjectMount {
  point?: Project.Shared.ProjectVec3;
}

/** An unplaced item that ships, such as a spare; a placed kit item is an occurrence instead */
model ProjectKitLine {
  pn: Project.Shared.ProjectPartNumber;

  @minValue(1)
  qty: integer;

  note?: string;
}

/** A joint's kind: revolute, prismatic or fixed */
union ProjectJointType {
  "revolute",
  "prismatic",
  "fixed",
}

@@example(
  AssemblyFile,
  #{
    occurrence: #{
      `ring-elbow`: #{
        pn: "LMP-0011",
        parent: "arm_sub",
        at: #[160, -11.005, 40],
        rot: #{ axis: #[1, 0, 0], deg: 90 },
      },
    },
  }
);
