// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The analysis.topopt tool (design-v8.7 §6 Topology optimisation, §14 M3.22; O25; bead bhn-ni4ib.23). It runs the
// core's topology run (M3.21) on a built part, as a job, and its payload is the field's path in the topology cache,
// the record beside it (solver/topopt) and the next action of the remodel loop: model the part from the field by
// hand, save it and build it with model.build. A field is a suggestion and never a check.

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../envelope/envelope.tsp";
import "../jobs/job.tsp";
import "../project/part.tsp";
import "../project/shared.tsp";
import "../solver/topopt.tsp";
import "../store/manifest.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/analysis/topopt/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `analysis/topopt.schema.json` (version `0.1.0`) is provisional and new. Its root, `AnalysisTopoptInput`, is the arguments of `analysis.topopt` (design-v8.7 §6 Topology optimisation, §14 M3.22; bead `bhn-ni4ib.23`): `version`, a saved version of the open project, `build_job`, the job id of a `model.build` of that version whose job directory holds its evidence, and `part`, a made part of that build. The optional `cases` names 1 to 16 of the saved part's load cases by id, each once; absent runs every case. The optional `keep` names up to 64 features left solid, each once. `size_mm`, the mesh's element size, and `filter_radius_mm`, the density filter's radius, are above 0; `volume_fraction` is above 0 and at most 1; the optional `max_iterations` is 1 to 200, 200 by default. The load cases and the material come from the saved version, never from the call. It carries the `analysis.topopt` descriptor: a read tool of stage-gate class `none`, `job`, phase 4, on the v8 layout, with no flag. Its payload, `AnalysisTopoptPayload`, holds `build_job`, `version`, `version_commit` and `part`, the project-relative `field` and `record_path` in a new folder of `.benchhand/cache/topopt/`, the `record`, `solver/topopt`'s `TopoptRecord`, and `next_action`, the envelope's `EnvelopeNextAction`, which names `model.build`. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Analysis.Topopt;

const AnalysisTopoptTool: Tool.Descriptor.ToolDescriptor = #{
  name: "analysis.topopt",
  title: "Suggest a shape by topology optimisation",
  description: "Runs topology optimisation on a made part of a build of a saved version, such as 0.1.0, as a job: the part's STEP and features from the build's job directory, held to its receipt, its load cases and material from the saved version, a mesh from solver-calculix and a density field from topopt-scikit. jobs.status follows the job, and jobs.result gives the field's path in .benchhand/cache/topopt/<run>/, the record beside it and the next action. The field is a suggestion, never a solid or a check: model the part from it by hand in its model.py, save a version and build it with model.build, whose fea.strength and fea.stiffness judge it. Nothing in the record, the version, the build or its checks.json changes, and deleting .benchhand/cache/ loses only the field. A requirement verified_by topopt fails the references check.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "job",
  phase: 4,
  v8_layout: true,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

/** Provisional: the arguments of analysis.topopt, a topology run on the made part part of the build build_job of the saved version version. The load cases and the material come from that version */
@summary("analysis.topopt arguments, provisional")
@id("https://benchhand.dev/contracts/analysis/topopt.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-tool", AnalysisTopoptTool)
@extension("x-tool-payload", AnalysisTopoptPayload)
model AnalysisTopoptInput {
  /** The saved version whose build gives the design space, such as 0.1.0 */
  version: Store.Manifest.ManifestSemver;

  /** The job id of a model.build of version, whose job directory holds the part's STEP and features */
  build_job: Jobs.Job.JobId;

  /** The made part whose solid is the design space */
  part: Project.Shared.ProjectPartNumber;

  /** The saved part's load cases to optimise for, by id, 1 to 16, each once; absent runs every case */
  @minItems(1)
  @maxItems(16)
  @uniqueItems
  cases?: Project.Part.LoadCaseId[];

  /** The features left solid at density 1, each once */
  @maxItems(64)
  @uniqueItems
  keep?: Project.Part.LoadCaseFeature[];

  /** The mesh's element size in mm */
  @minValueExclusive(0)
  size_mm: float64;

  /** The share of the design space's volume the field may keep */
  @minValueExclusive(0)
  @maxValue(1)
  volume_fraction: float64;

  /** The density filter's radius in mm */
  @minValueExclusive(0)
  filter_radius_mm: float64;

  /** The iteration limit */
  @minValue(1)
  @maxValue(200)
  max_iterations?: integer = 200;
}

/** The result of a topology run: the build it ran on, the field and the record it published together in a new folder of the topology cache, and the next action of the remodel loop. The field is a suggestion, never a check */
model AnalysisTopoptPayload {
  /** The build job the design space came from */
  build_job: Jobs.Job.JobId;

  /** The saved version that was built */
  version: Store.Manifest.ManifestSemver;

  /** The version's commit, the build's identity */
  version_commit: Store.Manifest.CommitId;

  part: Project.Shared.ProjectPartNumber;

  /** The field, a VTU with one density per volume element, below .benchhand/cache/topopt/ */
  field: Common.Finding.ProjectPath;

  /** The record beside the field */
  record_path: Common.Finding.ProjectPath;

  record: Solver.Topopt.TopoptRecord;

  /** The remodel loop's next call: model the part from the field, save a version and build it with model.build */
  next_action: global.Envelope.Envelope.EnvelopeNextAction;
}

@@example(
  AnalysisTopoptInput,
  #{
    version: "0.1.0",
    build_job: "01JDQ4ZK8E3W5V6X7Y8Z9A0B1C",
    part: "BLOCK-0001",
    size_mm: 5,
    volume_fraction: 0.4,
    filter_radius_mm: 7.5,
  }
);
@@example(
  AnalysisTopoptInput,
  #{
    version: "0.2.0",
    build_job: "01JDQ4ZK8E3W5V6X7Y8Z9A0B1C",
    part: "BLOCK-0001",
    cases: #["tip"],
    keep: #["top_pad"],
    size_mm: 5,
    volume_fraction: 0.4,
    filter_radius_mm: 7.5,
    max_iterations: 100,
  }
);
