// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The arguments and the payload of provider.list, which `benchhand providers` runs (beads bhn-sdf1k, bhn-3ed7c; spec
// 010, FR-036, FR-045). An admin tool: the MCP server doesn't offer it. It reads spec 010's inspection, which starts no
// provider, so the state of each provider is what can be known without starting it; `benchhand <provider> probe` is
// the check that runs it.

import "@typespec/json-schema";
import "../tool/descriptor.tsp";
import "./manifest.tsp";
import "./protocol.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}provider/listing/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `provider/listing.schema.json` (version `0.1.0`) is provisional and new. It holds the admin tool `provider.list`, which `benchhand providers` runs, and its payload, `ProviderListing` (beads `bhn-sdf1k`, `bhn-3ed7c`). `ProviderListInput` takes `all`, false by default. The listing holds the providers the project selects, or with `all` every provider discovery found, each with its `state` (`missing` or `unknown`), the `reason` of the state and its `fix` when there is one, its kinds, its `cli` entries, and `mounted`, whether `benchhand <name> <command>` reaches them, with the `unmounted` reason when it doesn't. There is no `ready`: a listing that starts nothing and runs no program has no evidence that a provider runs (PR #1816 review r1). Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Provider.Listing;

const providerListTool: Tool.Descriptor.ToolDescriptor = #{
  name: "provider.list",
  title: "List the providers",
  description: "Lists the providers the project selects, or with all every provider found, each with its state, missing or unknown, and its subcommands, and whether they are mounted. The state is what can be read without running a program: missing needs a prerequisite that isn't there, and unknown says why nothing showed more. It starts no provider, runs no program, builds nothing and changes no record file, sealed output, release or flow state. `benchhand <provider> probe` starts the provider and checks it",
  access: "admin",
  stage_gate_class: "none",
  execution_mode: "sync",
  cli_command: "benchhand providers",
  phase: 4,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

/** Provisional: the arguments of provider.list, which benchhand providers runs. all lists every provider found, those the project doesn't select included; false, the default, lists the selected ones. The payload is ProviderListing */
@summary("benchhand providers arguments, provisional")
@id("${ID_PREFIX}provider/listing.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-tool", providerListTool)
@extension("x-tool-payload", ProviderListing)
model ProviderListInput {
  all?: boolean = false;
}

/** The payload of provider.list: the providers in the order discovery lists them, those the project selects first */
model ProviderListing {
  /** Whether the listing holds every provider found, not only the selected ones */
  all: boolean;

  @maxItems(256)
  providers: ProviderEntry[];
}

/** One provider: where it was found, whether the project selects it, its state and what it offers. reason says why the state is what it is, and fix what resolves it when something does. unmounted says why its commands aren't reachable, and is there exactly when mounted is false */
@extension(
  "if",
  #{ properties: #{ mounted: #{ `const`: false } }, required: #["mounted"] }
)
@extension("then", #{ required: #["unmounted"] })
@extension("else", #{ not: #{ required: #["unmounted"] } })
model ProviderEntry {
  name: Provider.Manifest.ProviderName;

  @minLength(1)
  @maxLength(64)
  version: string;

  source: ProviderSource;

  /** Whether the project selects the provider, so that its subcommands are mounted and its hooks run */
  selected: boolean;

  state: ProviderState;

  @minLength(1)
  @maxLength(1024)
  reason: string;

  @minLength(1)
  @maxLength(1024)
  fix?: string;

  @maxItems(16)
  kinds: Provider.Protocol.HookKind[];

  /** Whether `benchhand <name> <command>` reaches the commands: the project selects the provider, its manifest isn't refused, it declares commands and no core command takes its name */
  mounted: boolean;

  /** Why the commands aren't reachable, when mounted is false */
  @minLength(1)
  @maxLength(1024)
  unmounted?: string;

  /** The provider's `cli` entries, as its manifest declares them; run as `benchhand <name> <command>` when mounted */
  @maxItems(32)
  commands: ProviderCommand[];
}

/** missing: a prerequisite isn't there. unknown: nothing a listing reads showed more, and the provider's probe, which starts it, would */
union ProviderState {
  "missing",
  "unknown",
}

/** Where discovery found the provider */
union ProviderSource {
  "builtin",
  "settings",
  "entry-point",
}

/** One `cli` entry of a provider */
model ProviderCommand {
  name: Provider.Protocol.CliCommandName;

  @maxLength(512)
  summary?: string;

  access: "read" | "admin";
}

@@example(ProviderListInput, #{});
@@example(ProviderListInput, #{ all: true });
@@example(
  ProviderListing,
  #{
    all: false,
    providers: #[
      #{
        name: "solver-calculix",
        version: "0.1.0",
        source: "builtin",
        selected: true,
        state: "unknown",
        reason: "a listing runs neither Python nor uv, which its environment's key takes, so whether that environment is built is unknown, and so is whether the provider runs",
        fix: "Run benchhand solver-calculix probe to start it and check it, or benchhand doctor --warm to build it.",
        kinds: #["solver", "cli"],
        mounted: true,
        commands: #[
          #{
            name: "probe",
            summary: "Check that gmsh and ccx are there in a version this provider accepts, and report both.",
            access: "read",
          }
        ],
      },
      #{
        name: "freecad",
        version: "0.0.0",
        source: "builtin",
        selected: true,
        state: "missing",
        reason: "no FreeCAD executable is there: not FREECADCMD, a managed install, PATH or the usual app folders",
        fix: "Run benchhand setup to download a supported FreeCAD, or set FREECADCMD to one.",
        kinds: #["cli", "cad-app"],
        mounted: true,
        commands: #[
          #{
            name: "probe",
            summary: "Check the FreeCAD in use: its version, its Python, its modules and a document round trip.",
            access: "read",
          }
        ],
      }
    ],
  }
);
@@example(
  ProviderListing,
  #{
    all: true,
    providers: #[
      #{
        name: "topopt-scikit",
        version: "0.1.0",
        source: "builtin",
        selected: false,
        state: "unknown",
        reason: "the project doesn't select it, so nothing of it was looked at",
        kinds: #["solver", "cli"],
        mounted: false,
        unmounted: "the project doesn't select it, so its commands aren't mounted",
        commands: #[#{ name: "probe", access: "read" }],
      }
    ],
  }
);
@@example(ProviderListing, #{ all: true, providers: #[] });
