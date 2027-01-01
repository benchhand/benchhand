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
        `provider/listing.schema.json` (version `0.1.0`) is provisional and new. It holds the admin tool `provider.list`, which `benchhand providers` runs, and its payload, `ProviderListing` (beads `bhn-sdf1k`, `bhn-3ed7c`). `ProviderListInput` takes `all`, false by default. The listing holds the providers the project selects, or with `all` every provider discovery found, each with its `state` (`ready`, `missing` or `unknown`), the `reason` and `fix` of a state that isn't ready, its kinds and its `cli` entries. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Provider.Listing;

const providerListTool: Tool.Descriptor.ToolDescriptor = #{
  name: "provider.list",
  title: "List the providers",
  description: "Lists the providers the project selects, or with all every provider found, each with its state, ready, missing or unknown, and its subcommands. The state is what can be known without starting a provider: ready needs its environment built and what its manifest names met, missing needs a prerequisite that isn't there, and unknown says that nothing showed either. It starts no provider, builds nothing and changes no record file, sealed output, release or flow state. `benchhand <provider> probe` starts the provider and checks it",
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

/** One provider: where it was found, whether the project selects it, its state and what it offers. reason and fix say why the state isn't ready and what resolves it, and are there for every state but ready */
@extension(
  "if",
  #{
    properties: #{ state: #{ `enum`: #["missing", "unknown"] } },
    required: #["state"],
  }
)
@extension("then", #{ required: #["reason"] })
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
  reason?: string;

  @minLength(1)
  @maxLength(1024)
  fix?: string;

  @maxItems(16)
  kinds: Provider.Protocol.HookKind[];

  /** The provider's `cli` entries, run as `benchhand <name> <command>` once the project selects it */
  @maxItems(32)
  commands: ProviderCommand[];
}

/** ready: the provider's environment is built and what its manifest names is met. missing: a prerequisite isn't there. unknown: nothing showed either, and starting the provider would */
union ProviderState {
  "ready",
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
        state: "ready",
        kinds: #["solver", "cli"],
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
        reason: "No supported FreeCAD was found, so drawings, assemblies and FEA are unavailable.",
        fix: "Run benchhand setup to download a supported FreeCAD.",
        kinds: #["cli", "cad-app"],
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
@@example(ProviderListing, #{ all: true, providers: #[] });
