// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The entity documents, .benchhand/version/entities/<kind>/<key>.json in every version commit (design-v8.7 §§2, 3;
// design-v4 §3, Entity JSON; bead bhn-gp6tx.5). A named save derives one document per entity from the captured
// project files; a key with / becomes a path, so the parameter LMP-0001/radius is entities/parameter/LMP-0001/radius.json.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/entities/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.0",
      note: """
        `store/entities.schema.json` 0.3.0 adds two kinds (bead `bhn-bn3w.9.27`, M6.10a): `exploration`, `benchhand.exploration/1`, the `exploration.toml` of `explorations/EX-nnn-<slug>/`, keyed `EX-nnn` from its folder's name, and `round`, `benchhand.round/1`, each `round-NN.toml` there, keyed `EX-nnn/NN`, its concepts inline. A round holds `sketches` beside its fields or `raw`, reserved like a decision's `body`: each sketch path a concept names that the version holds, relative to the exploration's folder, with the sha256 of its captured bytes, so a replaced image is a changed entity. A new kind is additive, so the minor version goes up. Migration note: none.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `store/entities.schema.json` 0.2.0 adds the kind `operation`, `benchhand.operation/1` (design-v8.7 §2, Assembly operations; M4.8, bead `bhn-hdcaj.8`): each `[[operation]]` of `assembly.toml` and `assembly/*.toml`, keyed by its id, with `order`, its 1-based place in the assembly sequence, which runs through each `assembly/<sub>.toml` in name order and then `assembly.toml`, so a sub-build in its own file comes before the step of the top that installs its unit. Like a stage's, the order is required beside the fields or `raw`, and reserved. A new kind is additive, so the minor version goes up. Migration note: none.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `store/entities.schema.json` (version `0.1.0`) is provisional and new. Its root, `EntityDocument`, is one entity's `.benchhand/version/entities/<kind>/<key>.json`, in RFC 8785 bytes, `{schema: "benchhand.<kind>/1", key, ...fields}` (design-v8.7 §§2, 3, with design-v4 §3; bead `bhn-gp6tx.5`). A key with `/` becomes a path, so the parameter `LMP-0001/radius` is `entities/parameter/LMP-0001/radius.json`. The fields are the entity's table as its project file holds it, since a representable but wrong file still saves, so the document is open and the project contracts judge the values. A value the fields can't carry, one that isn't a table or a table holding a reserved name, is whole under `raw`, and keeps the envelope. Process data has a schema id of its own: the hints entity `PN/<process>` is `benchhand.hints.<process>/1`, and a material's `[<id>.<process>]` nests in the material as `benchhand.material.<process>/1`. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.Entities;

/** Provisional: one entity document, in RFC 8785 bytes. schema names the entity's kind, benchhand.<kind>/1, and key its id; the path is entities/<kind>/<key>.json. The fields are the entity's table as its project file holds it, whether or not the table meets its project contract: a representable but wrong file still saves, and the save checks judge it (design-v8.7 §2, representable or not). A value the fields can't carry, one that isn't a table or a table that holds a name the document reserves (schema, key, raw, and order for a stage or an operation, body for a decision, or sketches for a round), is whole under raw instead. A process's data has a schema id of its own: a part's [hints.<process>] is the hints entity PN/<process>, benchhand.hints.<process>/1, and a material's [<id>.<process>] sub-table nests in the material as {schema: benchhand.material.<process>/1, ...fields}, or {schema, raw} for one the fields can't carry */
@summary("EntityDocument")
@id("https://benchhand.dev/contracts/store/entities.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
union EntityDocument {
  EntityFields,
  EntityRaw,
}

/** The schema id of every entity kind but hints, by its key: requirement (REQ-nnn) and decision (DR-nnn, its front matter with body, the Markdown below it); part (PN, the part.toml keys less the tables split out as entities of their own), parameter (PN/name; value holds a short form, and the long form's value, min and max are fields), input (PN/param, with input, the [build.inputs] name it binds), drawing (PN/drawing) and load_case (PN/id); subassembly, occurrence, joint and kit_line (their ids), and assembly (each other top-level name of assembly.toml and assembly/*.toml, by name); material and machine (their ids); interface (IF-nnn); operation (each [[operation]] of the assembly files, by its id, with order, its 1-based place in the assembly sequence: each assembly/<sub>.toml in name order, then assembly.toml); stage (its id, with order, its 1-based place in flow.toml), transition (from→to) and flow (each other top-level table of flow.toml, by name); exploration (EX-nnn, the exploration.toml of explorations/EX-nnn-<slug>/, keyed by its folder's name) and round (EX-nnn/NN, each round-NN.toml there, with sketches, the sha256 of each sketch its concepts name that the version holds). What can't be split stays whole where it is: a part's parameters, inputs, hints or drawing that isn't a table, and a hints table under a name that isn't a process id, stay in the part; a [[load_case]] array whose items aren't all tables with a string id stays in the part, a [[stages]] or [[transitions]] array whose items aren't all tables with string ids (id; from and to) is the flow entity of its name, and an assembly table of entries that isn't a table, and an [[operation]] array whose items aren't all tables with a string id, is the assembly entity of its name */
union EntityKindSchema {
  "benchhand.requirement/1",
  "benchhand.decision/1",
  "benchhand.part/1",
  "benchhand.parameter/1",
  "benchhand.input/1",
  "benchhand.drawing/1",
  "benchhand.load_case/1",
  "benchhand.subassembly/1",
  "benchhand.occurrence/1",
  "benchhand.joint/1",
  "benchhand.kit_line/1",
  "benchhand.assembly/1",
  "benchhand.material/1",
  "benchhand.machine/1",
  "benchhand.interface/1",
  "benchhand.operation/1",
  "benchhand.stage/1",
  "benchhand.transition/1",
  "benchhand.flow/1",
  "benchhand.exploration/1",
  "benchhand.round/1",
}

/** The schema id of a hints entity, PN/<process>: the part's hints for one process, typed by that process's plugin. A process with no plugin keeps its table as the file holds it */
@pattern("^benchhand\\.hints\\.[a-z][a-z0-9_]*/1$")
scalar EntityHintsSchema extends string;

/** The schema id of a material's process sub-table, [<id>.<process>], typed by that process's plugin */
@pattern("^benchhand\\.material\\.[a-z][a-z0-9_]*/1$")
scalar EntityMaterialProcessSchema extends string;

/** An entity's id, which names its document's path below entities/<kind>/ with .json added. Each /-separated segment is a file or folder name: not empty, not . or .., not .git in any case, and no NUL. A key that can't be one is save.invalid */
@pattern("^[^/\\u0000]+(/[^/\\u0000]+)*$")
@extension("not", #{ pattern: "(^|/)(\\.{1,2}|[.][Gg][Ii][Tt])(/|$)" })
scalar EntityKey extends string;

/** An entity whose table the document carries as its fields, so it holds no raw (the model's not refuses one: a value under raw is an EntityRaw). A stage has order, its 1-based place in flow.toml, an operation order, its 1-based place in the assembly sequence, a decision body, its Markdown below its front matter, and a round sketches, the sha256 of each sketch it names; an input binding has input, the [build.inputs] name it binds, as the file holds it. For any other kind, order, body, input and sketches are fields of its table like any other, of any JSON type. The five are declared without a description, so each is any JSON value in every generated type (an annotated property types as an object in TypeScript) */
@extension("not", #{ required: #["raw"] })
@extension(
  "allOf",
  #[
    #{
      `if`: #{
        properties: #{
          schema: #{ `enum`: #["benchhand.stage/1", "benchhand.operation/1"] },
        },
      },
      then: #{
        required: #["order"],
        properties: #{ order: #{ type: "integer", minimum: 1 } },
      },
    },
    #{
      `if`: #{ properties: #{ schema: #{ `const`: "benchhand.decision/1" } } },
      then: #{
        required: #["body"],
        properties: #{ body: #{ type: "string" } },
      },
    },
    #{
      `if`: #{ properties: #{ schema: #{ `const`: "benchhand.round/1" } } },
      then: #{
        required: #["sketches"],
        properties: #{
          sketches: #{ $ref: "entities.schema.json#/$defs/EntitySketches" },
        },
      },
    },
    #{
      `if`: #{ properties: #{ schema: #{ `const`: "benchhand.input/1" } } },
      then: #{ required: #["input"] },
    },
    #{
      `if`: #{ properties: #{ schema: #{ `const`: "benchhand.material/1" } } },
      then: #{
        patternProperties: #{
          `^[a-z][a-z0-9_]*$`: #{
            `if`: #{ type: "object" },
            then: #{
              $ref: "entities.schema.json#/$defs/EntityMaterialProcess",
            },
          },
        },
      },
    }
  ]
)
model EntityFields {
  schema: EntityKindSchema | EntityHintsSchema;
  key: EntityKey;
  raw?: unknown;
  order?: unknown;
  body?: unknown;
  input?: unknown;
  sketches?: unknown;
  ...Record<unknown>;
}

/** An entity whose value the fields can't carry: raw holds it whole. A stage or an operation keeps its order, a decision its body and a round its sketches beside it */
@extension(
  "allOf",
  #[
    #{
      `if`: #{
        properties: #{
          schema: #{ `enum`: #["benchhand.stage/1", "benchhand.operation/1"] },
        },
      },
      then: #{ required: #["order"] },
      `else`: #{ not: #{ required: #["order"] } },
    },
    #{
      `if`: #{ properties: #{ schema: #{ `const`: "benchhand.decision/1" } } },
      then: #{ required: #["body"] },
      `else`: #{ not: #{ required: #["body"] } },
    },
    #{
      `if`: #{ properties: #{ schema: #{ `const`: "benchhand.round/1" } } },
      then: #{ required: #["sketches"] },
      `else`: #{ not: #{ required: #["sketches"] } },
    }
  ]
)
model EntityRaw {
  schema: EntityKindSchema | EntityHintsSchema;
  key: EntityKey;
  raw: unknown;

  /** A stage's 1-based place in flow.toml, or an operation's in the assembly sequence */
  @minValue(1)
  order?: int32;

  /** A decision's Markdown, below its front matter */
  body?: string;

  sketches?: EntitySketches;
}

/** A round's sketches: each sketch path a concept names that the version holds, relative to the exploration's folder, with the sha256 of its captured bytes */
@extension(
  "propertyNames",
  #{ pattern: "^sketches/[a-z0-9][a-z0-9_-]*\\.(png|jpg|jpeg|webp)$" }
)
model EntitySketches is Record<EntitySha256>;

/** A sha256, 64 lower-case hex digits */
@pattern("^[0-9a-f]{64}$")
scalar EntitySha256 extends string;

/** A material's process sub-table, nested in the material under its process id: every table field of a material whose name is a process id is one. It holds the sub-table's fields, or raw, the sub-table whole, of any JSON type, when they can't be carried beside schema */
@extension(
  "oneOf",
  #[
    #{ not: #{ required: #["raw"] } },
    #{ required: #["raw"], maxProperties: 2 }
  ]
)
model EntityMaterialProcess {
  schema: EntityMaterialProcessSchema;
  raw?: unknown;
  ...Record<unknown>;
}

@@example(
  EntityDocument,
  #{
    schema: "benchhand.parameter/1",
    key: "LMP-0004/wall",
    value: 2.4,
    min: 1.6,
    max: 4,
  }
);

@@example(
  EntityDocument,
  #{ schema: "benchhand.input/1", key: "LMP-0001/font_path", input: "font" }
);

@@example(
  EntityDocument,
  #{
    schema: "benchhand.hints.fdm/1",
    key: "LMP-0001/fdm",
    orientation: "as-modelled",
  }
);

@@example(
  EntityDocument,
  #{
    schema: "benchhand.stage/1",
    key: "concept",
    order: 1,
    id: "concept",
    title: "Concept",
    guides: #{},
    outputs: #[],
  }
);

@@example(
  EntityDocument,
  #{ schema: "benchhand.requirement/1", key: "REQ-009", raw: "not a table" }
);

@@example(
  EntityDocument,
  #{
    schema: "benchhand.material/1",
    key: "petg",
    name: "PETG",
    density_g_cm3: 1.27,
    fdm: #{
      schema: "benchhand.material.fdm/1",
      nozzle_c: #[230, 250],
      bed_c: #[70, 90],
      enclosure: "none",
    },
  }
);
