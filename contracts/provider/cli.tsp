// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The inputs of the `benchhand <provider> <cmd>` mount and its two descriptors, one for each access of a `cli`
// entry (spec 010, FR-051 to FR-054, A-15; data-model.md, "The provider CLI mount"; lead decision 010-Q1). The
// caller gives the provider, the entry's name and its words. The host chooses the cli/run request's
// projectRoot and outDir, so no input names a path. The payload is the protocol's CliRunResult.

import "@typespec/json-schema";
import "./manifest.tsp";
import "./protocol.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/provider/cli/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `provider/cli.schema.json` (version `0.2.0`) is provisional. Version `0.1.1` changes only the `providerCliAdmin` descriptor, with no shape change (bead `bhn-mol-rk7c.11`). The descriptor sets `tool/descriptor` 0.2.0's `cli_command` to `benchhand <provider> <admin-cmd>`, the mount's form for an admin entry (spec 010, FR-051). Its `<provider>` is the input's `provider`, and its `<admin-cmd>` is the input's `command`. `registry.json` carries the field, and the chain's refusal of `provider.cli_admin` on `mcp` and `debug` names that command. The published schema accepts the same instances as before. Migration note: none.
        
        History: version `0.1.0` was the first version. It holds the inputs of the `benchhand <provider> <cmd>` mount (spec 010, FR-051 to FR-053, lead decision 010-Q1). Its root, `ProviderCliArguments`, is what the caller gives: `provider`, spec 010's `Provider.Manifest.ProviderName`; `command`, the entry's `Provider.Protocol.CliCommandName`; and `args`, a list of words that defaults to empty. The object is closed, so an input that names `projectRoot` or `outDir` is refused: the host chooses both for the `cli/run` request. `ProviderCliReadInput` and `ProviderCliAdminInput` spread the root. They carry the `providerCliRead` descriptor (`provider.cli`, access `read`) and the `providerCliAdmin` descriptor (`provider.cli_admin`, access `admin`, which no MCP surface offers), both of class `none`, mode `sync` and phase 4, with no idempotency key and no flag. The payload of both is `Provider.Protocol.CliRunResult`. The contract moves to `1.0.0` with the mount in phase 4. Migration note: none, because the contract is new.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `provider/cli.schema.json` moves from 0.1.1 to 0.2.0.
        """,
    }
  ]
)
namespace Provider.Cli;

const providerCliRead: Tool.Descriptor.ToolDescriptor = #{
  name: "provider.cli",
  title: "Run a provider's diagnostic subcommand",
  description: "Starts the named provider in its environment and runs one of its `read` subcommands through the provider protocol's `cli/run` hook. Changes no record file, sealed output, release or flow state. The provider must be installed, and must declare the subcommand with access `read`.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 4,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

const providerCliAdmin: Tool.Descriptor.ToolDescriptor = #{
  name: "provider.cli_admin",
  title: "Run a provider's environment subcommand",
  description: "Starts the named provider in its environment and runs one of its `admin` subcommands through `cli/run`. Changes only that provider's own environment, and no record file, sealed output, release or flow state. Runs only from the command line. The provider must declare the subcommand with access `admin`.",
  access: "admin",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 4,
  cli_command: "benchhand <provider> <admin-cmd>",
  annotations: #{
    read_only: false,
    destructive: true,
    idempotent: false,
    open_world: true,
  },
};

/** Provisional: what the caller of `benchhand <provider> <cmd>` gives, which both input models spread (lead decision 010-Q1). The host chooses the cli/run request's projectRoot and outDir, so the object is closed and names no path */
@summary("benchhand provider CLI arguments, provisional")
@id("https://benchhand.dev/contracts/provider/cli.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
model ProviderCliArguments {
  /** The provider whose `cli` entry runs */
  provider: Provider.Manifest.ProviderName;

  /** The name of the provider's `cli` entry */
  command: Provider.Protocol.CliCommandName;

  /** The words after the entry's name, possibly none */
  args?: string[] = #[];
}

/** The arguments of provider.cli, which runs a provider's `cli` entry of access read */
@extension("x-tool", providerCliRead)
@extension("x-tool-payload", Provider.Protocol.CliRunResult)
model ProviderCliReadInput {
  ...ProviderCliArguments;
}

/** The arguments of provider.cli_admin, which runs a provider's `cli` entry of access admin, from the command line only */
@extension("x-tool", providerCliAdmin)
@extension("x-tool-payload", Provider.Protocol.CliRunResult)
model ProviderCliAdminInput {
  ...ProviderCliArguments;
}

@@example(
  ProviderCliArguments,
  #{ provider: "solver-calculix", command: "probe" }
);
@@example(
  ProviderCliReadInput,
  #{ provider: "solver-calculix", command: "probe", args: #["--verbose"] }
);
@@example(
  ProviderCliAdminInput,
  #{ provider: "solver-calculix", command: "rebuild", args: #[] }
);
