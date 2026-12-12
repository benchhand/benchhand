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
@baseUri("https://benchhand.github.io/benchhand/contracts/provider/cli/")
namespace Provider.Cli;

const providerCliRead: Tool.Descriptor.ToolDescriptor = #{
  name: "provider.cli",
  title: "Run a provider's diagnostic subcommand",
  description: "Starts the named provider in its environment and runs one of its `read` subcommands through the provider protocol's `cli/run` hook. Changes no record file, sealed output, release or flow state. The provider must be installed, and must declare the subcommand with access `read`.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 4,
  annotations: #{
    read_only: true,
    destructive: false,
    idempotent: true,
    open_world: false,
  },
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
@id("https://benchhand.github.io/benchhand/contracts/provider/cli.schema.json")
@extension("x-version", "0.1.1")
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
