// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// assembly.toml and assembly/<sub>.toml (design-v8.3 §2; bead bhn-yxm1r.3): keyed tables of subassemblies,
// occurrences, joints and kit lines. Ids are unique across the files; a duplicate and a cycle through parent
// or sub are unrepresentable input, which the loader refuses (M1.4), not the schema. The operations of
// ADR-0021, [[operation]], are an array of tables whose order is the assembly sequence (design-v8.7 §2, Assembly
// operations; M4.8, bead bhn-hdcaj.8): each kind's field rules are those record/assembly's assembly_operation
// states, moved here, so the facts are record/common's.

import "@typespec/json-schema";
import "./shared.tsp";
import "./interfaces.tsp";
import "../record/common.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}project/assembly/")
@extension(
  "x-history",
  #[
    #{
      version: "0.5.0",
      note: """
        `project/assembly.schema.json` 0.5.0 bounds a subassembly's `title` to 200 characters (bead `bhn-t79h8`), the length of the export tree's node label (`KernelLabel`), which the STEP product label is cut from; a longer title failed the export tree with `kernel.tree_refused` after the record loaded. It also takes the 64-character bound of `project/shared`'s `ProjectEntityId` 0.2.0 on every id it holds (bead `bhn-lryp0`). Migration note: a title of more than 200 characters, or an id of more than 64, was accepted by 0.4.1 and is now refused by the record check; shorten it.
        """,
    },
    #{
      version: "0.4.1",
      note: """
        `project/assembly.schema.json` 0.4.1 documents the frames of a `tool_access` entry, as `kernel/inspect`'s `tool_reach` uses them (design-v8.8 §14 M6.7; bead `bhn-bn3w.9.20`). `approach` is in the receiving part's model frame, the step's `into`, and the tool travels along it to the engaged pose. `reach` is how far the envelope is backed out along `approach` from that pose. `envelope` and `envelope_part` are in the operated part's model frame at the engaged pose: the step's `part`, or for a step that installs a sub-build's unit the unit's base, the part its bench step names. Only that part's composed placement moves the envelope into the assembly frame, and the rest of the unit moves with it. Only descriptions change, so a file that 0.3.0 accepted is still accepted. Migration note: none.
        """,
    },
    #{
      version: "0.4.0",
      note: """
        `project/assembly.schema.json` 0.4.0 adds the motion cases, `[[motion_case]]`, an array of `ProjectMotionCase` tables (design-v8.8 M6.9a; O29 (c); bead `bhn-bn3w.9.24`). A case has an `id` of at most 64 characters, the cap `dynamics/hold` carries it under, the `held` joints, `gravity_m_s2`, a `duration`, the `payload` masses, each a `mass` at a point `at` on an occurrence, and per joint a `ProjectMotionJoint`: its `start` pose and its `friction_nm` and `damping`, each a `ProjectSourcedFigure` whose `value` and `source` are both required, and whose `source` holds a character that isn't whitespace (`record/common`'s `nonblank_text`). The `duration` and each `mass` are single-value quantities (spec 005, FR-049, FR-058), `common/quantity` quantities of dimension `time` and `mass`, never an interval: a case's `allOf` keeps the duration above 0 and at most 3600 s, in `s`, `min` or `h`, and a payload's keeps the mass above 0. The `motion.hold` check measures each held joint's drift over the case. The new property is optional, so the change is additive. Migration note: none.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `project/assembly.schema.json` 0.3.0 lets a step's `part` name one placement of a sub-build's unit, `unit@placement-id`, a `ProjectUnitPlacementRef` (design-v8.7 §2, Assembly operations; owner decision of 2026-12-24; bead `bhn-la0f7`). The unit is a subassembly id and the placement the id of an occurrence that places it, so a design that places one sub-build twice at one level, two arms on one base, installs each arm in its own step, as an `@` and an occurrence id names one placed part. A bare subassembly id still names the unit, and the `assembly_operations` save check still refuses it when the step's build holds the unit more than once. The new branch of `part` is additive: a value that 0.2.0 accepted is still accepted, and none of them holds `@` after its first character. Migration note: none.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `project/assembly.schema.json` 0.2.0 adds ADR-0021's operations, `[[operation]]`, an array of `ProjectOperation` tables whose order is the assembly sequence, each `assembly/<sub>.toml` in name order and then `assembly.toml` (design-v8.7 §2, Assembly operations; M4.8, bead `bhn-hdcaj.8`). An operation has an `id`, one of the 13 kinds (`press_fit`, `heat_set`, `retaining_ring`, `insert`, `fasten`, `join`, `close`, `adjust`, `inspect`, `disassemble`, `place`, `bench` and `hold`) and a `part`, then the fields of `record/assembly`'s `assembly_operation`, with the same per-kind rules, moved here. `part`, `into` and `closes` name a part number with one occurrence or `@` and an occurrence id, and `part` may also name the subassembly a unit builds. `interface` is an `IF-nnn`, `verify_joint` a joint id, and the facts are `record/common`'s. `instructions` is a list of non-blank strings. The new property is optional, so the change is additive. Migration note: none.
        """,
    },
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
@id("${ID_PREFIX}project/assembly.schema.json")
@extension("x-version", "0.5.0")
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

  /** The assembly operations, in the order of the assembly sequence (ADR-0021). A subassembly file holds its own steps, and the sequence takes each assembly/<sub>.toml in name order, then assembly.toml, so a unit is built before the top installs it */
  operation?: ProjectOperation[];

  /** The motion cases, each a dynamics run whose held joints must keep their pose under gravity (design-v8.8 M6.9). They live in one assembly file: two files that both hold motion_case collide */
  @maxItems(64)
  motion_case?: ProjectMotionCase[];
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
  @maxLength(200)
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

