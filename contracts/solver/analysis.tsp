// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The report of one static analysis, one load case of one part (design-v8.7 §6 Static analysis; M3.13, bead
// bhn-ni4ib.14). The solver provider writes it and the FEA checks read it (M3.16, M3.17): the values per mesh
// level, the exclusion zone, the load checks, strength eligibility and the two measured values. A check
// result's `measured` is taken from it, and only from a converged solve (design-v8.7 §2 Requirements). The
// schema holds the rules that join its fields; the numbers behind them, such as the 3 % criterion and the
// 0.1 % load tolerance, are the solver's.

import "@typespec/json-schema";
import "../project/part.tsp";
import "../project/shared.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/solver/analysis/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.0",
      note: """
        `solver/analysis.schema.json` 0.3.0 gives `StrengthEligibility` the optional `kt` and `sections` and the reasons `zone_section_over` and `zone_section_unassessed` (design-v8.7 §6 Strength eligibility, C-06; bead `bhn-1n1pz`). Each `AnalysisZoneSection` is the nominal stress of the part's sections through the zone round one held or loaded feature on the finest level, from the forces the solve gave at the held and loaded nodes and the section's area and second moments, with the cut that gave it, or why it wasn't judged. `kt` is the stress concentration factor the nominal stress is taken times: the load case's `kt`, or 3. Beside the bands, a stress is strength evidence only when every feature's nominal stress times `kt` is below the peak; `zone_section_over` names a zone where it isn't, and `zone_section_unassessed` one whose sections weren't judged or a solve that gave none. New optional fields and new reasons are additive. Migration note: a report that 0.2.0 accepted still validates; one with a safety factor and no sections is no longer credited, so a part cached with it solves again.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `solver/analysis.schema.json` 0.2.0 gives `StrengthEligibility` the optional `bands` and the reason `zone_may_govern` (design-v8.7 §6 Strength eligibility, C-06; beads `bhn-vagwp` and `bhn-mvteh`). Each `AnalysisZoneBand` is the band just outside the zone round one held or loaded feature on the finest level: the nodes outside the zone within twice `exclude_mm` of the feature's faces and the largest von Mises stress among them. A stress is strength evidence only when every feature's band holds a node and its stress is at most 80 % of the peak; otherwise a zone may carry a greater stress than any node read, and the reason is `zone_may_govern`. A new optional field and a new reason are additive. Migration note: a report that 0.1.0 accepted still validates; one with a safety factor and no bands is no longer credited, so a part cached with it solves again.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `solver/analysis.schema.json` (version `0.1.0`) is provisional and new. Its root, `AnalysisReport`, is the report of one load case of one part (design-v8.7 §6 Static analysis; M3.13, bead `bhn-ni4ib.14`): `part`, `load_case`, the fixed `label` ("homogeneous solid model; infill and orientation not modelled"), `status` (`converged`, `not_converged` or `failed`), `levels` (at most five, each with its mesh size, node count, largest displacement and largest von Mises stress outside the zone), `zone` (`exclude_mm` and the features it surrounds), and optional `convergence`, `loads` (the authored force and the resultant over the nodes, per force), `reaction_n`, `eligibility`, `displacement_mm` and `safety_factor`. The schema holds the joins: a `converged` report has at least two levels and a displacement and no `code`, and any other report has a `code` and neither value, so only a converged solve sets a measured value. A `safety_factor` needs an `eligibility` that is eligible, and an ineligible one names its `reason` (`region_empty`, `region_small` or `peak_at_zone_edge`). Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Solver.Analysis;

/** Provisional: the report of one load case's analysis. A converged report holds at least two levels, the displacement, the load resultants and the reaction, and, when the stress is eligible, the safety factor, and no code. Whether the resultants match the applied forces and the reaction balances them is the load check's (M3.16), not the schema's. Any other report holds a code and neither value, so only a converged solve sets a measured value. A safety factor needs an eligible stress, and a stress is eligible only when its region keeps at least 10 % of the nodes. The object is closed */
@summary("AnalysisReport")
@id("https://benchhand.dev/contracts/solver/analysis.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ status: #{ `const`: "converged" } } },
      then: #{
        required: #["displacement_mm", "loads", "reaction_n"],
        not: #{ required: #["code"] },
        properties: #{ levels: #{ minItems: 2 }, loads: #{ minItems: 1 } },
      },
      `else`: #{
        required: #["code"],
        not: #{
          anyOf: #[
            #{ required: #["displacement_mm"] },
            #{ required: #["safety_factor"] }
          ],
        },
      },
    }
  ]
)
@extension(
  "dependentSchemas",
  #{
    safety_factor: #{
      required: #["eligibility"],
      properties: #{
        eligibility: #{ properties: #{ eligible: #{ `const`: true } } },
      },
    },
  }
)
model AnalysisReport {
  /** The part the load case belongs to */
  part: Project.Shared.ProjectPartNumber;

  /** The load case's id in the part's `[[load_case]]` tables; with the part it names the checks' subject */
  load_case: Project.Part.LoadCaseId;

  /** What the model is, shown next to every value (design-v8.7 §6, C-31) */
  label: "homogeneous solid model; infill and orientation not modelled";

  status: AnalysisStatus;

  /** Why the analysis isn't converged: required for any status but converged, and refused for converged */
  code?: AnalysisCode;

  /** The values at each mesh size, coarsest first, at most five. The finest level's values are the reported ones */
  @maxItems(5)
  levels: AnalysisLevel[];

  /** The change between the last two levels. Present once two levels have run */
  convergence?: AnalysisChange;

  zone: AnalysisZone;

  /** One check for each force of the load case, against the authored force */
  @maxItems(64)
  loads?: AnalysisLoadCheck[];

  /** The sum of the reaction forces at the held faces in N, which a solve that kept its loads balances against the applied total */
  reaction_n?: Project.Shared.ProjectVec3;

  eligibility?: StrengthEligibility;

  /** The largest displacement of the finest level in mm: the measured value of `fea.stiffness` */
  @minValue(0)
  displacement_mm?: float64;

  /** The material's strength over the largest von Mises stress outside the exclusion zone: the measured value of `fea.strength`. A ratio, so its unit is dimensionless */
  @minValueExclusive(0)
  safety_factor?: float64;
}

/** converged: both tracked values changed by less than the criterion between the last two levels. not_converged: the levels ran out. failed: a mesh, a solver run, a bound or a check of the loads stopped it */
union AnalysisStatus {
  "converged",
  "not_converged",
  "failed",
}

/** The finding code of a report that isn't converged. `fea.material_missing` and `fea.solver_missing` aren't here: they come before any solve, so no report exists */
union AnalysisCode {
  "fea.not_converged",
  "fea.mesh_failed",
  "fea.solver_failed",
  "fea.timeout",
  "fea.feature_unknown",
  "fea.load_unapplied",
  "fea.load_mismatch",
}

/** One mesh level of a load case */
model AnalysisLevel {
  /** 1 for the coarsest mesh */
  @minValue(1)
  @maxValue(5)
  level: integer;

  /** The target element size in mm: the bounding box's diagonal over 20 at level 1, then the last size over 1.5 */
  @minValueExclusive(0)
  size_mm: float64;

  @minValue(1)
  nodes: integer;

  /** The largest displacement in mm */
  @minValue(0)
  max_displacement_mm: float64;

  /** The largest von Mises stress in MPa, over the nodes outside the exclusion zone only */
  @minValue(0)
  max_von_mises_mpa: float64;

  /** The nodes outside the exclusion zone, which the stress was taken over */
  @minValue(0)
  nodes_outside_zone: integer;
}

/** How much each tracked value changed between the last two levels, in percent of the later one */
model AnalysisChange {
  @minValue(0)
  displacement_pct: float64;

  @minValue(0)
  stress_pct: float64;
}

/** The zone round the held and loaded faces that the stress isn't judged in. Its size stays the same in mm across levels */
model AnalysisZone {
  @minValueExclusive(0)
  exclude_mm: float64;

  /** The held and loaded features the zone surrounds */
  @minItems(1)
  @maxItems(128)
  features: Project.Part.LoadCaseFeature[];
}

/** One force against what the mesh took of it: the authored force and the resultant over the nodes of its feature's faces, both in N */
model AnalysisLoadCheck {
  feature: Project.Part.LoadCaseFeature;
  applied_n: Project.Shared.ProjectVec3;
  resultant_n: Project.Shared.ProjectVec3;
}

/** Whether the converged stress counts as strength evidence. The assessed region is the part outside the exclusion zone. When it isn't eligible, the report says why and holds no safety factor, and the stiffness is unaffected. An eligible stress keeps at least 10 % of the nodes (design-v8.7 C-06) */
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ eligible: #{ `const`: true } } },
      then: #{
        not: #{ required: #["reason"] },
        properties: #{ kept_fraction: #{ minimum: 0.1 } },
      },
      `else`: #{ required: #["reason"] },
    }
  ]
)
model StrengthEligibility {
  eligible: boolean;

  /** region_empty: nothing lies outside the zone. region_small: the region keeps under 10 % of the nodes, or under 1,000 on the finest level. peak_at_zone_edge: the peak lies within one coarse element of the zone's edge. zone_may_govern: a feature's band holds no node or no stress, or a stress above 80 % of the peak, or the solve gave no bands, so the zone round that feature may carry a greater stress than the peak. zone_section_over: a feature's nominal section stress times `kt` isn't below the peak. zone_section_unassessed: a feature's sections weren't judged, or the solve gave none */
  reason?: StrengthIneligibleReason;

  /** The share of the nodes outside the zone, from 0 to 1 */
  @minValue(0)
  @maxValue(1)
  kept_fraction: float64;

  /** The band just outside the zone round each held and loaded feature on the finest level, the held ones first, as the solver gave them */
  @minItems(1)
  @maxItems(128)
  bands?: AnalysisZoneBand[];

  /** The stress concentration factor each zone's nominal stress is taken times: the load case's `kt`, or 3 */
  @minValue(1)
  kt?: float64;

  /** The nominal stress of the sections through the zone round each held and loaded feature on the finest level, in the order of `bands`, as the solver gave them */
  @minItems(1)
  @maxItems(128)
  sections?: AnalysisZoneSection[];
}

union StrengthIneligibleReason {
  "region_empty",
  "region_small",
  "peak_at_zone_edge",
  "zone_may_govern",
  "zone_section_over",
  "zone_section_unassessed",
}

/** The part's sections through the zone round one feature: how many pieces of cuts were judged, the largest nominal von Mises stress among them with the piece that gave it, or why they weren't judged (`unassessed`) */
model AnalysisZoneSection {
  feature: Project.Part.LoadCaseFeature;

  @minValue(0)
  cuts: integer;

  /** The largest nominal von Mises stress in MPa. Absent with `unassessed` */
  @minValue(0)
  nominal_mpa?: float64;

  cut?: AnalysisSectionCut;

  /** section_irregular: a piece of a cut has no area or no bending stiffness, a node of a group can't be placed in a body, or no cut meets the zone */
  unassessed?: "section_irregular";
}

/** The piece of a cut that gave a zone's nominal stress: the axis its plane lies across and where along it in mm, its area, and the force along the axis, the force across it, the bending moment and the twisting moment it carries */
model AnalysisSectionCut {
  axis: "x" | "y" | "z";
  at_mm: float64;

  @minValueExclusive(0)
  area_mm2: float64;

  @minValue(0)
  axial_n: float64;

  @minValue(0)
  shear_n: float64;

  @minValue(0)
  bending_nmm: float64;

  @minValue(0)
  torsion_nmm: float64;
}

/** The nodes outside the zone within twice `exclude_mm` of one feature's faces, and the largest von Mises stress among them: what shows whether a stress rises into that feature's zone */
model AnalysisZoneBand {
  feature: Project.Part.LoadCaseFeature;

  @minValue(0)
  nodes: integer;

  /** The largest von Mises stress in MPa at those nodes. Absent when the band holds no node */
  @minValue(0)
  max_von_mises_mpa?: float64;
}

@@example(
  AnalysisReport,
  #{
    part: "BEAM-0001",
    load_case: "tip",
    label: "homogeneous solid model; infill and orientation not modelled",
    status: "converged",
    levels: #[
      #{
        level: 1,
        size_mm: 7.2,
        nodes: 1180,
        max_displacement_mm: 1.335,
        max_von_mises_mpa: 6.03,
        nodes_outside_zone: 410,
      },
      #{
        level: 2,
        size_mm: 4.8,
        nodes: 3920,
        max_displacement_mm: 1.36,
        max_von_mises_mpa: 6.1,
        nodes_outside_zone: 1630,
      }
    ],
    convergence: #{ displacement_pct: 1.8, stress_pct: 1.1 },
    zone: #{ exclude_mm: 5, features: #["fixed_end", "load_end"] },
    loads: #[
      #{
        feature: "load_end",
        applied_n: #[0, 0, -10],
        resultant_n: #[0, 0, -10],
      }
    ],
    reaction_n: #[0, 0, 10],
    eligibility: #{
      eligible: true,
      kept_fraction: 0.42,
      bands: #[
        #{ feature: "fixed_end", nodes: 310, max_von_mises_mpa: 2.4 },
        #{ feature: "load_end", nodes: 260, max_von_mises_mpa: 0.5 }
      ],
      kt: 3,
      sections: #[
        #{
          feature: "fixed_end",
          cuts: 31,
          nominal_mpa: 1.9,
          cut: #{
            axis: "x",
            at_mm: 0.6,
            area_mm2: 192,
            axial_n: 0,
            shear_n: 10,
            bending_nmm: 600,
            torsion_nmm: 0.1,
          },
        },
        #{ feature: "load_end", cuts: 18, nominal_mpa: 0.4 }
      ],
    },
    displacement_mm: 1.36,
    safety_factor: 6.5,
  }
);

@@example(
  AnalysisReport,
  #{
    part: "BEAM-0001",
    load_case: "tip",
    label: "homogeneous solid model; infill and orientation not modelled",
    status: "not_converged",
    code: "fea.not_converged",
    levels: #[
      #{
        level: 1,
        size_mm: 7.2,
        nodes: 1180,
        max_displacement_mm: 1.31,
        max_von_mises_mpa: 5.9,
        nodes_outside_zone: 410,
      }
    ],
    zone: #{ exclude_mm: 5, features: #["fixed_end", "load_end"] },
  }
);

@@example(
  AnalysisLevel,
  #{
    level: 1,
    size_mm: 7.2,
    nodes: 1180,
    max_displacement_mm: 1.31,
    max_von_mises_mpa: 5.9,
    nodes_outside_zone: 410,
  }
);

@@example(AnalysisChange, #{ displacement_pct: 1.8, stress_pct: 1.1 });

@@example(
  AnalysisZone,
  #{ exclude_mm: 5, features: #["fixed_end", "load_end"] }
);

@@example(
  AnalysisLoadCheck,
  #{ feature: "load_end", applied_n: #[0, 0, -10], resultant_n: #[0, 0, -10] }
);

@@example(StrengthEligibility, #{ eligible: true, kept_fraction: 0.42 });
@@example(
  StrengthEligibility,
  #{ eligible: false, reason: "region_small", kept_fraction: 0.04 }
);
@@example(
  StrengthEligibility,
  #{
    eligible: false,
    reason: "zone_may_govern",
    kept_fraction: 0.78,
    bands: #[
      #{ feature: "fixed_left", nodes: 410, max_von_mises_mpa: 7.2 },
      #{ feature: "load_strip", nodes: 190, max_von_mises_mpa: 6.9 }
    ],
  }
);

@@example(
  AnalysisZoneBand,
  #{ feature: "fixed_end", nodes: 310, max_von_mises_mpa: 2.4 }
);
