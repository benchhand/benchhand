// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The five inspect tools (spec 016, FR-034 to FR-038, FR-065; data-model.md, model/*): model.measure,
// model.section, model.mass_props, model.interference and model.inspect. Each reads a built version through the
// kernel/inspect hook, writes nothing to the record, and gives measured values, never a verdict over the record.
// Each descriptor carries the flag kernel-tools (research R12) and names its own payload, one member of the shared
// InspectPayload.

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../provider/protocol.tsp";
import "../record/common.tsp";
import "../tool/descriptor.tsp";
import "./export.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/model/inspect/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.0",
      note: """
        `model/inspect.schema.json` moves from 0.2.0 to 0.3.0 (design-v8.7 §14 M3.1, C-27; bead `bhn-ni4ib.35`). Each `version` takes `model/export`'s `VersionSelector`, which gains a saved version's name such as `0.1.0`. On a v8 project the five tools read the version from the job directory of its build, as `model.export` does, and an interference places the occurrences of the assembly's scene tree (design-v8.7 §2). The five descriptors are `v8_layout`, so the server that binds a v8 project lists them. Migration note: none for a caller of the old layout.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `model/inspect.schema.json` (version `0.2.0`) is provisional. Its root, `InspectPayload`, is a `oneOf` of the five inspect tools' payloads, told apart by `operation`: `MeasurePayload`, `SectionPayload`, `MassPropsPayload`, `InterferencePayload` and `InspectPartsPayload` (spec 016, FR-034 to FR-038). Each tool's input is a `$defs` entry that carries its descriptor and names its own member as its payload: `MeasureInput` for `model.measure` and `MassPropsInput` for `model.mass_props`, both `sync`, and `SectionInput`, `InterferenceInput` and `InspectInput` for `model.section`, `model.interference` and `model.inspect`, each `sync-or-job`. All five are read tools behind the flag `kernel-tools`. Each takes a `model/export` `VersionSelector`. `InspectInput` takes `version` with optional `parts`, or a project-relative `step` with its `select` (FR-035): a `oneOf` on `version` and `step`, and a `dependentRequired` that makes `step` and `select` need each other and `parts` need `version`, so `{step}` alone is refused. `InspectPartsPayload` holds `parts`, each with `valid`, `solids`, `strict_boolean` as a report, `faces`, `bounds_mm` and, for a part whose declared process has no process checks, `process_checks`, `not_applicable` with the process and the reason (FR-038), or `step`, the answer to the query's select. No payload holds a verdict. Spec 016 owns it. Migration note: none, because no message of this shape existed before.\n
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `model/inspect.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Models.Inspect;

const ModelMeasureTool: Tool.Descriptor.ToolDescriptor = #{
  name: "model.measure",
  title: "Measure a distance",
  description: "Measures the exact distance between two references of a built version, each a part, a face of a part by its B-rep index, or a point in mm, from a kernel call. Reads the version's geometry; writes nothing and gives no verdict.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 4,
  flag: "kernel-tools",
  v8_layout: true,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

const ModelSectionTool: Tool.Descriptor.ToolDescriptor = #{
  name: "model.section",
  title: "Section a version",
  description: "Cuts the parts of a built version, or the parts named, by a plane and returns the section's area and perimeter, with its drawing as an SVG artifact. Reads the version's geometry; writes nothing to the record and gives no verdict.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync-or-job",
  phase: 4,
  flag: "kernel-tools",
  v8_layout: true,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

const ModelMassPropsTool: Tool.Descriptor.ToolDescriptor = #{
  name: "model.mass_props",
  title: "Mass properties",
  description: "Returns each part's volume and centre of mass in a built version, and its mass from the density of the material its record names. A part whose record names no material gets no mass. Writes nothing and gives no verdict.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 4,
  flag: "kernel-tools",
  v8_layout: true,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

const ModelInterferenceTool: Tool.Descriptor.ToolDescriptor = #{
  name: "model.interference",
  title: "Interference between occurrences",
  description: "Returns the overlap volume in mm³ of each pair of placed occurrences of a built version, the pairs named or every pair, and each disjoint component of an overlap with its world bounds. Measures only: the interference verdict belongs to the checks. Writes nothing.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync-or-job",
  phase: 4,
  flag: "kernel-tools",
  v8_layout: true,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

const ModelInspectTool: Tool.Descriptor.ToolDescriptor = #{
  name: "model.inspect",
  title: "Inspect geometry",
  description: "Statically inspects the parts of a built version: validity, solid count, face count, bounds and OCCT's strict Boolean check as a report, never a gate. Or queries one STEP file in the project that isn't a part of the record: its faces, its bounds, or a distance between two faces or points. A malformed query gives one finding. Writes nothing and gives no verdict.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync-or-job",
  phase: 4,
  flag: "kernel-tools",
  v8_layout: true,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

/** Provisional: the inspect tools' arguments and payloads (spec 016, FR-034 to FR-038). The root is InspectPayload, the payload any of the five tools gives, one member per tool; each tool's input is a $defs entry that carries its descriptor and names its own member as its payload. Each version is a Models.Export VersionSelector, which the host resolves once per call (FR-065) */
@summary("Inspect tools' arguments and payloads, provisional")
@id("https://benchhand.dev/contracts/model/inspect.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
@oneOf
union InspectPayload {
  MeasurePayload,
  SectionPayload,
  MassPropsPayload,
  InterferencePayload,
  InspectPartsPayload,
}

/** At most 5,000 part numbers, each once */
@extension("x-inline", true)
@minItems(1)
@maxItems(5000)
@uniqueItems
model InspectPartNumbers is Records.Common.pn[];

/** The arguments of model.measure: a version and two references, each a part, a face of a part or a point */
@extension("x-tool", ModelMeasureTool)
@extension("x-tool-payload", MeasurePayload)
model MeasureInput {
  version: Models.Export.VersionSelector;
  from: Provider.Protocol.KernelMeasureRef;
  to: Provider.Protocol.KernelMeasureRef;
}

/** The arguments of model.section: a version, the cutting plane, and the parts to cut; absent cuts every part */
@extension("x-tool", ModelSectionTool)
@extension("x-tool-payload", SectionPayload)
model SectionInput {
  version: Models.Export.VersionSelector;
  plane: SectionPlane;
  parts?: InspectPartNumbers;
}

/** A plane through origin with its normal, in mm */
model SectionPlane {
  @minItems(3)
  @maxItems(3)
  origin: float64[];

  @minItems(3)
  @maxItems(3)
  normal: float64[];
}

/** The arguments of model.mass_props: a version and the parts to measure; absent measures every part */
@extension("x-tool", ModelMassPropsTool)
@extension("x-tool-payload", MassPropsPayload)
model MassPropsInput {
  version: Models.Export.VersionSelector;
  parts?: InspectPartNumbers;
}

/** The arguments of model.interference: a version and the pairs of occurrences to check; absent checks every pair */
@extension("x-tool", ModelInterferenceTool)
@extension("x-tool-payload", InterferencePayload)
model InterferenceInput {
  version: Models.Export.VersionSelector;

  @minItems(1)
  @maxItems(10000)
  pairs?: OccurrencePair[];
}

/** Two placed occurrences, by their instance paths */
model OccurrencePair {
  a: Provider.Protocol.KernelInstancePath;
  b: Provider.Protocol.KernelInstancePath;
}

/** The arguments of model.inspect: a version and the parts to inspect (absent inspects every part), or a STEP file in the project with its select (FR-035). Exactly one of version and step: step needs select, select needs step, and parts needs version */
@extension("oneOf", #[#{ required: #["version"] }, #{ required: #["step"] }])
@extension(
  "dependentRequired",
  #{ step: #["select"], select: #["step"], parts: #["version"] }
)
@extension("x-tool", ModelInspectTool)
@extension("x-tool-payload", InspectPartsPayload)
model InspectInput {
  version?: Models.Export.VersionSelector;
  parts?: InspectPartNumbers;

  /** A STEP file inside the project, project-relative, that the host opens through spec 011's containment (011 FR-065) */
  step?: Common.Finding.ProjectPath;

  select?: Provider.Protocol.KernelStepSelect;
}

/** model.measure's payload: the exact distance, in mm */
model MeasurePayload {
  operation: "measure";

  @minValue(0)
  distance_mm: float64;

  method: "exact";
}

/** model.section's payload: the section's area and perimeter, and its drawing, project-relative, which is also an artifact */
model SectionPayload {
  operation: "section";

  @minValue(0)
  area_mm2: float64;

  @minValue(0)
  perimeter_mm: float64;

  svg?: Common.Finding.ProjectPath;
}

/** model.mass_props's payload: per part its volume, its mass when its record names a material, and its centre of mass */
model MassPropsPayload {
  operation: "mass_props";

  @maxItems(5000)
  parts: {
    pn: Records.Common.pn;

    @minValue(0)
    volume_mm3: float64;

    /** Absent when the part's record names no material */
    @minValue(0)
    mass_g?: float64;

    @minItems(3)
    @maxItems(3)
    centre_mm: float64[];
  }[];
}

/** model.interference's payload: per pair its overlap volume, in mm³, and the pair's components, each disjoint overlap with its volume and world bounds */
model InterferencePayload {
  operation: "interference";

  @maxItems(10000)
  pairs: {
    a: Provider.Protocol.KernelInstancePath;
    b: Provider.Protocol.KernelInstancePath;

    /** The volume of every component together */
    @minValue(0)
    overlap_mm3: float64;

    /** One entry for each disjoint solid of the pair's common part, largest volume first, empty when the pair doesn't overlap. A bbox is the component's axis-aligned bounds in world coordinates, in mm */
    @maxItems(256)
    components: {
      @minValue(0)
      volume_mm3: float64;

      bbox: InspectBounds;
    }[];
  }[];
}

/** model.inspect's payload: per part its static inspection, or, for a STEP query, the answer to its select. strict_boolean is a report, never a gate (FR-036) */
@extension("oneOf", #[#{ required: #["parts"] }, #{ required: #["step"] }])
model InspectPartsPayload {
  operation: "inspect";

  @maxItems(5000)
  parts?: {
    pn: Records.Common.pn;
    valid: boolean;

    @minValue(0)
    solids: integer;

    strict_boolean: {
      status: Provider.Protocol.KernelStrictBooleanStatus;

      @maxItems(64)
      failures: Provider.Protocol.KernelText[];
    };

    @minValue(0)
    faces: integer;

    bounds_mm: InspectBounds;

    /** Present when the process the part's record declares has no process checks (FR-038): the inspection holds no process check, and says why. Taken from the version's record, apart from strict_boolean. Whether that satisfies an obligation is the checks' verdict, never this payload's */
    process_checks?: InspectProcessNotApplicable;
  }[];

  step?: Provider.Protocol.KernelStepQueryValues;
}

/** A process with no process checks, and the reason no check applies */
model InspectProcessNotApplicable {
  status: "not_applicable";
  process: Records.Common.primary_process;
  reason: Provider.Protocol.KernelText;
}

/** Axis-aligned bounds, in mm */
model InspectBounds {
  @minItems(3)
  @maxItems(3)
  min: float64[];

  @minItems(3)
  @maxItems(3)
  max: float64[];
}

@@example(
  MeasureInput,
  #{
    version: "v4",
    from: #{ pn: "LMP-0003", face: 12 },
    to: #{ point: #[0.0, 0.0, 25.0] },
  }
);
@@example(
  SectionInput,
  #{
    version: #{ staged: "build-01JDQ4" },
    plane: #{ origin: #[0.0, 0.0, 6.0], normal: #[0.0, 0.0, 1.0] },
    parts: #["LMP-0003"],
  }
);
@@example(MassPropsInput, #{ version: "v4" });
@@example(
  InterferenceInput,
  #{ version: "v4", pairs: #[#{ a: "arm", b: "base" }] }
);
@@example(InspectInput, #{ version: "v4", parts: #["LMP-0003"] });
@@example(
  InspectInput,
  #{ step: "design/studies/bracket.step", select: #{ kind: "faces" } }
);
@@example(
  InspectInput,
  #{
    step: "design/studies/bracket.step",
    select: #{
      kind: "distance",
      from: #{ face: 3 },
      to: #{ point: #[10.0, 0.0, 0.0] },
    },
  }
);
@@example(
  MeasurePayload,
  #{ operation: "measure", distance_mm: 12.5, method: "exact" }
);
@@example(
  SectionPayload,
  #{
    operation: "section",
    area_mm2: 314.159265,
    perimeter_mm: 62.831853,
    svg: ".benchhand/exports/v4/section.svg",
  }
);
@@example(
  MassPropsPayload,
  #{
    operation: "mass_props",
    parts: #[
      #{
        pn: "LMP-0003",
        volume_mm3: 41250.5,
        mass_g: 51.15,
        centre_mm: #[0.0, 12.5, 3.0],
      },
      #{ pn: "LMP-0004", volume_mm3: 1820.25, centre_mm: #[5.0, 0.0, 0.0] }
    ],
  }
);
@@example(
  InterferencePayload,
  #{
    operation: "interference",
    pairs: #[
      #{
        a: "arm",
        b: "base",
        overlap_mm3: 3.75,
        components: #[
          #{
            volume_mm3: 3.75,
            bbox: #{ min: #[9.0, -1.0, 118.0], max: #[11.0, 1.0, 120.0] },
          }
        ],
      }
    ],
  }
);
@@example(
  InspectPartsPayload,
  #{
    operation: "inspect",
    parts: #[
      #{
        pn: "LMP-0003",
        valid: true,
        solids: 1,
        strict_boolean: #{ status: "pass", failures: #[] },
        faces: 42,
        bounds_mm: #{ min: #[0.0, 0.0, 0.0], max: #[120.0, 25.0, 6.0] },
      }
    ],
  }
);
@@example(InspectPartsPayload, #{ operation: "inspect", step: #{ faces: 18 } });
@@example(
  InspectPartsPayload,
  #{ operation: "inspect", step: #{ distance_mm: 7.5 } }
);
@@example(
  InspectPayload,
  #{ operation: "measure", distance_mm: 12.5, method: "exact" }
);
@@example(InspectPayload, #{ operation: "inspect", step: #{ faces: 18 } });