/** An occurrence, by `@` and its id */
@pattern("^@[a-z][a-z0-9_-]*$")
scalar ProjectOccurrenceRef extends string;

/** A part a step names: a part number that the assembly places exactly once, or one occurrence by `@` and its id */
union ProjectPartRef {
  Project.Shared.ProjectPartNumber,
  ProjectOccurrenceRef,
}

/** One placement of a sub-build's unit: the subassembly id of the unit, `@`, and the id of an occurrence that places it, as `@` and an occurrence id names one placed part */
@pattern("^[a-z][a-z0-9_-]*@[a-z][a-z0-9_-]*$")
scalar ProjectUnitPlacementRef extends string;

/** One assembly operation, ADR-0021's step, as record/assembly's assembly_operation states it. A joining step (press_fit, heat_set, retaining_ring, insert, fasten or join) puts `part` into `into` along `direction` (in the receiving part's model frame) until the acceptance holds. predecessors name the operations that must come first, closes the parts it encloses, and tool_access the tools that must reach. A tool name alone is display text: its reach stays unknown. path, when given, is the part's insertion path. A place step installs `part` without a joint, and retained_by names the later joining steps of its build that hold it. A bench step opens the sub-build named by sub_build on its base `part`, and the unit's steps carry that sub_build. A hold step keeps `part` in its fixture, in orientation, for duration. instructions are written guidance that only the build guide reads. The schema refuses a field a kind forbids; the assembly_operations save check judges what needs the whole project */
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
model ProjectOperation {
  /** The step's id, unique across the assembly files */
  id: Project.Shared.ProjectEntityId;

  kind: ProjectOperationKind;

  /** The part the step moves or works on, or a sub-build's unit that a place or joining step installs as one unit: its subassembly id, or one placement of it as the subassembly id, `@` and the id of the occurrence that places it */
  part:
    | ProjectPartRef
    | Project.Shared.ProjectEntityId
    | ProjectUnitPlacementRef;

  /** The sub-build unit the step belongs to: the id of the subassembly the unit builds. A bench step opens the unit */
  sub_build?: Project.Shared.ProjectEntityId;

  /** The part that receives `part` */
  into?: ProjectPartRef;

  `interface`?: Project.Interfaces.ProjectInterfaceId;

  /** The direction `part` travels to its installed pose, in the receiving part's model frame */
  direction?: Project.Shared.ProjectVec3;

  acceptance?: ProjectAcceptance;
  tools?: Records.Common.text[];
  consumables?: Records.Common.text[];

  /** The joint the step makes, by its id */
  verify_joint?: Project.Shared.ProjectEntityId;

  @minItems(1)
  @uniqueItems
  predecessors?: Project.Shared.ProjectEntityId[];

  /** The parts this step encloses: no later step reaches them */
  @minItems(1)
  @uniqueItems
  closes?: ProjectPartRef[];

  @minItems(1)
  tool_access?: ProjectToolAccess[];

  @extension("x-dimension", "length")
  engagement?: Records.Common.quantity_fact;

  @extension("x-dimension", "torque")
  torque?: Records.Common.quantity_fact;

  retention?: Records.Common.text_fact;
  service_access?: Records.Common.text_fact;

  /** The joint's edge distance: the criterion it must meet and the distance the design gives */
  edge_distance?: ProjectEdgeDistance;

  /** The insertion path of `part`: its offsets from the installed pose, in the receiving part's model frame, keeping the installed orientation. The part starts at start, passes via in order and arrives installed; the last leg runs along direction */
  path?: ProjectInsertionPath;

  @minLength(1)
  inspection?: string;

  /** place only: the later joining steps of its build that hold the placed part, or an open fact with its reason when no step holds it */
  retained_by?: ProjectRetainingSteps | Records.Common.fact_open;

  /** Written guidance for the step, which the build guide prints. No check reads it */
  @minItems(1)
  instructions?: Records.Common.nonblank_text[];

  /** hold: how long the part stays in its fixture, a time */
  @extension("x-dimension", "time")
  duration?: Records.Common.quantity_fact;

  /** hold or bench: what holds the part */
  fixture?: Records.Common.text;

  /** hold or bench: the part's up direction while it is held, in its own model frame */
  orientation?: Project.Shared.ProjectVec3;

  /** hold: the cure time and temperature of the adhesive or potting. Each counts only as a known fact with a datasheet source, and the hold lasts at least the cure time */
  cure?: ProjectCure;
}

