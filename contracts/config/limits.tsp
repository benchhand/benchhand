// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The arguments and the payload of config.list, config.get and config.set, which `benchhand config` runs
// (spec 009, FR-071 to FR-075). The registry of named limits is benchhand_core.config.limits.
// The tools read and write it through this contract.

import "@typespec/json-schema";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/config/limits/")
@extension(
  "x-history",
  #[
    #{
      version: "0.5.0",
      note: """
        `config/limits.schema.json` 0.5.0 changes one example, which named `flow.max_view_packets`, a limit that bead `bhn-04j49` retires (`config/benchhand` 0.25.0), to `flow.max_issues`. No shape changes. Migration note: none.
        """,
    },
    #{
      version: "0.4.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `config/limits.schema.json` moves from 0.3.1 to 0.4.0.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `config/limits.schema.json` (version `0.1.0`) is provisional. Its root, `LimitList`, is the payload of `config.list`, `config.get` and `config.set`, the admin tools that `benchhand config list|get|set` runs (spec 009, FR-071 to FR-075; ADR-0024). `limits` holds one `LimitReport` per limit, sorted by name, and `get` and `set` give the one they name. A report holds the limit's `name`, `owner`, `value`, `default`, `minimum`, `ceiling`, `unit` and `source`. The units and the sources are the values of the limit registry in `benchhand_core.config.limits`. An `allOf` of conditionals asks a `user` or `project` source for its `file` and refuses a `file` on a `default` or `cli` source. The order `minimum`, `default`, `ceiling` is the registry's rule, not the schema's. The three inputs are `$defs`: `LimitListInput` has no field, `LimitGetInput` has the `name`, and `LimitSetInput` has the `name`, the `value` and the `target`, `user` or `project`. The body checks a value against the entry's range, not this contract. Each input carries its descriptor, `configListTool`, `configGetTool` or `configSetTool`. Migration note: none, because the contract is new. Version `0.3.0` removes `project_may_raise` from `LimitReport`, and `config.set` no longer refuses a project value above the layers below it: precedence is plain (ADR-0026, which replaces ADR-0024 decision 5). The change refuses a report that `0.2.0` required, a breaking change that a 0.x contract announces with a minor version. Migration note: a consumer stops reading `project_may_raise`. Version `0.3.1` changes only the examples, so they name limits that are still settings, in place of the nine that security cut S24 retired: six became fixed constants and the three `rules.*` keys have no replacement. The shape is unchanged. Migration note: none.
        """,
    }
  ]
)
namespace Config.Limits;

const configListTool: Tool.Descriptor.ToolDescriptor = #{
  name: "config.list",
  title: "List the limits",
  description: "Reports every registered limit with its value, default, minimum, ceiling, unit and source. The source is the default, the user's benchhand.toml, the project's benchhand.toml or --limit. Merges the project's file only inside a project. Writes nothing.",
  access: "admin",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: #{
    read_only: true,
    destructive: false,
    idempotent: true,
    open_world: false,
  },
};

const configGetTool: Tool.Descriptor.ToolDescriptor = #{
  name: "config.get",
  title: "Show a limit",
  description: "Reports one registered limit with its value, default, minimum, ceiling, unit and source. Refuses a name that no entry has. Writes nothing.",
  access: "admin",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: #{
    read_only: true,
    destructive: false,
    idempotent: true,
    open_world: false,
  },
};

const configSetTool: Tool.Descriptor.ToolDescriptor = #{
  name: "config.set",
  title: "Set a limit",
  description: "Writes one limit's value into the user's benchhand.toml, or into the project's. Keeps the file's comments, order and layout, and changes no other key. Creates a missing file. Before it writes, it refuses a name that no entry has and a value outside the entry's range.",
  access: "admin",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: #{
    read_only: false,
    destructive: false,
    idempotent: true,
    open_world: false,
  },
};

/** Provisional: the limit list, the payload of config.list, config.get and config.set (spec 009, FR-075). limits holds one LimitReport per limit, sorted by name. get and set give the one limit they name */
@summary("benchhand limit list, provisional")
@id("https://benchhand.dev/contracts/config/limits.schema.json")
@extension("x-version", "0.5.0")
@extension("x-status", "provisional")
model LimitList {
  /** One entry per limit, sorted by name */
  limits: LimitReport[];
}

/** The arguments of config.list, which benchhand config list runs. --project DIR names the project whose file joins the merge. Outside a project the merge has no project layer */
@extension("x-tool", configListTool)
@extension("x-tool-payload", LimitList)
model LimitListInput is Tool.Descriptor.NoArguments;

/** The arguments of config.get, which benchhand config get runs */
@extension("x-tool", configGetTool)
@extension("x-tool-payload", LimitList)
model LimitGetInput {
  name: LimitName;
}

/** The arguments of config.set, which benchhand config set runs. The body checks value against the entry's minimum and ceiling, not this contract */
@extension("x-tool", configSetTool)
@extension("x-tool-payload", LimitList)
model LimitSetInput {
  name: LimitName;

  /** The value to write */
  value: integer;

  /** The file to write: the user's benchhand.toml, or with --project DIR that project's */
  target: "user" | "project";
}

/** One registered limit and its value in force (FR-071 to FR-075). minimum is at most default, and default at most ceiling, which the registry enforces. file names the file that set the value. A user or project source needs it, and a default or cli source takes none */
@extension(
  "allOf",
  #[
    #{
      `if`: #{
        properties: #{ source: #{ `enum`: #["user", "project"] } },
        required: #["source"],
      },
      then: #{ required: #["file"] },
    },
    #{
      `if`: #{
        properties: #{ source: #{ `enum`: #["default", "cli"] } },
        required: #["source"],
      },
      then: #{ not: #{ required: #["file"] } },
    }
  ]
)
model LimitReport {
  name: LimitName;

  /** The spec that registered the limit, such as 009 */
  @minLength(1)
  owner: string;

  /** The value in force */
  value: integer;

  /** The entry's default, from its owner's settings model */
  default: integer;

  /** The entry's minimum, from its owner's settings model */
  minimum: integer;

  /** The entry's hard ceiling */
  ceiling: integer;

  /** What the limit counts */
  unit: LimitUnit;

  /** The layer that set the value: the default, the user's file, the project's file or --limit */
  source: LimitSource;

  /** The file that set the value, shown with ~ for the home folder (FR-065). Only for a user or project source */
  @minLength(1)
  file?: string;
}

/** What a limit counts (ADR-0024, decision 2). The registry in benchhand_core.config.limits uses this vocabulary. attempts counts tries in a row, and chars counts the characters of a text */
enum LimitUnit {
  bytes,
  entries,
  levels,
  seconds,
  milliseconds,
  days,
  attempts,
  chars,
}

/** The layer that set a limit's value (FR-072): the default, the user's file, the project's file or --limit. The registry in benchhand_core.config.limits uses this vocabulary */
enum LimitSource {
  default,
  user,
  project,
  cli,
}

/** A limit's name, `<table>.<field>` in benchhand.toml, such as providers.hook_timeout_s */
@extension("x-inline", true)
@pattern("^[a-z][a-z0-9_]*\\.[a-z][a-z0-9_]*$")
scalar LimitName extends string;

@@example(LimitListInput, #{});
@@example(LimitGetInput, #{ name: "providers.hook_timeout_s" });
@@example(
  LimitSetInput,
  #{ name: "providers.long_hook_timeout_s", value: 7200, target: "user" }
);
@@example(
  LimitSetInput,
  #{ name: "providers.hook_timeout_s", value: 120, target: "project" }
);
@@example(
  LimitList,
  #{
    limits: #[
      #{
        name: "assembly.max_depth",
        owner: "006",
        value: 64,
        default: 32,
        minimum: 1,
        ceiling: 256,
        unit: LimitUnit.levels,
        source: LimitSource.cli,
      },
      #{
        name: "flow.max_issues",
        owner: "001",
        value: 100,
        default: 100,
        minimum: 1,
        ceiling: 1600,
        unit: LimitUnit.entries,
        source: LimitSource.default,
      },
      #{
        name: "providers.hook_timeout_s",
        owner: "010",
        value: 120,
        default: 300,
        minimum: 1,
        ceiling: 4800,
        unit: LimitUnit.seconds,
        source: LimitSource.project,
        file: "~/projects/lamp/benchhand.toml",
      },
      #{
        name: "providers.long_hook_timeout_s",
        owner: "010",
        value: 7200,
        default: 3600,
        minimum: 1,
        ceiling: 57600,
        unit: LimitUnit.seconds,
        source: LimitSource.user,
        file: "~/.config/benchhand/benchhand.toml",
      }
    ],
  }
);
