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
@baseUri("https://benchhand.github.io/benchhand/contracts/env/warm/")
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
@id("https://benchhand.github.io/benchhand/contracts/env/warm.schema.json")
@extension("x-version", "0.1.0")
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