/** An operation's kind: ADR-0021's 13 */
union ProjectOperationKind {
  "press_fit",
  "heat_set",
  "retaining_ring",
  "insert",
  "fasten",
  "join",
  "close",
  "adjust",
  "inspect",
  "disassemble",
  "place",
  "bench",
  "hold",
}

/** When a step is done: its kind and the one or two features it is judged on */
model ProjectAcceptance {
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
  features: ProjectFeatureName[];
}

/** A feature of a part's features.json */
@pattern("^[a-z][a-z0-9_]*$")
scalar ProjectFeatureName extends string;

/** A tool that must reach the step */
model ProjectToolAccess {
  @minLength(1)
  tool: string;

  capability?: Records.Common.profile_id;

  /** The direction the tool travels along to the engaged pose, in the receiving part's model frame: the step's `into` */
  approach?: Project.Shared.ProjectVec3;

  /** How far the tool travels along `approach` to the engaged pose: the envelope is backed out along it by this far, against the parts in place at the step's state */
  @extension("x-dimension", "length")
  reach?: Records.Common.quantity_fact;

  /** The tool's envelope geometry file, in the operated part's model frame at the engaged pose. The operated part is the step's `part`, or for a step that installs a sub-build's unit the unit's base, the part its bench step names. Only that part's composed placement moves the envelope into the assembly frame, and the rest of the unit moves with it */
  envelope?: Records.Common.text_fact;

  /** The part number of a project part whose built geometry is the tool's envelope, in place of envelope, in the same frame: the operated part's model frame at the engaged pose */
  envelope_part?: Project.Shared.ProjectPartNumber;
}

