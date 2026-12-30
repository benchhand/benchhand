// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../record/selection-assessment.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/selection/assess/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.1",
      note: """
        `selection/assess.schema.json` 0.2.1 changes the text of the descriptor `selectionAssessTool` (bead `bhn-1frvd`). Its description now opens with `Unavailable:`, because `selection.assess` has no tool body and benchhand lists and runs no tool of that name. No accepted instance changes and no field or constraint changes.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `selection/assess.schema.json` moves from 0.1.0 to 0.2.0.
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
namespace Selection.Assess;

const selectionAssessTool: Tool.Descriptor.ToolDescriptor = #{
  name: "selection.assess",
  title: "Assess the selection",
  description: "Unavailable: no tool body exists yet, so benchhand lists and runs no tool of this name on any surface. The tool will assess the record's use case and compares each part's material, process and architecture candidates against its hard constraints and requirements. Gives each candidate's result, the use-case facts still missing with their questions, the recommendation, and whether the assessment recorded in design/manufacturing/selection.yaml is current. Reads the record and changes nothing.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

/** Provisional: the arguments of selection.assess, which takes none (spec 013, FR-006 to FR-018, FR-039, FR-064). The payload is record/selection-assessment */
@summary("benchhand selection.assess arguments, provisional")
@id("https://benchhand.dev/contracts/selection/assess.schema.json")
@extension("x-version", "0.2.1")
@extension("x-status", "provisional")
@extension("x-tool", selectionAssessTool)
@extension("x-tool-payload", Records.SelectionAssessment.SelectionAssessment)
model SelectionAssessArguments is Tool.Descriptor.NoArguments;

@@example(SelectionAssessArguments, #{});
