// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../record/selection-assessment.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/selection/assess/")
namespace Selection.Assess;

const selectionAssessTool: Tool.Descriptor.ToolDescriptor = #{
  name: "selection.assess",
  title: "Assess the selection",
  description: "Assesses the record's use case and compares each part's material, process and architecture candidates against its hard constraints and requirements. Gives each candidate's result, the use-case facts still missing with their questions, the recommendation, and whether the assessment recorded in design/manufacturing/selection.yaml is current. Reads the record and changes nothing.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: #{
    read_only: true,
    destructive: false,
    idempotent: true,
    open_world: false,
  },
};

/** Provisional: the arguments of selection.assess, which takes none (spec 013, FR-006 to FR-018, FR-039, FR-064). The payload is record/selection-assessment */
@summary("benchhand selection.assess arguments, provisional")
@id("https://benchhand.github.io/benchhand/contracts/selection/assess.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-tool", selectionAssessTool)
@extension("x-tool-payload", Records.SelectionAssessment.SelectionAssessment)
model SelectionAssessArguments is Tool.Descriptor.NoArguments;

@@example(SelectionAssessArguments, #{});