/** A joint's edge distance: the criterion (property edge_distance, a length bound with its source) and the distance the design gives */
model ProjectEdgeDistance {
  @extension(
    "allOf",
    #[
      #{ $ref: "../record/common.schema.json#/$defs/criterion" },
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
  distance: Records.Common.quantity_fact;
}

/** An insertion path: where it starts and the points it passes, as offsets from the installed pose */
model ProjectInsertionPath {
  start: Project.Shared.ProjectVec3;

  @minItems(1)
  via?: Project.Shared.ProjectVec3[];
}

/** A hold's cure: the time and, optionally, the temperature */
model ProjectCure {
  @extension("x-dimension", "time")
  time: Records.Common.quantity_fact;

  @extension("x-dimension", "temperature")
  temperature?: Records.Common.quantity_fact;
}

/** The ids of the joining steps that retain a placed part, each once */
@minItems(1)
@uniqueItems
model ProjectRetainingSteps is Project.Shared.ProjectEntityId[];

/** A motion case's id: lower case, digits, _ and -, starting with a letter, at most 64 characters, as the dynamics/hold request carries it */
@maxLength(64)
@pattern("^[a-z][a-z0-9_-]*$")
scalar ProjectMotionCaseId extends string;

/** One motion case (design-v8.8 M6.9). The scene starts with each joint at its `start`, and every joint but the `held` ones stays at that pose. Gravity and the payloads act for the duration, with each joint's friction and damping, and motion.hold measures how far each held joint drifts from its start: degrees for a revolute joint, mm for a prismatic one, on the subject `<case>/<joint>`. A held joint with no friction_nm has no figure to hold it, so its result is unknown with motion.friction_missing. Simulated motion is no clearance evidence: no collision check reads it. The object is closed */
@extension(
  "allOf",
  #[
    #{
      `if`: #{ required: #["duration"] },
      then: #{
        properties: #{
          duration: #{
            required: #["value"],
            properties: #{
              value: #{ exclusiveMinimum: 0 },
              units: #{ `enum`: #["s", "min", "h"] },
            },
          },
        },
      },
    },
    #{
      `if`: #{
        properties: #{
          duration: #{ properties: #{ units: #{ `const`: "s" } } },
        },
      },
      then: #{
        properties: #{
          duration: #{ properties: #{ value: #{ maximum: 3600 } } },
        },
      },
    },
    #{
      `if`: #{
        properties: #{
          duration: #{ properties: #{ units: #{ `const`: "min" } } },
        },
      },
      then: #{
        properties: #{
          duration: #{ properties: #{ value: #{ maximum: 60 } } },
        },
      },
    },
    #{
      `if`: #{
        properties: #{
          duration: #{ properties: #{ units: #{ `const`: "h" } } },
        },
      },
      then: #{
        properties: #{ duration: #{ properties: #{ value: #{ maximum: 1 } } } },
      },
    }
  ]
)
model ProjectMotionCase {
  id: ProjectMotionCaseId;

  /** The joints whose drift the case measures, each a revolute or prismatic joint of the assembly */
  @minItems(1)
  @maxItems(64)
  @uniqueItems
  held: Project.Shared.ProjectEntityId[];

  /** Gravity [x, y, z] in m/s^2, in the frame of the top assembly */
  gravity_m_s2: Project.Shared.ProjectVec3;

  /** How long the case runs: a single value, not an interval, above 0 and at most 3600 s, an hour, in s, min or h */
  @extension("x-dimension", "time")
  duration: global.Common.Quantity.quantity;

  /** The masses the case adds to the scene, such as a load the head carries */
  @maxItems(64)
  payload?: ProjectMotionPayload[];

  /** The case's figures for each joint, by joint id */
  @extension("propertyNames", Project.Shared.ProjectEntityId)
  joint?: Record<ProjectMotionJoint>;
}

/** A point mass on an occurrence. The object is closed */
@extension(
  "allOf",
  #[
    #{
      `if`: #{ required: #["mass"] },
      then: #{
        properties: #{
          mass: #{
            required: #["value"],
            properties: #{ value: #{ exclusiveMinimum: 0 } },
          },
        },
      },
    }
  ]
)
model ProjectMotionPayload {
  /** The instance path of the part occurrence that carries it. A path no part of the built scene has is motion.case_invalid, and the case isn't sent */
  @minLength(1)
  occurrence: string;

  /** The mass: a single value, not an interval, above 0 */
  @extension("x-dimension", "mass")
  mass: global.Common.Quantity.quantity;

  /** Where it sits, in the occurrence's frame, in project units */
  at: Project.Shared.ProjectVec3;
}

/** One joint's figures in a motion case. The object is closed */
model ProjectMotionJoint {
  /** The pose the joint starts at: degrees for a revolute joint, project units for a prismatic one. Omitted, its nominal */
  start?: float64;

  /** The joint's friction: a torque in N m for a revolute joint, a force in N for a prismatic one */
  friction_nm?: ProjectSourcedFigure;

  /** The joint's viscous damping: N m s/rad for a revolute joint, N s/m for a prismatic one. Omitted, none, which only lets a held joint drift further */
  damping?: ProjectSourcedFigure;
}

