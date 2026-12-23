// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../common/quantity.tsp";
import "./assembly.tsp";
import "./common.tsp";
import "./part.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/annotations/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `record/annotations.schema.json` (version `0.2.0`) is provisional. Its root, `AnnotationEdits`, is `design/annotations.yaml`, the user's annotation edits (spec 005, FR-034 to FR-042 and FR-084; critique C7). The file is optional, and a record without it is valid (FR-042). The root requires `record_version` and `sets`, a map from a subject to that subject's edits. A subject is a part number or a subassembly id. An edit set holds at least one entry kind, and each kind is a list of edits:
        
        - `groups`
        - `callouts`
        - `materials`
        - `finishes`
        - `notes`
        - `welds`
        - `assembly_steps`
        
        Every edit requires `id`, a `record/common` `semantic_id`, and `op`:
        
        - `add` requires `entry` and refuses `key`.
        - `replace` requires `key` and `entry`.
        - `remove` requires `key` and refuses `entry`.
        
        Each kind has its own key:
        
        - a group's `id`
        - a callout's `target`
        - a material's `body`
        - a finish's `target`
        - a weld's `joint`
        - an assembly step's `step`
        
        A note takes `op` `add` only. The entries:
        
        - A `group` holds `id`, `kind`, and `members`, each a `record/assembly` `part_ref`. The kind is `subassembly`, `sourcing`, `reference` or `construction`.
        - A sourcing group requires `sourcing`, and any other group refuses it. `sourcing.make_buy` refers to `record/part`'s `make_buy`. `sourcing.purchased_class` refers to `record/part`'s `purchased_class`, and needs `make_buy` `buy`. The contract copies neither.
        - A `callout` holds `target` and `label`. The target is a `PN` with an optional `feature`, a `record/common` `target`. A feature comes with its `feature_kind`: `hole`, `thread`, `slot`, `fit` or `sealing_face`.
        - A callout's `label` requires `PN`, `name`, `material` and `finish`.
        - A `material` holds `body`, a `PN` with an optional `component`, and `material`.
        - A `finish` holds `target`, a `PN` with an optional `feature`. It holds either a `roughness` or a named `process`. The roughness is a `common/quantity` `quantity` with `x-dimension` `length`.
        - A `note` holds `scope`, `set` or one `group`, and `text`.
        - A `weld` holds `joint`, an interface id or a `record/assembly` joint id, and its `callout` text.
        - An `assembly_step` holds `number`, from 1, and `step`, a `record/common` `assembly_operation_id`. It also holds `adds` and `fasteners`. Each fastener is an occurrence with an optional `torque` with `x-dimension` `torque`.
        
        The `$defs` entry `AnnotationSet` is the derived set of one subject. Phase 4's tools build it, and the record never stores it (FR-041). It requires `subject` and all seven lists, which may be empty. Each entry requires `origin`, `derived` or `edited`, and its `entry`. An edited entry requires `edit`, the id of the edit that made it, and a derived entry refuses one. The set leaves out an entry that an edit removed.
        
        The schema can't state that an edit id appears once in its set. Validation refuses a repeat as `annotations.duplicate_id`. Validation also checks each edit against the record. A part, occurrence, feature, interface, joint or assembly step that an edit names and the record doesn't hold is `annotations.dangling_reference`, and the edit stays in the file. A material or label material that differs from the part record's is `annotations.material_mismatch`. A restated torque that differs from its assembly step's is `annotations.torque_mismatch`. A group member whose sourcing or role belongs in another group is `annotations.group_member`, and a callout kind the record doesn't give the feature is `annotations.callout_kind`. A replace or remove whose key no derived entry holds is `annotations.orphan_edit`, a warning, once the Phase 4 tools pass the derived set. Spec 005 owns the contract. Migration note: none, because no file of this shape existed before.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/annotations.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Records.Annotations;

