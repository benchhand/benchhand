// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The env.warm tool, which benchhand doctor --warm runs (spec 009, FR-024 and FR-054; plan Contracts 5; data
// model, "Warm-up"). Each environment's warm-up state is spec 010's WarmState, by $ref, so no field of it is
// copied here.

import "@typespec/json-schema";
import "../provider/manifest.tsp";
import "../provider/warm-state.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/env/warm/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `env/warm.schema.json` (version `0.2.0`) is provisional and new. Its root, `WarmInput`, is `Tool.Descriptor.NoArguments`: `env.warm`, the admin tool that `benchhand doctor --warm` runs, takes no arguments (spec 009, FR-024 and FR-054; bead `bhn-6u5n`). The root carries the `envWarmTool` descriptor, offered on the `cli` surface only, and the payload is `WarmReport`. `WarmReport` holds `environments`, one `WarmEnvironment` per provider environment. Each has `environment`, the provider's name as `provider/manifest`'s `ProviderName`, `warm`, a `$ref` to `provider/warm-state`'s `WarmState` with spec 010's four warm-up values (`missing`, `running`, `stopped`, `finished`) and the progress line, and `reused`, whether the call found the warm-up already running and started no second one. No field of `WarmState` is copied here. An `if` and `then` refuse `reused: true` on a `missing` state, because a reused warm-up was recorded. The object is closed. The generated Python model leaves out the conditional, so a reader checks a raw value with `benchhand_contracts.violations`. The body of `env.warm` lands in bead `bhn-mol-rk7c.1`; until then the call fails with `tool.not_built`. Migration note: none, because the contract is new.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `env/warm.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Env.Warm;

const envWarmTool: Tool.Descriptor.ToolDescriptor = #{
  name: "env.warm",
  title: "Warm the provider environments",
  description: "Starts building the missing provider environments in the background, or reuses a warm-up that already runs, and reports each environment's state and progress.",
  access: "admin",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 4,
  annotations: #{
    read_only: false,
    destructive: false,
    idempotent: true,
    open_world: true,
  },
};

/** Provisional: the arguments of env.warm, the admin tool that benchhand doctor --warm runs (spec 009, FR-024 and FR-054). It takes none. The payload is WarmReport */
@summary("benchhand env warm arguments, provisional")
@id("https://benchhand.dev/contracts/env/warm.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension("x-tool", envWarmTool)
@extension("x-tool-payload", WarmReport)
model WarmInput is Tool.Descriptor.NoArguments;

/** What one env.warm call started or reused: one entry per provider environment, with its warm-up state and progress, and whether the call reused a warm-up that already ran (FR-024). The call returns once the warm-up runs, so it reports no build's outcome */
model WarmReport {
  environments: WarmEnvironment[];
}

/** One provider environment. warm is spec 010's WarmState, which owns the four warm-up values and the progress line. reused says the call found the warm-up that covers this environment already running, so it started no second one; a reused warm-up was recorded, so its state is never missing */
@extension(
  "if",
  #{ properties: #{ reused: #{ `const`: true } }, required: #["reused"] }
)
@extension(
  "then",
  #{
    properties: #{
      warm: #{ properties: #{ state: #{ not: #{ `const`: "missing" } } } },
    },
  }
)
model WarmEnvironment {
  /** The provider whose environment this is, by its name */
  environment: Provider.Manifest.ProviderName;

  /** The environment's warm-up state and progress (spec 010, FR-036) */
  warm: Provider.Warm.WarmState;

  /** Whether the call found the warm-up already running and reused it (FR-024) */
  reused: boolean;
}

@@example(WarmInput, #{});
@@example(WarmReport, #{ environments: #[] });
@@example(
  WarmReport,
  #{
    environments: #[
      #{
        environment: "kernel-cadquery",
        warm: #{ state: "running", progress: "Downloading cadquery (1.2 MiB)" },
        reused: false,
      },
      #{
        environment: "kernel-build123d",
        warm: #{ state: "running", progress: "resolving" },
        reused: false,
      },
      #{
        environment: "solver-calculix",
        warm: #{ state: "missing" },
        reused: false,
      }
    ],
  }
);
@@example(
  WarmReport,
  #{
    environments: #[
      #{
        environment: "kernel-cadquery",
        warm: #{ state: "running" },
        reused: true,
      },
      #{
        environment: "kernel-build123d",
        warm: #{ state: "finished" },
        reused: true,
      },
      #{
        environment: "solver-calculix",
        warm: #{ state: "stopped" },
        reused: true,
      }
    ],
  }
);