/** A figure and where it comes from, such as a bench measurement or a datasheet. Both are required, and a blank source is none. The object is closed */
model ProjectSourcedFigure {
  @minValue(0)
  value: float64;

  source: Records.Common.nonblank_text;
}

@@example(
  AssemblyFile,
  #{
    motion_case: #[
      #{
        id: "head-reach",
        held: #["j-003"],
        gravity_m_s2: #[0, 0, -9.81],
        duration: #{ value: 2, units: "s" },
        payload: #[
          #{
            occurrence: "head",
            mass: #{ value: 0.8, units: "kg" },
            at: #[0, 0, 30],
          }
        ],
        joint: #{
          `j-003`: #{
            start: 90,
            friction_nm: #{
              value: 0.6,
              source: "torque gauge on the built joint, 2026-12-20",
            },
            damping: #{ value: 0.01, source: "estimate" },
          },
        },
      }
    ],
  }
);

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

@@example(
  AssemblyFile,
  #{
    operation: #[
      #{
        id: "heat_set_base_bushing",
        kind: "heat_set",
        part: "LMP-0008",
        into: "LMP-0001",
        `interface`: "IF-001",
        direction: #[0, 0, -1],
        acceptance: #{ kind: "flush", features: #["top_end", "boss_top_face"] },
        instructions: #[
          "Press the bushing in with the iron at the insert's temperature until it sits flush"
        ],
      }
    ],
  }
);

@@example(
  ProjectOperation,
  #{
    id: "place_head",
    kind: "place",
    part: "LMP-0004",
    into: "LMP-0003",
    `interface`: "IF-006",
    direction: #[0, 0, -1],
    acceptance: #{ kind: "engaged", features: #["knuckle_seating_face"] },
    retained_by: #["press_head_pin"],
    instructions: #[
      "Set the head's knuckle into the upper link's clevis and hold it there"
    ],
  }
);

@@example(
  ProjectAcceptance,
  #{ kind: "seated", features: #["head_underside", "counterbore_floor"] }
);

@@example(
  ProjectToolAccess,
  #{
    tool: "M3 heat-set tip",
    approach: #[0, -1, 0],
    reach: #{
      status: "known",
      value: #{ value: 40, units: "mm" },
      basis: "measured",
      sources: #[
        #{
          kind: "user",
          reference: "Tip length measured on the bench iron",
          origin: "product owner",
          date: "2026-12-23",
        }
      ],
    },
  }
);

@@example(
  ProjectEdgeDistance,
  #{
    criterion: #{
      property: "edge_distance",
      operator: ">=",
      value: 2.4,
      units: "mm",
      source: #{
        kind: "datasheet",
        reference: "Heat-set insert installation guide, minimum wall around the hole",
        url: "https://example.com/insert-guide",
        accessed: "2026-12-23",
      },
    },
    distance: #{
      status: "unknown",
      reason: "the boss wall isn't measured on the built model yet",
    },
  }
);

@@example(ProjectInsertionPath, #{ start: #[0, 0, 30], via: #[#[0, 0, 10]] });

@@example(
  ProjectCure,
  #{
    time: #{
      status: "known",
      value: #{ value: 20, units: "min" },
      basis: "supplier_typical",
      sources: #[
        #{
          kind: "datasheet",
          reference: "Adhesive technical data sheet, fixture time at 23 deg C",
          url: "https://example.com/adhesive-tds",
          accessed: "2026-12-23",
        }
      ],
    },
    temperature: #{
      status: "unknown",
      reason: "the bench temperature isn't recorded",
    },
  }
);

@@example(ProjectRetainingSteps, #["press_head_pin", "fit_head_rings"]);

@@example(
  AssemblyFile,
  #{
    subassembly: #{ arm_sub: #{ title: "Arm" } },
    occurrence: #{
      arm_left: #{ `sub`: "arm_sub" },
      arm_right: #{ `sub`: "arm_sub", at: #[100, 0, 0] },
    },
    operation: #[
      #{
        id: "install_left_arm",
        kind: "place",
        part: "arm_sub@arm_left",
        into: "LMP-0001",
        direction: #[0, 0, -1],
        acceptance: #{ kind: "seated", features: #["arm_foot", "left_socket"] },
        retained_by: #["fasten_left_arm"],
      }
    ],
  }
);

@@example(ProjectUnitPlacementRef, "arm_sub@arm_right");
