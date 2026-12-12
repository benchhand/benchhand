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
@baseUri("https://benchhand.github.io/benchhand/contracts/config/limits/")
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
@id("https://benchhand.github.io/benchhand/contracts/config/limits.schema.json")
@extension("x-version", "0.3.1")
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
        name: "flow.max_view_packets",
        owner: "001",
        value: 200,
        default: 200,
        minimum: 1,
        ceiling: 3200,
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
