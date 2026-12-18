// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The warm-up state of one provider environment (spec 010, FR-036; data model, EnvironmentState; spec 009,
// FR-024; ledger 009-M6). Spec 009's doctor report refers to it, so no contract holds a copy.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/provider/warm-state/")
namespace Provider.Warm;

/** Provisional: the warm-up state of one provider environment, which spec 009's doctor report reads (spec 010, FR-036; spec 009, FR-024). state is one of the four warm-up values. progress is the build tool's last output line, truncated to 512 bytes by the producer and never holding a line feed, or resolving while the environment key resolves; only a running warm-up has one, and a running one may have none yet. Availability and the failure are reported apart from it */
@summary("benchhand provider warm-up state, provisional")
@id("https://benchhand.github.io/benchhand/contracts/provider/warm-state.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension(
  "if",
  #{
    properties: #{ state: #{ `enum`: #["missing", "stopped", "finished"] } },
    required: #["state"],
  }
)
@extension("then", #{ not: #{ required: #["progress"] } })
model WarmState {
  state: WarmUpValue;

  /** The build tool's last output line, truncated to 512 bytes by the producer and on one line, or resolving while the key resolves. Only for a running warm-up */
  @minLength(1)
  @maxLength(512)
  @pattern("^[^\\n\\r]*$")
  progress?: string;
}

/** A warm-up value: missing (no warm-up recorded for this environment, which implies nothing about the cache), running (a warm-up builds it), stopped (a bound passed or the server ended, and the partial files were removed) or finished (the warm-up ended, built or failed) */
union WarmUpValue {
  "missing",
  "running",
  "stopped",
  "finished",
}

@@example(WarmState, #{ state: "missing" });
@@example(
  WarmState,
  #{ state: "running", progress: "Downloading cadquery (1.2 MiB)" }
);
@@example(WarmState, #{ state: "running", progress: "resolving" });
@@example(WarmState, #{ state: "running" });
@@example(WarmState, #{ state: "stopped" });
@@example(WarmState, #{ state: "finished" });
