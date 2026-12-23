// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/assembly/")
@extension(
  "x-history",
  #[
    #{
      version: "2.0.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/assembly.schema.json` moves from 1.4.0 to 2.0.0.
        """,
    },
    #{
      version: "1.4.0",
      note: """
        `record/assembly.schema.json` 1.4.0 adds `weld`, `braze` and `solder` to the `type` of a joint's `torque_path` (spec 007, FR-020; IR-094; bead `bhn-mol-opew.1`). A joint that a joining process carries the drive torque across names one of them, where it had to use `adhesive` or leave the path out. A new enum value is additive, so the minor version goes up, and the breaking-change check against `main` reports nothing. Every `torque_path` that validated before still validates. A consumer that switches on `torque_path.type` must handle the three new values. The rule that a welded, brazed or soldered path needs its joining operation is `bhn-2ip` and is not part of this version. Migration note: none.
        """,
    },
    #{
      version: "1.3.0",
      note: """
        `record/assembly.schema.json` 1.3.0 declares `x-dimension` on a step's seven quantity properties (spec 005, FR-053; lead decision 005-Q3; ledger 006-M4). A tool's `reach`, the `engagement` and the edge distance's `distance` are a `length`, and the `torque` a `torque`. The hold's `duration` and the `cure.time` are a `time`, and the `cure.temperature` a `temperature`. This is the one exception of FR-060 to FR-046: the Python validator gives `record.unit_dimension_mismatch` for a listed unit of the wrong dimension, and the generated TypeScript validators accept it (FR-086). The validator keyword lands with bead `bhn-gi0j`. Migration note: none, apart from a quantity whose unit has the wrong dimension for its field.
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
        `record/assembly.schema.json` 1.2.0 adds the step kinds `place`, `bench` and `hold` (spec 006, FR-015 to FR-017, FR-019, FR-024, FR-025, FR-027, FR-028, FR-053 and FR-054; ADR-0021). The changes are:
        
        - `kind` gains `place`, `bench` and `hold`, for 13 kinds.
        - `part` takes a sub-build id, a `subassembly_id`, beside a `part_ref`.
        - A step gains these optional fields:
          - `sub_build`, the `subassembly_id` of the sub-build unit the step belongs to;
          - `retained_by`, a `retaining_steps` list of at least one unique step id, or a `Common.fact_open`;
          - `instructions`, at least one `Common.nonblank_text`;
          - the hold fields in prototype #334's form: `duration`, a `quantity_fact`; `fixture`, a `Common.text`; `orientation`, a `Common.vector`; and `cure`, with a required `time` and an optional `temperature`, each a `quantity_fact`.
        - A `tool_access` entry gains the optional `envelope_part`, a PN.
        - `id` and each `predecessors` entry refer to `Common.assembly_operation_id`, which has the pattern they had inline, and so do the `retaining_steps` entries. The alias rule reads `id` and `predecessors` as unchanged.
        - The descriptions of `direction` and `approach` put them in the receiving part's model frame. Those of `envelope` and `envelope_part` put the envelope in the operated part's model frame at the engaged pose.
        - Six conditionals join the `allOf`. Three gate on a new kind:
          - a `place` requires `into`, `direction` and `acceptance`, and refuses `edge_distance`, `engagement`, `torque`, `retention` and `closes`;
          - a `bench` requires `sub_build`, and allows only `id`, `kind`, `part`, `sub_build`, `fixture`, `orientation` and `instructions`;
          - a `hold` requires `duration`, `fixture` and `orientation`, and refuses `into`, `direction`, `path` and `edge_distance`.
        
          Three gate on a new property: `retained_by` needs a `place`, `duration` or `cure` needs a `hold`, and `fixture` or `orientation` needs a `hold` or a `bench`. The conditional on `path` adds `place` to the kinds it allows.
        
        The breaking-change check against `main` reports `/allOf/7` to `/allOf/12` and `/properties/part/anyOf/0` as `schema-constrained`. The change still widens the schema (spec 006, research R2):
        
        - the new `kind` values are an enum widening, and so is `place` in the `then` of the `path` conditional;
        - each new `if` matches only a new kind or a new property. A 1.1.0 step is a closed object whose `kind` is one of the ten older kinds and which holds none of the new properties, so no new `then` applies to it;
        - `part` becomes an `anyOf` of `part_ref` and `subassembly_id`. Every part that 1.1.0 accepted meets the first branch. The branches are disjoint: a sub-build id starts with a lowercase letter, a PN with an uppercase one, and an occurrence reference with `@`.
        
        With no release tag reachable the check skips, so the widening is argued here and raises the minor version. `retained_by` stays optional in the schema (FR-019), so sealed snapshots still read. Validate states the rules that need the whole record:
        
        - a sub-build id as the part of a kind other than `place` or a joining kind;
        - a retaining step that is unknown or isn't a later joining step;
        - an envelope part that names no part, and an entry with both `envelope` and `envelope_part`;
        - the order of each sub-build.
        
        Spec 005's `x-dimension` sweep (bead `bhn-o2v1`) lands after this change, so it declares `x-dimension` on `duration`, `cure.time` and `cure.temperature` (ledger 006-M4). Spec 007's change to `record/assembly` takes the next minor. The generated Python model leaves out the per-kind conditionals and the `uniqueItems` of `retaining_steps`. The record store checks each document against its schema before it builds the model. A consumer that switches on `kind` must handle the three new kinds, and a consumer of `part` must handle a sub-build id. Migration note: none.
        """,
    },
    #{
      version: "1.1.0",
      note: """
        `record/assembly.schema.json` 1.1.0 adds roles, context groups and subassembly nesting (spec 006, FR-001, FR-011 to FR-013 and FR-042). The new union `role` is `product`, `context`, `tooling` or `kit`. The new union `context_group` is `mounting`, `existing`, `neighbours` or `reference`. An occurrence gains an optional `role` and `context_group`. A subassembly gains the same two, and also these optional fields:
        
        - `parent`, the id of the subassembly it nests in;
        - `placement`, applied to every member before the member's own placement;
        - `final_assembly`, only ever `true`.
        
        A subassembly's `id` and `parent` refer to the new scalar `subassembly_id`, which holds the pattern `id` had inline. The alias rule reads the `id` change as unchanged. The breaking-change check against `main` reports nothing, because every new property is optional. Validate refuses an unknown parent, a cycle, a second final assembly and a context group on an occurrence that isn't `context`. Those rules need the whole record, so they aren't schema rules. The change is additive, so it raises the minor version. Spec 007's change to `record/assembly` and spec 006's step kinds each take the next minor when they land. Migration note: none.
        
        Spec 006's contract changes are minor bumps, and none is major (FR-033, SC-007). A patch bump for a change that accepts the same instances meets that rule too, so B4's `flow/flow` 0.2.1, which makes `NonblankText` a bare `$ref` to `record/common`'s `nonblank_text`, is in spec 006's scope (lead ruling on the verify of `bhn-mol-lrc`).
        """,
    }
  ]
)
namespace Records.Assembly;

/** The assembly record, design/assembly.yaml: subassemblies and the joints between their parts, with occurrences, operations, coupling profiles and shared mechanisms, and the assembly drawing. */
@summary("benchhand assembly record (design/assembly.yaml)")
@id("https://benchhand.dev/contracts/record/assembly.schema.json")
@extension("x-version", "2.0.0")
model Assembly {
  /** Record version 2 installation, placement, bench, hold, closure, fastening, adjustment, inspection and service operations, independent of drawings; unknown until recorded */
  @oneOf
  operations?: assembly_operation[] | Common.fact_unknown;

  /** Explicit placements of part definitions; a PN listed in a subassembly's parts is one implicit occurrence at the identity placement instead */
  @minItems(1)
  occurrences?: {
    id: occurrence_id;
    PN: Common.pn;
    placement?: placement;

    /** The occurrence's role; absent, it takes the nearest stated role of its subassembly and that subassembly's parents, then its part's default (context for an existing part, product otherwise) */
    role?: role;

    /** The context group of a context occurrence; absent, it resolves like role, then existing for an existing part and reference for any other context part */
    context_group?: context_group;
  }[];

  /** Reusable periodic tables a periodic_table coupling evaluates, by name */
  @minProperties(1)
  @extension("propertyNames", #{ pattern: "^[a-z][a-z0-9_-]*$" })
  @extension(
    "x-keyword-order",
    #["minProperties", "propertyNames", "additionalProperties"]
  )
  profiles?: Record<assembly_profile>;

  /** Shared mechanism parameters whose outputs several slider_crank couplings follow */
  @minItems(1)
  mechanisms?: mechanism[];

  @minItems(1)
  subassemblies: AssemblySubassembliesItem[];

  joints: AssemblyJointsItem[];
  drawing?: assembly_drawing;
}

@extension("x-inline", true)
@extension(
  "anyOf",
  #[#{ required: #["parts"] }, #{ required: #["occurrences"] }]
)
@extension("x-keyword-order", #["anyOf", "properties"])
model AssemblySubassembliesItem {
  id: subassembly_id;

  @minLength(1)
  title: string;

  @minItems(1)
  parts?: Common.pn[];

  @minItems(1)
  @uniqueItems
  occurrences?: Common.occurrence_ref[];

  /** The role its members take when they state none, and its child subassemblies' when they state none */
  role?: role;

  /** The context group its context members take when they state none, and its child subassemblies' when they state none */
  context_group?: context_group;

  /** The id of the subassembly this one nests in; its own members never include its children's */
  parent?: subassembly_id;

  /** Applied to every member before the member's own placement; with nesting, the parents' placements compose from the outermost one in */
  placement?: placement;

  /** Marks the one subassembly whose occurrences form [Final assembly], the parts that join subassemblies; it keeps its place in the nesting */
  final_assembly?: true;
}

@pattern("^[a-z][a-z0-9_-]*$")
scalar subassembly_id extends string;

/** What an occurrence is to the product: product is built and ships, context is equipment or surroundings it is shown and checked against and never ships, tooling is used to build it and never ships, kit ships with it as a kit item, mounted or stowed */
union role {
  "product",
  "context",
  "tooling",
  "kit",
}

/** The scene-tree group of a context occurrence: mounting, existing, neighbours or reference */
union context_group {
  "mounting",
  "existing",
  "neighbours",
  "reference",
}

@extension("x-inline", true)
enum AssemblyAssemblyJointsItemType {
  revolute,
  prismatic,
  fixed,
}

@extension("x-inline", true)
enum AssemblyAssemblyJointsItemTorque {
  transmitted,
  none,
}

@extension("x-inline", true)
@extension(
  "oneOf",
  #[#{ required: #["nominal"] }, #{ required: #["coupling"] }]
)
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ type: #{ `const`: "fixed" } } },
      then: #{ required: #["nominal"] },
    },
    #{
      `if`: #{ properties: #{ type: #{ `const`: "prismatic" } } },
      then: #{
        not: #{
          anyOf: #[#{ required: #["torque"] }, #{ required: #["torque_path"] }],
        },
      },
    },
    #{
      `if`: #{ required: #["torque_path"] },
      then: #{
        required: #["torque"],
        properties: #{ torque: #{ `const`: "transmitted" } },
      },
    }
  ]
)
@extension("x-keyword-order", #["oneOf", "allOf", "properties"])
model AssemblyJointsItem {
  id: joint_id;
  type: AssemblyAssemblyJointsItemType;
  parent: part_ref;
  child: part_ref;
  axis: Common.vector;
  origin: Common.vector;
  min: float64;
  max: float64;

  /** The value of an independent joint; a coupled joint has none */
  nominal?: float64;

  coupling?: coupling;

  /** Whether the child carries drive torque. From stage parts on, every revolute declares it (none for a hand-positioned or free-running joint), and so does every fixed joint inside the drive train that a revolute not declared none starts; a fixed joint declared transmitted names its torque_path */
  torque?: AssemblyAssemblyJointsItemTorque;

  torque_path?: torque_path;
}

@pattern("^J-[0-9]{3}$")
scalar joint_id extends string;

/** What carries the drive torque across a torque: transmitted joint; required on a fixed joint, optional on a revolute driven through an unmodelled shaft. Hardware types (key, set_screw, pin) name their modelled occurrences in parts */
model torque_path {
  type: enum {
    key,
    set_screw,
    d_flat,
    press_fit,
    spline,
    clamp,
    pin,
    adhesive,
    weld,
    braze,
    solder,
  };

  @minItems(1)
  @uniqueItems
  parts?: part_ref[];

  decision?: Common.decision;
}

/** A dependent joint's law: its value derives from a driver joint */
@oneOf
union coupling {
  AssemblyCoupling0,
  AssemblyCoupling1,
  AssemblyCoupling2,
}

/** q = ratio * q_driver + offset; ratio in dependent units per driver unit */
@extension("x-inline", true)
model AssemblyCoupling0 {
  type: "linear";
  driver: joint_id;
  ratio: float64;
  offset?: float64;
}

/** q = profile((q_driver + phase_deg) mod period_deg); the driver is revolute */
@extension("x-inline", true)
model AssemblyCoupling1 {
  type: "periodic_table";
  driver: joint_id;

  @pattern("^[a-z][a-z0-9_-]*$")
  profile: string;

  phase_deg?: float64;
}

/** One output of a slider_crank mechanism: piston displacement (prismatic) or rod angle (revolute) */
@extension("x-inline", true)
model AssemblyCoupling2 {
  type: "slider_crank";

  @pattern("^[a-z][a-z0-9_-]*$")
  mechanism: string;

  output: "displacement" | "rod_angle";
}

/** Piecewise-linear periodic table: samples from 0 to period_deg with matching end values */
@id("https://benchhand.dev/contracts/record/assembly/profile.json")
model assembly_profile {
  input_unit: "deg";
  output_unit: "mm" | "deg";

  @minValueExclusive(0)
  @maxValue(360)
  period_deg: float64;

  interpolation: "linear";

  @minItems(2)
  samples: AssemblyAssemblyProfileSamplesItem[];
}

@extension("x-inline", true)
@prefixItems([float64, float64])
@minItems(2)
@maxItems(2)
model AssemblyAssemblyProfileSamplesItem is unknown[];

/** A centred slider-crank: the driver turns the crank about crank_axis through origin_mm; the piston slides along bank_axis */
model mechanism {
  @pattern("^[a-z][a-z0-9_-]*$")
  id: string;

  type: "slider_crank";
  driver: joint_id;
  origin_mm: Common.vector;
  crank_axis: Common.vector;
  bank_axis: Common.vector;

  @minValueExclusive(0)
  @maxValue(1000)
  @extension("x-plausible", #{ max: 200 })
  crank_radius_mm: float64;

  @minValueExclusive(0)
  @maxValue(1000)
  @extension("x-plausible", #{ max: 500 })
  rod_length_mm: float64;

  phase_deg?: float64;
}

@pattern("^[a-z][a-z0-9_-]*$")
scalar occurrence_id extends string;

/** An occurrence reference, or a PN that has exactly one occurrence */
union part_ref {
  Common.pn,
  Common.occurrence_ref,
}

/** Rest placement x -> R x + t: rotation about the definition's local origin, then translation (mm) */
model placement {
  translation_mm?: Common.vector;
  rotation?: {
    axis: Common.vector;
    angle_deg: float64;
  };
}

/** One assembly-drawing item row: a PN and, when it is placed more than once, the occurrences it stands for */
model drawing_item {
  @minValue(1)
  item: integer;

  PN: Common.pn;

  @minItems(1)
  @uniqueItems
  occurrences?: Common.occurrence_ref[];
}

/** Assembly drawing intent: identity, views, presentation-only explode offsets, parts-list items, subassembly sheets and installation operations */
model assembly_drawing {
  @minLength(1)
  number: string;

  @minLength(1)
  rev: string;

  @minLength(1)
  title: string;

  scope?: "modeled_mechanical_assembly" | "complete_assembly";

  /** What a modelled scope leaves out, named on the drawing */
  excludes?: @minLength(1) scalar extends string[];

  @minItems(1)
  views: {
    @pattern("^[a-z][a-z0-9_-]*$")
    id: string;

    kind: "assembled" | "exploded";
    direction: "front" | "back" | "left" | "right" | "top" | "bottom" | "iso";
  }[];

  /** Exploded-view offsets in mm, assembly frame; each occurrence also moves by its kinematic ancestors' offsets */
  explode?: {
    ref: part_ref;
    offset_mm: Common.vector;
  }[];

  @minItems(1)
  items: drawing_item[];

  @uniqueItems
  subassembly_sheets?: subassembly_id[];
}

/** One assembly operation. A joining step (press_fit, heat_set, retaining_ring, insert, fasten or join) puts `part` into `into` along `direction` (in the receiving part's model frame) until the acceptance holds; the fit, insert or ring comes from the interface limit of the same kind. predecessors name the operations that must come first, closes the parts it encloses, and tool_access the tools that must reach. A tool name alone is display text: its reach stays unknown. path, when given, is the part's insertion path; without it the part travels in a straight line along direction, and checks report that default. edge_distance is a fastener, insert or heat-set joint's distance from its hole to the nearest edge against its sourced criterion. A place step installs `part` without a joint, and retained_by names the later joining steps that hold it. A bench step opens the sub-build named by sub_build on its base `part`. A hold step keeps `part` in its fixture, in orientation, for duration. sub_build is the key of the sub-build unit a step belongs to, and instructions are written guidance that no check reads. The schema refuses a field that a kind forbids; validate checks what needs the whole record */
@extension(
  "allOf",
  #[
    #{
      `if`: #{
        properties: #{
          kind: #{ `enum`: #["press_fit", "heat_set", "retaining_ring"] },
        },
      },
      then: #{ required: #["into", "interface", "direction", "acceptance"] },
    },
    #{
      `if`: #{
        properties: #{ kind: #{ `enum`: #["insert", "fasten", "join"] } },
      },
      then: #{ required: #["into", "direction", "acceptance"] },
    },
    #{
      `if`: #{ properties: #{ kind: #{ `const`: "close" } } },
      then: #{ required: #["into", "closes"] },
    },
    #{
      `if`: #{ properties: #{ kind: #{ `enum`: #["adjust", "inspect"] } } },
      then: #{ required: #["acceptance"] },
    },
    #{
      `if`: #{ properties: #{ kind: #{ `const`: "disassemble" } } },
      then: #{ required: #["into", "direction"] },
    },
    #{
      `if`: #{
        properties: #{
          kind: #{ `enum`: #["close", "adjust", "inspect", "disassemble"] },
        },
      },
      then: #{ not: #{ required: #["edge_distance"] } },
    },
    #{
      `if`: #{ required: #["path"] },
      then: #{
        required: #["direction"],
        properties: #{
          kind: #{
            `enum`: #[
              "press_fit",
              "heat_set",
              "retaining_ring",
              "insert",
              "fasten",
              "join",
              "close",
              "place"
            ],
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ kind: #{ `const`: "place" } } },
      then: #{
        required: #["into", "direction", "acceptance"],
        not: #{
          anyOf: #[
            #{ required: #["edge_distance"] },
            #{ required: #["engagement"] },
            #{ required: #["torque"] },
            #{ required: #["retention"] },
            #{ required: #["closes"] }
          ],
        },
      },
    },
    #{
      `if`: #{ properties: #{ kind: #{ `const`: "bench" } } },
      then: #{
        required: #["sub_build"],
        propertyNames: #{
          `enum`: #[
            "id",
            "kind",
            "part",
            "sub_build",
            "fixture",
            "orientation",
            "instructions"
          ],
        },
      },
    },
    #{
      `if`: #{ properties: #{ kind: #{ `const`: "hold" } } },
      then: #{
        required: #["duration", "fixture", "orientation"],
        not: #{
          anyOf: #[
            #{ required: #["into"] },
            #{ required: #["direction"] },
            #{ required: #["path"] },
            #{ required: #["edge_distance"] }
          ],
        },
      },
    },
    #{
      `if`: #{ required: #["retained_by"] },
      then: #{ properties: #{ kind: #{ `const`: "place" } } },
    },
    #{
      `if`: #{
        anyOf: #[#{ required: #["duration"] }, #{ required: #["cure"] }],
      },
      then: #{ properties: #{ kind: #{ `const`: "hold" } } },
    },
    #{
      `if`: #{
        anyOf: #[#{ required: #["fixture"] }, #{ required: #["orientation"] }],
      },
      then: #{ properties: #{ kind: #{ `enum`: #["hold", "bench"] } } },
    }
  ]
)
model assembly_operation {
  id: Common.assembly_operation_id;
  kind:
    | "press_fit"
    | "heat_set"
    | "retaining_ring"
    | "insert"
    | "fasten"
    | "join"
    | "close"
    | "adjust"
    | "inspect"
    | "disassemble"
    | "place"
    | "bench"
    | "hold";

  /** The part the step moves or works on, or the id of a sub-build that a place or joining step installs as one unit */
  part: part_ref | subassembly_id;

  /** The key of the sub-build unit the step belongs to: the id of the record subassembly the unit builds. A bench step opens the unit */
  sub_build?: subassembly_id;

  into?: part_ref;
  `interface`?: Common.interface_id;

  /** The direction `part` travels to its installed pose, in the receiving part's model frame */
  direction?: Common.vector;

  acceptance?: {
    kind:
      | "seated"
      | "standoff"
      | "flush"
      | "engaged"
      | "torqued"
      | "adjusted"
      | "inspected";

    @minItems(1)
    @maxItems(2)
    features: @pattern("^[a-z][a-z0-9_]*$") scalar extends string[];
  };
  tools?: @minLength(1) scalar extends string[];
  consumables?: @minLength(1) scalar extends string[];

  @pattern("^J-[0-9]{3}$")
  verify_joint?: string;

  @minItems(1)
  @uniqueItems
  predecessors?: Common.assembly_operation_id[];

  /** parts this operation encloses: no later operation reaches them */
  @minItems(1)
  @uniqueItems
  closes?: part_ref[];

  @minItems(1)
  tool_access?: {
    @minLength(1)
    tool: string;

    capability?: Common.profile_id;

    /** The direction the tool approaches along, in the receiving part's model frame */
    approach?: Common.vector;

    @extension("x-dimension", "length")
    reach?: Common.quantity_fact;

    /** The tool's envelope geometry file, authored in the operated part's model frame at the engaged pose. Only the operated part's composed placement moves it into the assembly frame */
    envelope?: Common.text_fact;

    /** The PN of a project part whose built geometry is the tool's envelope, in place of envelope. The geometry is in the operated part's model frame at the engaged pose, and only the operated part's composed placement moves it into the assembly frame */
    envelope_part?: Common.pn;
  }[];

  @extension("x-dimension", "length")
  engagement?: Common.quantity_fact;

  @extension("x-dimension", "torque")
  torque?: Common.quantity_fact;

  retention?: Common.text_fact;
  service_access?: Common.text_fact;

  /** The joint's edge distance: the criterion it must meet (property edge_distance, a length bound with its source) and the distance the design gives, a known length (an interval's lower end governs) or an unknown with its reason */
  edge_distance?: {
    @extension(
      "allOf",
      #[
        #{ $ref: "common.schema.json#/$defs/criterion" },
        #{
          required: #["units"],
          properties: #{
            property: #{ `const`: "edge_distance" },
            operator: #{ `enum`: #[">=", "between"] },
            units: #{ `enum`: #["mm", "um", "m"] },
          },
        }
      ]
    )
    criterion: unknown;

    @extension("x-dimension", "length")
    distance: Common.quantity_fact;
  };

  /** The insertion path of `part`: its offsets in mm from the installed pose, in the receiving part's model frame, keeping the installed orientation. The part starts at start, passes via in order and arrives installed; the last leg runs along direction */
  path?: {
    start: Common.vector;

    @minItems(1)
    via?: Common.vector[];
  };

  @minLength(1)
  inspection?: string;

  /** place only: the later joining steps that hold the placed part, or an open fact with its reason when no step holds it */
  retained_by?: retaining_steps | Common.fact_open;

  /** Written guidance for the step, which the build guide and the assembly sheets print. No check reads it */
  @minItems(1)
  instructions?: Common.nonblank_text[];

  /** hold: how long the part stays in its fixture, a time */
  @extension("x-dimension", "time")
  duration?: Common.quantity_fact;

  /** hold or bench: what holds the part */
  fixture?: Common.text;

  /** hold or bench: the part's up direction while it is held, in its own model frame */
  orientation?: Common.vector;

  /** hold: the cure time and temperature of the adhesive or potting. Each counts only as a known fact with a datasheet source, and the hold lasts at least the cure time */
  cure?: {
    @extension("x-dimension", "time")
    time: Common.quantity_fact;

    @extension("x-dimension", "temperature")
    temperature?: Common.quantity_fact;
  };
}

/** The ids of the joining steps that retain a placed part, each once */
@minItems(1)
@uniqueItems
model retaining_steps is Common.assembly_operation_id[];

@@example(
  Assembly,
  #{
    occurrences: #[
      #{
        id: "ring-base",
        PN: "LMP-0011",
        placement: #{
          translation_mm: #[0, 0, 21.495],
          rotation: #{ axis: #[1, 0, 0], angle_deg: 180 },
        },
      },
      #{
        id: "ring-elbow",
        PN: "LMP-0011",
        placement: #{
          translation_mm: #[160, -11.005, 40],
          rotation: #{ axis: #[1, 0, 0], angle_deg: 90 },
        },
      },
      #{
        id: "ring-head",
        PN: "LMP-0011",
        placement: #{
          translation_mm: #[360, -8.505, 40],
          rotation: #{ axis: #[1, 0, 0], angle_deg: 90 },
        },
      }
    ],
    subassemblies: #[
      #{
        id: "base_sub",
        title: "Base subassembly (base plate and pivot boss, its bushing)",
        parts: #["LMP-0001", "LMP-0008"],
      },
      #{
        id: "arm_sub",
        title: "Arm subassembly (lower link, upper link, and head, with pins, bushing, insert, and rings)",
        parts: #[
          "LMP-0002",
          "LMP-0003",
          "LMP-0004",
          "LMP-0005",
          "LMP-0006",
          "LMP-0007",
          "LMP-0009",
          "LMP-0010"
        ],
        occurrences: #["@ring-base", "@ring-elbow", "@ring-head"],
      }
    ],
    joints: #[
      #{
        id: "J-001",
        type: AssemblyAssemblyJointsItemType.revolute,
        parent: "LMP-0001",
        child: "LMP-0002",
        axis: #[0, 0, 1],
        origin: #[0, 0, 40],
        min: -10,
        max: 80,
        nominal: 0,
        torque: AssemblyAssemblyJointsItemTorque.none,
      },
      #{
        id: "J-002",
        type: AssemblyAssemblyJointsItemType.revolute,
        parent: "LMP-0002",
        child: "LMP-0003",
        axis: #[0, 1, 0],
        origin: #[160, 0, 40],
        min: -120,
        max: 0,
        nominal: -30,
        torque: AssemblyAssemblyJointsItemTorque.none,
      },
      #{
        id: "J-003",
        type: AssemblyAssemblyJointsItemType.revolute,
        parent: "LMP-0003",
        child: "LMP-0004",
        axis: #[0, 1, 0],
        origin: #[360, 0, 40],
        min: -45,
        max: 45,
        nominal: 0,
        torque: AssemblyAssemblyJointsItemTorque.none,
      },
      #{
        id: "J-004",
        type: AssemblyAssemblyJointsItemType.fixed,
        parent: "LMP-0002",
        child: "LMP-0005",
        axis: #[0, 0, 1],
        origin: #[0, 0, 40],
        min: 0,
        max: 0,
        nominal: 0,
      },
      #{
        id: "J-005",
        type: AssemblyAssemblyJointsItemType.fixed,
        parent: "LMP-0002",
        child: "LMP-0006",
        axis: #[0, 1, 0],
        origin: #[160, 0, 40],
        min: 0,
        max: 0,
        nominal: 0,
      },
      #{
        id: "J-006",
        type: AssemblyAssemblyJointsItemType.fixed,
        parent: "LMP-0003",
        child: "LMP-0007",
        axis: #[0, 1, 0],
        origin: #[360, 0, 40],
        min: 0,
        max: 0,
        nominal: 0,
      },
      #{
        id: "J-007",
        type: AssemblyAssemblyJointsItemType.fixed,
        parent: "LMP-0001",
        child: "LMP-0008",
        axis: #[0, 0, 1],
        origin: #[0, 0, 40],
        min: 0,
        max: 0,
        nominal: 0,
      },
      #{
        id: "J-008",
        type: AssemblyAssemblyJointsItemType.fixed,
        parent: "LMP-0004",
        child: "LMP-0009",
        axis: #[0, 1, 0],
        origin: #[360, 0, 40],
        min: 0,
        max: 0,
        nominal: 0,
      },
      #{
        id: "J-009",
        type: AssemblyAssemblyJointsItemType.fixed,
        parent: "LMP-0004",
        child: "LMP-0010",
        axis: #[0, 0, 1],
        origin: #[430, 0, 50],
        min: 0,
        max: 0,
        nominal: 0,
      },
      #{
        id: "J-010",
        type: AssemblyAssemblyJointsItemType.fixed,
        parent: "LMP-0005",
        child: "@ring-base",
        axis: #[0, 0, 1],
        origin: #[0, 0, 40],
        min: 0,
        max: 0,
        nominal: 0,
      },
      #{
        id: "J-011",
        type: AssemblyAssemblyJointsItemType.fixed,
        parent: "LMP-0006",
        child: "@ring-elbow",
        axis: #[0, 1, 0],
        origin: #[160, 0, 40],
        min: 0,
        max: 0,
        nominal: 0,
      },
      #{
        id: "J-012",
        type: AssemblyAssemblyJointsItemType.fixed,
        parent: "LMP-0007",
        child: "@ring-head",
        axis: #[0, 1, 0],
        origin: #[360, 0, 40],
        min: 0,
        max: 0,
        nominal: 0,
      }
    ],
    drawing: #{
      number: "LMP-ASM",
      rev: "X1",
      title: "Lamp arm assembly",
      scope: "modeled_mechanical_assembly",
      excludes: #[
        "lampholder and wiring (IF-005)",
        "M6 mounting fasteners and feet (IF-004)"
      ],
      views: #[
        #{ id: "assembled_front", kind: "assembled", direction: "front" },
        #{ id: "exploded_iso", kind: "exploded", direction: "iso" }
      ],
      explode: #[
        #{ ref: "LMP-0008", offset_mm: #[0, 0, 40] },
        #{ ref: "LMP-0002", offset_mm: #[0, 0, 75] },
        #{ ref: "LMP-0005", offset_mm: #[0, 0, 45] },
        #{ ref: "@ring-base", offset_mm: #[0, 0, -96] },
        #{ ref: "LMP-0006", offset_mm: #[0, 40, 0] },
        #{ ref: "@ring-elbow", offset_mm: #[0, -70, 0] },
        #{ ref: "LMP-0003", offset_mm: #[0, 0, 45] },
        #{ ref: "LMP-0007", offset_mm: #[0, 40, 0] },
        #{ ref: "@ring-head", offset_mm: #[0, -70, 0] },
        #{ ref: "LMP-0004", offset_mm: #[60, 0, 0] },
        #{ ref: "LMP-0009", offset_mm: #[0, 35, 50] },
        #{ ref: "LMP-0010", offset_mm: #[50, 0, -86.6] }
      ],
      items: #[
        #{ item: 1, PN: "LMP-0001" },
        #{ item: 2, PN: "LMP-0002" },
        #{ item: 3, PN: "LMP-0003" },
        #{ item: 4, PN: "LMP-0004" },
        #{ item: 5, PN: "LMP-0005" },
        #{ item: 6, PN: "LMP-0006" },
        #{ item: 7, PN: "LMP-0007" },
        #{ item: 8, PN: "LMP-0008" },
        #{ item: 9, PN: "LMP-0009" },
        #{ item: 10, PN: "LMP-0010" },
        #{
          item: 11,
          PN: "LMP-0011",
          occurrences: #["@ring-base", "@ring-elbow", "@ring-head"],
        }
      ],
      subassembly_sheets: #["base_sub", "arm_sub"],
    },
    operations: #[
      #{
        id: "heat_set_base_bushing",
        kind: "heat_set",
        part: "LMP-0008",
        into: "LMP-0001",
        `interface`: "IF-001",
        direction: #[0, 0, -1],
        acceptance: #{ kind: "flush", features: #["top_end", "boss_top_face"] },
      },
      #{
        id: "heat_set_head_bushing",
        kind: "heat_set",
        part: "LMP-0009",
        into: "LMP-0004",
        `interface`: "IF-003",
        direction: #[0, -1, 0],
        acceptance: #{
          kind: "seated",
          features: #["head_underside", "counterbore_floor"],
        },
      },
      #{
        id: "heat_set_socket_insert",
        kind: "heat_set",
        part: "LMP-0010",
        into: "LMP-0004",
        `interface`: "IF-005",
        direction: #[0, 0, 1],
        acceptance: #{
          kind: "flush",
          features: #["installed_end", "socket_boss_face"],
        },
      },
      #{
        id: "press_base_pin",
        kind: "press_fit",
        part: "LMP-0005",
        into: "LMP-0002",
        `interface`: "IF-001",
        direction: #[0, 0, -1],
        tools: #["Arbor press or pin punch"],
        acceptance: #{
          kind: "standoff",
          features: #["head_underside", "hub_top_face"],
        },
      },
      #{
        id: "ring_base",
        kind: "retaining_ring",
        part: "@ring-base",
        into: "LMP-0005",
        `interface`: "IF-001",
        direction: #[0, 0, 1],
        tools: #["External circlip pliers"],
        acceptance: #{ kind: "engaged", features: #["ring_groove"] },
        verify_joint: "J-001",
      },
      #{
        id: "press_elbow_pin",
        kind: "press_fit",
        part: "LMP-0006",
        into: "LMP-0002",
        `interface`: "IF-002",
        direction: #[0, -1, 0],
        tools: #["Arbor press or pin punch"],
        acceptance: #{
          kind: "standoff",
          features: #["head_underside", "cheek_face"],
        },
      },
      #{
        id: "ring_elbow",
        kind: "retaining_ring",
        part: "@ring-elbow",
        into: "LMP-0006",
        `interface`: "IF-002",
        direction: #[0, 1, 0],
        tools: #["External circlip pliers"],
        acceptance: #{ kind: "engaged", features: #["ring_groove"] },
        verify_joint: "J-002",
      },
      #{
        id: "press_head_pin",
        kind: "press_fit",
        part: "LMP-0007",
        into: "LMP-0003",
        `interface`: "IF-003",
        direction: #[0, -1, 0],
        tools: #["Arbor press or pin punch"],
        acceptance: #{
          kind: "standoff",
          features: #["head_underside", "cheek_face"],
        },
      },
      #{
        id: "ring_head",
        kind: "retaining_ring",
        part: "@ring-head",
        into: "LMP-0007",
        `interface`: "IF-003",
        direction: #[0, 1, 0],
        tools: #["External circlip pliers"],
        acceptance: #{ kind: "engaged", features: #["ring_groove"] },
        verify_joint: "J-003",
      }
    ],
  }
);
@@example(
  Assembly,
  #{
    occurrences: #[
      #{
        id: "ring-base",
        PN: "LMP-0011",
        placement: #{
          translation_mm: #[0, 0, 21.495],
          rotation: #{ axis: #[1, 0, 0], angle_deg: 180 },
        },
      },
      #{ id: "ring-spare", PN: "LMP-0011", role: "kit" },
      #{
        id: "desk",
        PN: "LMP-0012",
        role: "context",
        context_group: "existing",
      }
    ],
    subassemblies: #[
      #{
        id: "base_sub",
        title: "Base subassembly (base plate and pivot boss, its bushing)",
        parts: #["LMP-0001", "LMP-0008"],
        occurrences: #["@ring-spare"],
      },
      #{
        id: "arm_sub",
        title: "Arm subassembly (lower link and its pin)",
        role: "product",
        parent: "base_sub",
        placement: #{ translation_mm: #[0, 0, 40] },
        parts: #["LMP-0002", "LMP-0005"],
      },
      #{
        id: "final",
        title: "Final assembly (the ring that joins the arm to the base)",
        final_assembly: true,
        occurrences: #["@ring-base"],
      },
      #{
        id: "press_jig",
        title: "Press jig for the pivot pin",
        role: "tooling",
        parts: #["LMP-0013"],
      },
      #{
        id: "surroundings",
        title: "The desk the base clamps onto",
        role: "context",
        context_group: "existing",
        occurrences: #["@desk"],
      }
    ],
    joints: #[
      #{
        id: "J-001",
        type: AssemblyAssemblyJointsItemType.revolute,
        parent: "LMP-0001",
        child: "LMP-0002",
        axis: #[0, 0, 1],
        origin: #[0, 0, 40],
        min: -10,
        max: 80,
        nominal: 0,
        torque: AssemblyAssemblyJointsItemTorque.none,
      }
    ],
  }
);
@@example(
  Assembly,
  #{
    subassemblies: #[
      #{
        id: "base_sub",
        title: "Base subassembly (base plate and pivot boss, its bushing)",
        parts: #["LMP-0001", "LMP-0008"],
      },
      #{
        id: "arm_sub",
        title: "Arm subassembly, built on the bench (lower link, its pin and the pin's set screw)",
        parts: #["LMP-0002", "LMP-0005", "LMP-0006"],
      }
    ],
    joints: #[],
    operations: #[
      #{
        id: "arm_bench",
        kind: "bench",
        part: "LMP-0002",
        sub_build: "arm_sub",
        fixture: "Soft-jaw bench vise",
        orientation: #[0, 0, 1],
      },
      #{
        id: "arm_pin",
        kind: "place",
        part: "LMP-0005",
        into: "LMP-0002",
        direction: #[0, 0, -1],
        acceptance: #{ kind: "seated", features: #["pin_shoulder"] },
        sub_build: "arm_sub",
        retained_by: #["arm_pin_screw"],
        instructions: #[
          "Hold the pin square in its bore while the set screw starts"
        ],
      },
      #{
        id: "arm_pin_screw",
        kind: "fasten",
        part: "LMP-0006",
        into: "LMP-0002",
        direction: #[1, 0, 0],
        acceptance: #{ kind: "torqued", features: #["screw_head"] },
        sub_build: "arm_sub",
        tools: #["1.5 mm hex key"],
        tool_access: #[
          #{
            tool: "1.5 mm hex key",
            approach: #[1, 0, 0],
            envelope_part: "LMP-0014",
          }
        ],
      },
      #{
        id: "bushing_bond",
        kind: "join",
        part: "LMP-0008",
        into: "LMP-0001",
        direction: #[0, 0, -1],
        acceptance: #{
          kind: "seated",
          features: #["bushing_flange", "boss_top_face"],
        },
        consumables: #["Retaining adhesive"],
      },
      #{
        id: "bushing_glue",
        kind: "hold",
        part: "LMP-0008",
        duration: #{
          status: "known",
          value: #{ value: 30, units: "min" },
          basis: "user_declared",
          sources: #[
            #{
              kind: "user",
              reference: "Clamp time the assembler allows for the bushing's adhesive",
              origin: "product owner",
              date: "2026-11-28",
            }
          ],
        },
        fixture: "Bushing press-down clamp",
        orientation: #[0, 0, 1],
        cure: #{
          time: #{
            status: "known",
            value: #{ value: 20, units: "min" },
            basis: "supplier_typical",
            sources: #[
              #{
                kind: "datasheet",
                reference: "Adhesive technical data sheet, fixture time at 23 deg C",
                url: "https://example.com/adhesive-tds",
                accessed: "2026-11-28",
              }
            ],
          },
        },
      },
      #{
        id: "arm_install",
        kind: "place",
        part: "arm_sub",
        into: "LMP-0001",
        direction: #[0, 0, -1],
        acceptance: #{ kind: "seated", features: #["arm_pivot_face"] },
        retained_by: #{
          status: "unknown",
          reason: "The pivot fastener that retains the arm is not chosen yet",
        },
      }
    ],
  }
);
