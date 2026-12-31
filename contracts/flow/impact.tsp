// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Spec 013 owns this file, in spec 001's contracts/flow/ folder.

import "@typespec/json-schema";
import "../record/common.tsp";
import "../record/change-impact.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/flow/impact/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.1",
      note: """
        `flow/impact.schema.json` 0.2.1 changes the text of the descriptor `flowImpactTool` (bead `bhn-1frvd`). Its description now opens with `Unavailable:`, because `flow.impact` has no tool body and benchhand lists and runs no tool of that name. No accepted instance changes and no field or constraint changes.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `flow/impact.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `selection/assess.schema.json`, `flow/impact.schema.json`, `recheck/stamp.schema.json` and `recheck/verify.schema.json` (each version `0.1.0`) are provisional. They hold the arguments of spec 013's four tools and carry their descriptors (spec 013, FR-039, FR-042 and FR-064; research R12). Each descriptor is `sync`, with stage-gate class `none` and phase 3:\n
        - `selection/assess`: its root, `SelectionAssessArguments`, is `NoArguments` and carries the read tool `selectionAssessTool`. The payload is `record/selection-assessment`.
        - `flow/impact`: its root, `FlowImpactArguments`, requires `since_version`, a `record/common` `version`, and carries the read tool `flowImpactTool`. The payload is `record/change-impact`. The file sits in spec 001's `contracts/flow/` folder, and spec 013 owns it.
        - `recheck/stamp`: its root, `RecheckStampArguments`, is `NoArguments`, because the tool stamps the staged record. It carries the write tool `recheckStampTool`. The payload is the written `record/recheck-stamp`.
        - `recheck/verify`: its root, `RecheckVerdict`, is the payload. It requires `mode` (`staged` or `committed`), `required`, `status` (`pass`, `not_required` or `fail`), `changed_inputs`, `changed_inputs_omitted` and `findings`, and refuses any other key. An `if` ties `status` `not_required` to `required` false, and a `fail` requires at least one finding. `changed_inputs` lists `record/common` `project_path` values, sorted by path. The tool cuts the list at the fixed constant `RECHECK_MAX_CHANGED_INPUTS` in `benchhand_core.recheck.limits`, and the schema carries no bound. Its `$defs` entry `RecheckVerifyArguments` holds the optional `committed`, false by default, and carries the read tool `recheckVerifyTool`.\n
        Each payload is a `$ref` to its owner's contract. No tool body or MCP binding exists yet, and spec 014 binds the tools in phase 3. Spec 013 owns the four contracts. Migration note: none, because no message of these shapes existed before.
        """,
    }
  ]
)
namespace Flow.Impact;

const flowImpactTool: Tool.Descriptor.ToolDescriptor = #{
  name: "flow.impact",
  title: "Assess a change's impact",
  description: "Unavailable: no tool body exists yet, so benchhand lists and runs no tool of this name on any surface. The tool will compare the record with the sealed version since_version over spec 007's domain fingerprints. Gives the changed domains per subject, the subjects added and removed, the obligations and evidence made stale, the evidence that may carry forward, the selection comparison, the proposed recheck threshold and, after freeze, the affected parts. Refuses a since_version that names no sealed version. Changes nothing.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

/** Provisional: the arguments of flow.impact (spec 013, FR-019 to FR-028, FR-039, FR-064). The payload is record/change-impact */
@summary("benchhand flow.impact arguments, provisional")
@id("https://benchhand.dev/contracts/flow/impact.schema.json")
@extension("x-version", "0.2.1")
@extension("x-status", "provisional")
@extension("x-tool", flowImpactTool)
@extension("x-tool-payload", Records.ChangeImpact.ChangeImpact)
model FlowImpactArguments {
  /** The sealed version to compare the record with */
  since_version: Records.Common.version;
}

@@example(FlowImpactArguments, #{ since_version: "v2" });
