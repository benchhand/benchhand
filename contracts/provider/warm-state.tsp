// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The warm-up state of one provider environment (spec 010, FR-036; data model, EnvironmentState; spec 009,
// FR-024; ledger 009-M6). Spec 009's doctor report refers to it, so no contract holds a copy.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/provider/warm-state/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `provider/warm-state.schema.json` (version `0.2.0`) is provisional and new. Its root, `WarmState`, is the warm-up state of one provider environment. Spec 009's doctor report reads it (spec 010 FR-036 and its data model's `EnvironmentState`, spec 009 FR-024, ledger 009-M6, bead `bhn-ovol5`). `state` is a `WarmUpValue`, one of the four warm-up values: `missing`, `running`, `stopped` or `finished`. `missing` means no warm-up is recorded for this environment and implies nothing about the cache. The optional `progress` is the progress line: the build tool's last output line, truncated to 512 bytes by the producer, or `resolving` while the environment key resolves. It is a non-empty string of at most 512 characters with no line feed or carriage return (`^[^\\n\\r]*$`). An `if` and `then` refuse a `progress` on any state but `running`. A running warm-up may carry none yet. The object is closed. Availability and the failure are reported apart from it. So is whether a warm-up start reused a running one (`WarmStart`). `env/doctor`'s `DoctorCheck` will refer to it as `warm` by `$ref`, in its own minor change (bead `bhn-84ii`). No contract holds a copy. The generated Python model leaves out the conditional, so a reader checks a raw value with `benchhand_contracts.violations`. Spec 010 owns the contract. Migration note: none, because the contract is new.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `provider/warm-state.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Provider.Warm;

/** Provisional: the warm-up state of one provider environment, which spec 009's doctor report reads (spec 010, FR-036; spec 009, FR-024). state is one of the four warm-up values. progress is the build tool's last output line, truncated to 512 bytes by the producer and never holding a line feed, or resolving while the environment key resolves; only a running warm-up has one, and a running one may have none yet. Availability and the failure are reported apart from it */
@summary("benchhand provider warm-up state, provisional")
@id("https://benchhand.dev/contracts/provider/warm-state.schema.json")
@extension("x-version", "0.2.0")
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
