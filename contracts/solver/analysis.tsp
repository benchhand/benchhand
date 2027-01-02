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
@baseUri("${ID_PREFIX}solver/analysis/")
@extension(
  "x-history",
  #[
    #{
      version: "0.4.0",
      note: """
        `solver/analysis.schema.json` moves from 0.3.0 to 0.4.0 (owner's rc.11 walkthrough, timing pass 2: a `hold` case climbed all five mesh levels, the last a single 548.6 s solve, and never converged; bead `bhn-6tdl8`). `AnalysisReport` gains the optional `stopped`, why the ladder stopped at its last level: `converged`, `levels`, the five levels ran out, or `node_budget`, the next level's predicted nodes, the last level's times its growth over the level before, passed the ladder's budget of 150,000 nodes, so it isn't meshed or solved. A report that stopped on `node_budget` is `not_converged` with `fea.not_converged`, as one whose levels ran out is. `AnalysisStatus`'s description names the budget. A failed report carries none. Migration note: a consumer that reads `AnalysisReport` may ignore `stopped`; a study of a large part that converged at level 5 before can stop at level 4 with `fea.not_converged` now.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `solver/analysis.schema.json` 0.3.0 adds `regional_safety_factor` and stops crediting the whole part (design-v8.7 §6 Strength eligibility, C-06; bead `bhn-1n1pz`). The solver reads the stress only at the nodes outside the exclusion zones round the held and loaded faces, so a stress raiser inside a zone can govern unseen, and no band or section check over the zones bounds it. `regional_safety_factor` is the material's strength over the largest stress outside the zones on the finest level: the safety factor of that region alone, never of the whole part, set only beside an eligible stress. `safety_factor`, the whole part's, is no longer written, and the core credits nothing from it. An eligible stress is now evidence of the region's strength only, and `zone_may_govern` is no longer written: the bands stay as evidence of whether the stress rises toward a zone and gate nothing. The new field is optional, so the change is additive. Migration note: a report that 0.2.0 accepted still validates; its `safety_factor` gives no credit, so `fea.strength` reads it as `unknown`.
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

/** Provisional: the report of one load case's analysis. A converged report holds at least two levels, the displacement, the load resultants and the reaction, and, when the stress is eligible, the regional safety factor, and no code. Whether the resultants match the applied forces and the reaction balances them is the load check's (M3.16), not the schema's. Any other report holds a code and neither value, so only a converged solve sets a measured value. A safety factor, regional or not, needs an eligible stress, and a stress is eligible only when its region keeps at least 10 % of the nodes. The object is closed */
@summary("AnalysisReport")
@id("${ID_PREFIX}solver/analysis.schema.json")
@extension("x-version", "0.4.0")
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
            #{ required: #["safety_factor"] },
            #{ required: #["regional_safety_factor"] }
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
    regional_safety_factor: #{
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

  /** Why the ladder stopped at its last level, on a report that isn't failed: it converged, its levels ran out, or the next level's predicted nodes passed the node budget */
  stopped?: AnalysisStop;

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

  /** Deprecated: no longer written. Up to 0.2.0, the material's strength over the largest von Mises stress outside the exclusion zone, credited as the whole part's safety factor. A stress inside a zone is never read, so it is no whole-part figure, and the core credits nothing from it. A ratio, so its unit is dimensionless */
  @minValueExclusive(0)
  safety_factor?: float64;

  /** The material's strength over the largest von Mises stress outside the exclusion zones on the finest level: the safety factor of that region alone, never of the whole part, since a stress inside a zone is never read. Below 1 it shows the part fails; at or above 1 it shows nothing of the whole part. A ratio, so its unit is dimensionless */
  @minValueExclusive(0)
  regional_safety_factor?: float64;
}

/** converged: both tracked values changed by less than the criterion between the last two levels. not_converged: the levels ran out, or the next level's predicted nodes passed the node budget. failed: a mesh, a solver run, a bound or a check of the loads stopped it */
union AnalysisStatus {
  "converged",
  "not_converged",
  "failed",
}

/** Why a ladder stopped: converged, levels (the five levels ran out) or node_budget (the next level's predicted nodes, the last level's times its growth over the one before, passed 150,000) */
union AnalysisStop {
  "converged",
  "levels",
  "node_budget",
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

/** Whether the converged stress counts as evidence of the strength of the region outside the exclusion zone, never of the whole part's. When it isn't eligible, the report says why and holds no safety factor, and the stiffness is unaffected. An eligible stress keeps at least 10 % of the nodes (design-v8.7 C-06) */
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

  /** region_empty: nothing lies outside the zone. region_small: the region keeps under 10 % of the nodes, or under 1,000 on the finest level. peak_at_zone_edge: the peak lies within one coarse element of the zone's edge. zone_may_govern: no longer written; up to 0.2.0, a feature's band holds no node or no stress, or a stress above 80 % of the peak, or the solve gave no bands */
  reason?: StrengthIneligibleReason;

  /** The share of the nodes outside the zone, from 0 to 1 */
  @minValue(0)
  @maxValue(1)
  kept_fraction: float64;

  /** The band just outside the zone round each held and loaded feature on the finest level, the held ones first, as the solver gave them: evidence of whether the stress rises toward a zone, which gates nothing */
  @minItems(1)
  @maxItems(128)
  bands?: AnalysisZoneBand[];
}

union StrengthIneligibleReason {
  "region_empty",
  "region_small",
  "peak_at_zone_edge",
  "zone_may_govern",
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
    },
    displacement_mm: 1.36,
    regional_safety_factor: 6.5,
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
    reason: "peak_at_zone_edge",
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