/** Provisional: the user's annotation edits, design/annotations.yaml (spec 005, FR-034 to FR-042 and FR-084). The file is optional, and a record without it is valid. It holds only what the user edited, per subject: a part number or a subassembly id. The tools derive the annotation set (AnnotationSet) and never store it here. Each edit carries an id, unique in its subject's set, and an op: add keeps a new entry on every derivation, replace replaces the derived entry that its key names, and remove hides it. A note is added only. Validation checks that each edit id appears once in its set, which the schema can't */
@summary("benchhand annotation edits (design/annotations.yaml), provisional")
@id("https://benchhand.dev/contracts/record/annotations.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
model AnnotationEdits {
  record_version: Common.record_version;

  /** Each subject's edits, by its part number or subassembly id */
  @minProperties(1)
  @extension("propertyNames", annotation_subject)
  @extension(
    "x-keyword-order",
    #["minProperties", "propertyNames", "additionalProperties"]
  )
  sets: Record<edit_set>;
}

/** What an annotation set belongs to: a part, by its number, or an assembly, by its subassembly id */
union annotation_subject {
  Common.pn,
  Assembly.subassembly_id,
}

/** One subject's edits, by entry kind. An edit id appears once across all of them */
@extension("minProperties", 1)
model edit_set {
  @minItems(1) groups?: group_edit[];
  @minItems(1) callouts?: callout_edit[];
  @minItems(1) materials?: material_edit[];
  @minItems(1) finishes?: finish_edit[];
  @minItems(1) notes?: note_edit[];
  @minItems(1) welds?: weld_edit[];
  @minItems(1) assembly_steps?: assembly_step_edit[];
}

/** What an edit does: add a new entry, replace the derived entry its key names, or remove that entry */
union edit_op {
  "add",
  "replace",
  "remove",
}

// The key and entry each op needs: add holds an entry and no key, replace a key and an entry, remove a key
// and no entry.
const edit_op_rules = #[
  #{
    `if`: #{
      `x-keyword-order`: #["properties", "required"],
      properties: #{ `op`: #{ `const`: "add" } },
      required: #["op"],
    },
    then: #{ required: #["entry"], not: #{ required: #["key"] } },
  },
  #{
    `if`: #{
      `x-keyword-order`: #["properties", "required"],
      properties: #{ `op`: #{ `const`: "replace" } },
      required: #["op"],
    },
    then: #{ required: #["key", "entry"] },
  },
  #{
    `if`: #{
      `x-keyword-order`: #["properties", "required"],
      properties: #{ `op`: #{ `const`: "remove" } },
      required: #["op"],
    },
    then: #{ required: #["key"], not: #{ required: #["entry"] } },
  }
];

/** An edit of a group; its key is the group's id */
@extension("allOf", edit_op_rules)
model group_edit {
  id: Common.semantic_id;
  `op`: edit_op;
  key?: Common.semantic_id;
  entry?: group;
}

/** An edit of a callout; its key is the callout's target */
@extension("allOf", edit_op_rules)
model callout_edit {
  id: Common.semantic_id;
  `op`: edit_op;
  key?: callout_target;
  entry?: callout;
}

/** An edit of a body's material; its key is the body */
@extension("allOf", edit_op_rules)
model material_edit {
  id: Common.semantic_id;
  `op`: edit_op;
  key?: material_body;
  entry?: material;
}

/** An edit of a surface finish; its key is the finish's target */
@extension("allOf", edit_op_rules)
model finish_edit {
  id: Common.semantic_id;
  `op`: edit_op;
  key?: finish_target;
  entry?: finish;
}

/** A note the user adds. A note is added only, so it has no key */
model note_edit {
  id: Common.semantic_id;
  `op`: "add";
  entry: note;
}

/** An edit of a weld callout; its key is the weld's joint */
@extension("allOf", edit_op_rules)
model weld_edit {
  id: Common.semantic_id;
  `op`: edit_op;
  key?: weld_joint;
  entry?: weld;
}

/** An edit of an assembly step; its key is the step's assembly step id */
@extension("allOf", edit_op_rules)
model assembly_step_edit {
  id: Common.semantic_id;
  `op`: edit_op;
  key?: Common.assembly_operation_id;
  entry?: assembly_step;
}

/** What a group gathers: a subassembly, a sourcing group (make, buy or existing), reference geometry or construction geometry */
union group_kind {
  "subassembly",
  "sourcing",
  "reference",
  "construction",
}

