// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The FDM process plugin's shapes (design-v8.3 §§6, 7; bead bhn-yxm1r.3): the machine
// (benchhand.machine.fdm/1) and a project's override of one, a material's [<id>.fdm] sub-table, and a
// part's [hints.fdm] table. The plugin's machine_model, material_model and hints_model are the models
// generated from these. Checks that compare two fields, such as a layer range against the largest nozzle,
// are the plugin's, not the schema's.

import "@typespec/json-schema";
import "../project/shared.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/process/fdm/")
@extension(
  "x-history",
  #[
    #{
      version: "0.6.0",
      note: """
        `process/fdm.schema.json` 0.6.0 gives `FdmCalibration` the optional `min_rib_mm`, over 0 (bead `bhn-gaqnh`): the thinnest declared crush rib this machine prints, in millimetres. `fdm.min_feature` holds the rays that run between two faces of a part's `ribbed_bore` rib set (`store/features` 0.3.0) to it with basis `calibrated`, and without it to 0.75 of the nozzle with basis `generic`; every other ray keeps the wall limit. Each field of a calibration is optional, so the change is additive.
        Migration note: none: a machine that 0.5.0 accepted still validates.
        """,
    },
    #{
      version: "0.5.0",
      note: """
        `process/fdm.schema.json` 0.5.0 gives `FdmCalibration` the optional `overhang_max_deg`, over 0 and under 90 (M6.5b, bead `bhn-bn3w.9.16`): the steepest overhang this machine prints without support, in degrees from vertical. `fdm.protect_supports` maps supports past it with basis `calibrated`, and without it past 45 with basis `generic`. `FdmHints.protect` is now read by that check, which judges the hinted orientation against it; `print/hints.json` still gives it to the person who slices. Each field of a calibration is optional, so the change is additive.
        Migration note: none: a machine or part that 0.3.0 accepted still validates.
        """,
    },
    #{
      version: "0.4.0",
      note: """
        `process/fdm.schema.json` 0.4.0 adds `FdmInfillSuggestion`, with `FdmInfillCase` and `FdmInfillPct`, the shape of an FDM part's `infill_suggestion` row in `print/hints.json` and of its entry in the report (M6.5c, bead `bhn-bn3w.9.17`). It holds the fixed `label` "suggestion; unvalidated scaling", the `outcome` (`suggested`, or "no infill meets the limit"), the `infill_pct` (the lowest of 15, 25, 40, 60 and 100 that meets every case's limit, absent when none does), a one-line `message` and the `cases`: the load case, the requirement whose limit judged it, the converged solid safety factor, the limit's minimum and the lowest infill that meets it. It is a suggestion for the person who slices: it is never a check result, never `measured`, and no requirement is verified by it. The change is additive: no existing definition changes.
        Migration note: none, because the definitions are new.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `process/fdm.schema.json` 0.3.0 gives `FdmCalibration` the optional `min_skin_layers`, an integer from 1 to 1000 (M6.5a, bead `bhn-bn3w.9.15`): the fewest layers a horizontal skin needs: `fdm.min_feature` fails a top or bottom skin of fewer, with basis `calibrated`, and without it one of fewer than 3, with basis `generic`. A skin of enough layers adds nothing to the check's wall rule. Each field of a calibration is optional, so the change is additive.
        Migration note: none: a machine that 0.2.0 accepted still validates.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `process/fdm.schema.json` 0.2.0 bounds `hotends` and `material_slots` above by 9007199254740991, the largest integer I-JSON carries, as `RequestId` of `provider/protocol` is (M3.23, bead `bhn-ni4ib.24`). A call with a larger integer was refused as `chain.validation.argument_not_json` before the contract judged it, so no argument that reached the contract is refused now that wasn't. Migration note: none.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `process/fdm.schema.json` (version `0.1.0`) is provisional and new, a definitions-only contract: the FDM process plugin's shapes (design-v8.3 §§6 and 7; bead `bhn-yxm1r.3`). `FdmMachine` is `benchhand.machine.fdm/1`: `process` (`fdm`), `build_volume_mm` (three axes over 0), `nozzle_mm` (at least one, each 0.1 to 2.0 mm) and `hotend_max_c` are required, and `layer_min_mm`, `layer_max_mm`, `bed_max_c`, `heated_chamber`, `chamber_max_c`, `enclosed`, `vented`, `hotends`, `material_slots`, `materials`, `slicer_profile`, `notes` and `calibrated` stay omitted until known. Temperatures are 0 to 500 °C, and a complete machine with `chamber_max_c` needs `heated_chamber = true` (design-v4 §7 Validation). `FdmMachineOverride` holds the same fields, all optional and each checked alone, for a project's override. `FdmMaterial` is a material's `[<id>.fdm]` sub-table: `nozzle_c` and `bed_c` ranges, `enclosure` (`none`, `recommended`, `required` or `heated`) and an optional `chamber_c`. `FdmHints` is a part's `[hints.fdm]`: `nozzle_mm`, `layer_height_mm`, `walls`, `infill_pct` (0 to 100), `orientation` (`as-modelled` or a rotation) and `supports` (`none`, `auto` or `tree`), each optional. Rules across two fields, such as a layer range against the largest nozzle, are the plugin's. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Process.Fdm;

/** Provisional: the FDM process plugin's machine, material sub-table and part hints (design-v8.3 §§6, 7). A definitions-only contract: machines.toml, materials.toml and part.toml refer to its definitions */
@summary("FdmProcess")
@id("https://benchhand.dev/contracts/process/fdm.schema.json")
@extension("x-version", "0.6.0")
@extension("x-status", "provisional")
union FdmProcess {
  unknown,
}

/** A temperature in degrees Celsius, from 0 to 500 */
@minValue(0)
@maxValue(500)
scalar FdmCelsius extends float64;

/** A temperature range [min, max] in degrees Celsius */
@minItems(2)
@maxItems(2)
model FdmCelsiusRange is FdmCelsius[];

/** A nozzle diameter in millimetres, from 0.1 to 2.0 */
@minValue(0.1)
@maxValue(2.0)
scalar FdmNozzleMm extends float64;

/** A build-volume axis in millimetres, over 0 */
@minValueExclusive(0)
scalar FdmAxisMm extends float64;

/** A material id */
@minLength(1)
scalar FdmMaterialName extends string;

/** The values a machine's calibration prints measured. Each field is omitted until it is measured, and a check that needs an omitted one uses a stated generic basis or records unknown (design-v8.3 §§6, 7) */
model FdmCalibration {
  /** The hole compensation, in millimetres; slicer advice only */
  hole_offset_mm?: float64;

  /** The shaft compensation, in millimetres; slicer advice only */
  shaft_offset_mm?: float64;

  /** The thinnest feature this machine prints, in millimetres; fdm.min_feature uses it with basis calibrated */
  @minValueExclusive(0)
  min_feature_mm?: float64;

  /** The thinnest declared crush rib this machine prints, in millimetres: fdm.min_feature holds the rays between two faces of a part's ribbed_bore rib set to it with basis calibrated, and without it to 0.75 of the nozzle with basis generic */
  @minValueExclusive(0)
  min_rib_mm?: float64;

  /** The fewest layers a horizontal skin needs, from this machine's calibration; fdm.min_feature fails a top or bottom skin of fewer, with basis calibrated, and without it one of fewer than 3, with basis generic */
  @minValue(1)
  @maxValue(1000)
  min_skin_layers?: integer;

  /** The steepest overhang this machine prints without support, in degrees from vertical, from its calibration; fdm.protect_supports maps supports past it with basis calibrated, and without it past 45 with basis generic */
  @minValueExclusive(0)
  @maxValueExclusive(90)
  overhang_max_deg?: float64;

  /** The measured accuracy in X and Y, in millimetres */
  @minValueExclusive(0)
  xy_accuracy_mm?: float64;

  /** The measured accuracy in Z, in millimetres */
  @minValueExclusive(0)
  z_accuracy_mm?: float64;
}

/** A complete FDM machine, benchhand.machine.fdm/1: a library entry, or a project entry whose id the library lacks. process, build_volume_mm, nozzle_mm and hotend_max_c are required, and every other field stays omitted until it is known; a check that needs an omitted field records unknown or uses a stated generic basis. chamber_max_c needs heated_chamber = true. Unknown fields are refused (design-v8.3 §7; design-v4 §7 Validation) */
@extension("if", #{ required: #["chamber_max_c"] })
@extension(
  "then",
  #{
    required: #["heated_chamber"],
    properties: #{ heated_chamber: #{ `const`: true } },
  }
)
model FdmMachine {
  /** The process plugin id */
  process: "fdm";

  ...FdmMachineFields;
}

/** A project's machines.toml entry over the library entry of the same id: any subset of the machine's fields, merged field by field (design-v8.3 §7). Each field is checked alone, so an override may set chamber_max_c without heated_chamber; the merged machine must be a complete FdmMachine */
model FdmMachineOverride {
  /** The process plugin id */
  process?: "fdm";

  ...OptionalProperties<FdmMachineFields>;
}

/** The fields of an FDM machine after process */
model FdmMachineFields {
  /** The build volume, [x, y, z] in millimetres, each over 0 */
  @minItems(3)
  @maxItems(3)
  build_volume_mm: FdmAxisMm[];

  /** The nozzle diameters the machine takes, in millimetres, each once */
  @minItems(1)
  @uniqueItems
  nozzle_mm: FdmNozzleMm[];

  /** The thinnest layer, in millimetres */
  @minValueExclusive(0)
  layer_min_mm?: float64;

  /** The thickest layer, in millimetres */
  @minValueExclusive(0)
  layer_max_mm?: float64;

  /** The hotend's highest temperature, in degrees Celsius */
  hotend_max_c: FdmCelsius;

  /** The bed's highest temperature, in degrees Celsius; omitted while unknown */
  bed_max_c?: FdmCelsius;

  /** Whether the chamber is heated */
  heated_chamber?: boolean;

  /** The heated chamber's highest temperature, in degrees Celsius; on a complete machine it needs heated_chamber = true */
  chamber_max_c?: FdmCelsius;

  /** Whether the machine is enclosed */
  enclosed?: boolean;

  /** Whether the enclosure has an exhaust */
  vented?: boolean;

  /** How many hotends the machine has */
  @minValue(1)
  @maxValue(9007199254740991)
  hotends?: integer;

  /** How many filaments it can load at once, 1 without a material system */
  @minValue(1)
  @maxValue(9007199254740991)
  material_slots?: integer;

  /** The material ids the machine prints; omitted, fdm.material_supported only warns */
  @uniqueItems
  materials?: FdmMaterialName[];

  /** The slicer profile name, copied into print/hints.json */
  @minLength(1)
  slicer_profile?: string;

  /** Free text, such as where the values came from */
  notes?: string;

  calibrated?: FdmCalibration;
}

/** Whether a material needs an enclosure: none, recommended, required (enclosed or vented) or heated (a heated chamber) */
union FdmEnclosure {
  "none",
  "recommended",
  "required",
  "heated",
}

/** A material's [<id>.fdm] sub-table in materials.toml: the nozzle and bed ranges, the enclosure it needs, and an optional chamber range (design-v8.3 §6) */
model FdmMaterial {
  /** The nozzle temperature range */
  nozzle_c: FdmCelsiusRange;

  /** The bed temperature range */
  bed_c: FdmCelsiusRange;

  enclosure: FdmEnclosure;

  /** The chamber temperature range */
  chamber_c?: FdmCelsiusRange;
}

/** How the part lies on the bed: as-modelled, or a rotation from the modelled pose */
union FdmOrientation {
  "as-modelled",
  Project.Shared.ProjectRotation,
}

/** A part's [hints.fdm] table in part.toml: how it should be printed. Every field is optional, and a part without the table has no hints (design-v8.3 §6; M3.6) */
model FdmHints {
  /** The nozzle diameter to print with, in millimetres; fdm.nozzle_layer checks it against the machine */
  nozzle_mm?: FdmNozzleMm;

  /** The layer height, in millimetres */
  @minValueExclusive(0)
  layer_height_mm?: float64;

  /** The number of perimeter walls */
  @minValue(1)
  walls?: integer;

  /** The infill, in percent from 0 to 100 */
  @minValue(0)
  @maxValue(100)
  infill_pct?: float64;

  orientation?: FdmOrientation;

  /** The support style: none, auto or tree */
  supports?: FdmSupports;

  /** Feature ids of faces to keep free of supports, or cosmetic. fdm.protect_supports fails the hinted orientation when one of their faces needs support or receives it, and print/hints.json gives them to the person who slices as an instruction (design-v8.7 §6 Outputs; design-v8.8 §14 M6.5; C-38) */
  @minItems(1)
  @uniqueItems
  protect?: FdmFeatureId[];

  /** A note to the person who slices. print/hints.json gives it as an instruction, and no check reads it (design-v8.7 §6 Outputs; C-38) */
  @minLength(1)
  note?: string;
}

/** A feature id, as the part's drawing_features emits it */
@minLength(1)
scalar FdmFeatureId extends string;

/** The support style: none, auto or tree */
union FdmSupports {
  "none",
  "auto",
  "tree",
}

/** The infill a suggestion offers, in percent: the lowest of 15, 25, 40, 60 and 100 that meets a limit */
union FdmInfillPct {
  15,
  25,
  40,
  60,
  100,
}

/** The outcome of an infill suggestion: an infill that meets every limit, or none does */
union FdmInfillOutcome {
  "suggested",
  "no infill meets the limit",
}

/** One converged load case of an FDM part, judged by its requirement's limit. The solid safety factor is fea.strength's measured value on the homogeneous solid model; the scaled factor of an infill is that value times (infill / 100) to the power 1.5, a Gibson-Ashby scaling that is not validated for FDM (M6.5c) */
model FdmInfillCase {
  /** The load case's id on the part */
  @minLength(1)
  load_case: string;

  /** The requirement whose limit judges the case: the one that verifies fea.strength on it with the largest minimum */
  @pattern("^REQ-[0-9]{3}$")
  requirement: string;

  /** The converged safety factor of the solid, from fea.strength's measured value */
  solid_safety_factor: float64;

  /** The minimum the requirement's limit asks of the safety factor */
  limit_min: float64;

  /** The lowest infill whose scaled safety factor meets limit_min; absent when none does */
  infill_pct?: FdmInfillPct;
}

/** An FDM part's infill suggestion, from the converged load cases that a requirement's limit judges: the lowest infill that meets every case's limit, or none. It is labelled a suggestion with unvalidated scaling. It is never a check result, never measured and never credit: no check reads it and no requirement is verified by it (design-v8.8 M6.5c) */
model FdmInfillSuggestion {
  /** What the figure is: a suggestion, from a scaling that is not validated */
  label: "suggestion; unvalidated scaling";

  outcome: FdmInfillOutcome;

  /** The lowest infill that meets every case's limit; absent exactly when no infill meets the limit */
  infill_pct?: FdmInfillPct;

  /** The suggestion as a sentence, with its label */
  @minLength(1)
  message: string;

  /** The cases the suggestion rests on, by load case id */
  @minItems(1)
  cases: FdmInfillCase[];
}

@@example(
  FdmProcess,
  #{
    nozzle_mm: 0.4,
    layer_height_mm: 0.2,
    walls: 3,
    infill_pct: 25,
    orientation: "as-modelled",
    supports: "auto",
    protect: #["seat_bore"],
    note: "Print the shade down",
  }
);
