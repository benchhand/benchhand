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
@extension("x-version", "0.1.0")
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

/** A node of the tree: a subassembly instance, or the root. `hidden` is the tree's own flag, as the STEP file marks it */
model GlbGroupMark {
  kind: "group";

  /** The subassembly id, or the name of the root */
  @minLength(1)
  @maxLength(64)
  key: string;

  hidden: boolean;
}

/** One occurrence of a part: its part number, its instance path, its role, and whether it starts hidden, which is true for a leaf under a hidden node */
model GlbOccurrenceMark {
  kind: "occurrence";
  pn: Project.Shared.ProjectPartNumber;

  /** The instance path of the occurrence: the ids of the occurrences that place its subassemblies, then its own, joined with / */
  @minLength(1)
  @maxLength(16704)
  @pattern("^[a-z][a-z0-9_-]{0,63}(/[a-z][a-z0-9_-]{0,63})*$")
  occurrence: string;

  role: GlbRole;
  hidden: boolean;
}

/** A joint frame: the joint it belongs to, and whether it starts hidden */
model GlbJointMark {
  kind: "joint";
  joint: Project.Shared.ProjectEntityId;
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
@@example(GlbMark, #{ kind: "joint", joint: "j-003", hidden: true });