/** A group of parts and occurrences. A sourcing group, and only one, states its sourcing. Validation checks that fasteners and purchased hardware are in the buy group, and reference and construction geometry in their own group */
@extension(
  "if",
  #{
    `x-keyword-order`: #["properties", "required"],
    properties: #{ kind: #{ `const`: "sourcing" } },
    required: #["kind"],
  }
)
@extension("then", #{ required: #["sourcing"] })
@extension("else", #{ not: #{ required: #["sourcing"] } })
@extension("x-keyword-order", #["if", "then", "else", "properties"])
model group {
  id: Common.semantic_id;
  kind: group_kind;
  sourcing?: group_sourcing;

  /** The parts and occurrences in the group */
  @minItems(1)
  members: Assembly.part_ref[];
}

/** A sourcing group's sourcing: record/part's make_buy and, for buy only, its purchased-part class. Both refer to record/part, which defines them */
@extension("if", #{ required: #["purchased_class"] })
@extension("then", #{ properties: #{ make_buy: #{ `const`: "buy" } } })
@extension("x-keyword-order", #["if", "then", "properties"])
model group_sourcing {
  @extension("allOf", #[#{ $ref: "part.schema.json#/properties/make_buy" }])
  make_buy: unknown;

  purchased_class?: Part.purchased_class;
}

/** A feature a callout may target */
union callout_feature_kind {
  "hole",
  "thread",
  "slot",
  "fit",
  "sealing_face",
}

/** What a callout points at: a part, or a feature of it of a kind a callout may target */
@extension(
  "dependentRequired",
  #{ feature: #["feature_kind"], feature_kind: #["feature"] }
)
model callout_target {
  PN: Common.pn;
  feature?: Common.target;
  feature_kind?: callout_feature_kind;
}

/** A callout's label: the part's number, name, material and finish */
model callout_label {
  PN: Common.pn;
  name: Common.nonblank_text;
  material: Common.nonblank_text;
  finish: Common.nonblank_text;
}

model callout {
  target: callout_target;
  label: callout_label;
}

/** A body: a part, or a component of it */
model material_body {
  PN: Common.pn;
  component?: Common.semantic_id;
}

/** A body's material, as the record states it. Validation checks that it is the record's material */
model material {
  body: material_body;
  material: Common.nonblank_text;
}

/** What a finish applies to: a part, or a face of it */
model finish_target {
  PN: Common.pn;
  feature?: Common.target;
}

/** A surface finish: a roughness, or a named process */
@extension(
  "oneOf",
  #[
    #{ required: #["roughness"], not: #{ required: #["process"] } },
    #{ required: #["process"], not: #{ required: #["roughness"] } }
  ]
)
@extension("x-keyword-order", #["oneOf", "properties"])
model finish {
  target: finish_target;

  /** The surface roughness, a length */
  @extension("x-dimension", "length")
  roughness?: global.Common.Quantity.quantity;

  /** The named finishing process */
  process?: Common.nonblank_text;
}

/** Where a note applies: the whole set, or one group of it */
union note_scope {
  "set",
  note_group_scope,
}

model note_group_scope {
  group: Common.semantic_id;
}

model note {
  scope: note_scope;
  text: Common.nonblank_text;
}

/** A welded joint: an interface or an assembly joint */
union weld_joint {
  Common.interface_id,
  Assembly.joint_id,
}

/** A weld callout on a welded joint */
model weld {
  joint: weld_joint;
  callout: Common.nonblank_text;
}

/** A fastener a step installs, with the torque its assembly step states. Validation checks that the torque is the step's */
model step_fastener {
  occurrence: Assembly.part_ref;

  @extension("x-dimension", "torque")
  torque?: global.Common.Quantity.quantity;
}

/** One numbered step of the assembly order. It refers to its assembly step, and names the parts it adds and the fasteners it installs */
model assembly_step {
  @minValue(1)
  number: integer;

  step: Common.assembly_operation_id;
  adds: Assembly.part_ref[];
  fasteners: step_fastener[];
}

/** Where an entry of the set comes from: derived from the record, or an edit of the user's */
union entry_origin {
  "derived",
  "edited",
}

// An edited entry names the edit that made it; a derived entry names none.
const entry_origin_rules = #[
  #{
    `if`: #{
      `x-keyword-order`: #["properties", "required"],
      properties: #{ origin: #{ `const`: "edited" } },
      required: #["origin"],
    },
    then: #{ required: #["edit"] },
    `else`: #{ not: #{ required: #["edit"] } },
  }
];

/** The derived annotation set of one subject, which the tools build from the record and the subject's edits and hand to the drawing, render, viewer and .FCStd consumers. It is never stored in the record. Each entry is marked derived or edited, and an edited entry names its edit's id. A removed entry is left out */
model AnnotationSet {
  subject: annotation_subject;
  groups: group_entry[];
  callouts: callout_entry[];
  materials: material_entry[];
  finishes: finish_entry[];
  notes: note_entry[];
  welds: weld_entry[];
  assembly_steps: assembly_step_entry[];
}

@extension("allOf", entry_origin_rules)
model group_entry {
  origin: entry_origin;
  edit?: Common.semantic_id;
  entry: group;
}

@extension("allOf", entry_origin_rules)
model callout_entry {
  origin: entry_origin;
  edit?: Common.semantic_id;
  entry: callout;
}

@extension("allOf", entry_origin_rules)
model material_entry {
  origin: entry_origin;
  edit?: Common.semantic_id;
  entry: material;
}

@extension("allOf", entry_origin_rules)
model finish_entry {
  origin: entry_origin;
  edit?: Common.semantic_id;
  entry: finish;
}

@extension("allOf", entry_origin_rules)
model note_entry {
  origin: entry_origin;
  edit?: Common.semantic_id;
  entry: note;
}

@extension("allOf", entry_origin_rules)
model weld_entry {
  origin: entry_origin;
  edit?: Common.semantic_id;
  entry: weld;
}

@extension("allOf", entry_origin_rules)
model assembly_step_entry {
  origin: entry_origin;
  edit?: Common.semantic_id;
  entry: assembly_step;
}

@@example(
  AnnotationEdits,
  #{
    record_version: 3,
    sets: #{
      arm_sub: #{
        groups: #[
          #{
            id: "buy_pins",
            `op`: "add",
            entry: #{
              id: "buy",
              kind: "sourcing",
              sourcing: #{
                make_buy: "buy",
                purchased_class: "bearings_and_shafts",
              },
              members: #["LMP-0005", "LMP-0006"],
            },
          },
          #{ id: "drop_construction", `op`: "remove", key: "construction" }
        ],
        callouts: #[
          #{
            id: "callout_elbow_bore",
            `op`: "replace",
            key: #{
              PN: "LMP-0002",
              feature: #{ feature: "elbow_bore" },
              feature_kind: "fit",
            },
            entry: #{
              target: #{
                PN: "LMP-0002",
                feature: #{ feature: "elbow_bore" },
                feature_kind: "fit",
              },
              label: #{
                PN: "LMP-0002",
                name: "Lower link",
                material: "Aluminum 6061-T6",
                finish: "As machined; deburred",
              },
            },
          }
        ],
        notes: #[
          #{
            id: "press_note",
            `op`: "add",
            entry: #{
              scope: "set",
              text: "Support the hub on the press bed when pressing the pins.",
            },
          }
        ],
        assembly_steps: #[
          #{
            id: "first_step",
            `op`: "add",
            entry: #{
              number: 1,
              step: "press_base_pin",
              adds: #["LMP-0005"],
              fasteners: #[],
            },
          }
        ],
      },
      `LMP-0002`: #{
        materials: #[
          #{
            id: "link_material",
            `op`: "add",
            entry: #{ body: #{ PN: "LMP-0002" }, material: "Aluminum 6061-T6" },
          }
        ],
        finishes: #[
          #{
            id: "link_bed_face",
            `op`: "add",
            entry: #{
              target: #{ PN: "LMP-0002", feature: #{ feature: "hub_top" } },
              roughness: #{ value: 1.6, units: "um" },
            },
          }
        ],
        welds: #[
          #{
            id: "hub_weld",
            `op`: "add",
            entry: #{ joint: "J-001", callout: "Fillet weld 3 mm all round" },
          }
        ],
      },
    },
  }
);

@@example(
  AnnotationSet,
  #{
    subject: "arm_sub",
    groups: #[
      #{
        origin: "derived",
        entry: #{
          id: "make",
          kind: "sourcing",
          sourcing: #{ make_buy: "make" },
          members: #["LMP-0002", "LMP-0003"],
        },
      },
      #{
        origin: "edited",
        edit: "buy_pins",
        entry: #{
          id: "buy",
          kind: "sourcing",
          sourcing: #{
            make_buy: "buy",
            purchased_class: "bearings_and_shafts",
          },
          members: #["LMP-0005", "LMP-0006"],
        },
      }
    ],
    callouts: #[],
    materials: #[
      #{
        origin: "derived",
        entry: #{ body: #{ PN: "LMP-0002" }, material: "Aluminum 6061-T6" },
      }
    ],
    finishes: #[
      #{
        origin: "derived",
        entry: #{ target: #{ PN: "LMP-0005" }, process: "Passivated" },
      }
    ],
    notes: #[],
    welds: #[],
    assembly_steps: #[
      #{
        origin: "derived",
        entry: #{
          number: 2,
          step: "ring_base",
          adds: #[],
          fasteners: #[#{ occurrence: "@ring-base" }],
        },
      }
    ],
  }
);
