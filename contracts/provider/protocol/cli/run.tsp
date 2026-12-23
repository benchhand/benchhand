// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// cli/run: its params, `input` and result. Part of provider/protocol: protocol.tsp imports it, in order.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

namespace Provider.Protocol;

model CliRunInput {
  command: CliCommandName;

  /** The words after the entry's name, possibly none. */
  args: string[];
}

model CliRunParams {
  ...OmitProperties<HookParamsBase, "input">;
  input: CliRunInput;
}

union CliRunResult {
  HookResultBase,
}

@@example(CliRunInput, #{ command: "probe", args: #[] });

@@example(
  CliRunParams,
  #{
    projectRoot: "/work/lamp",
    outDir: "/work/lamp/out",
    input: #{ command: "probe", args: #["--verbose"] },
  }
);
