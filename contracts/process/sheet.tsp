// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The sheet-metal process plugin's shapes (design-v8.7 §§6, 7; O22; bead bhn-ni4ib.24): the press brake
// (benchhand.machine.sheet/1) and a project's override of one, a material's [<id>.sheet] sub-table, and a part's
// [hints.sheet] table. The plugin's machine_model, material_model and hints_model are the models generated from
// these. Rules that compare fields of a machine, such as a bend row's punch against the entry's punches, are the
// machine resolver's (machines/sheet_rules.py), not the schema's.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/process/sheet/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `process/sheet.schema.json` 0.2.0 bounds a bend row's `k_by_r_over_t` to at most 64 points, the most a `cad-app/unfold` request's `kTable` of `provider/protocol` takes, so every table the record holds reaches flatmat whole (M3.25, bead `bhn-ni4ib.26`). A table of 65 points or more was valid in 0.1.0 and no `cad-app/unfold` request could carry it. Migration note: such a row is refused now; split it, or keep the 64 points that span the radii the parts bend at.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `process/sheet.schema.json` (version `0.1.0`) is provisional and new, a definitions-only contract: the sheet process plugin's shapes (design-v8.7 §§6 and 7; bead `bhn-ni4ib.24`). `SheetMachine` is `benchhand.machine.sheet/1`: `process` (`sheet`), at least one `punches` entry and at least one `dies` entry are required, and `max_force_kn`, `bed_length_mm`, `rules` and `bends` stay omitted until known. A `SheetPunch` has `name`, `height_mm`, `tip_angle_deg` and `tip_radius_mm`, and a gooseneck's throat as `throat_depth_mm`, `throat_bottom_mm` and `throat_top_mm`; a `SheetDie` has `name`, `v_mm`, `angle_deg` and `shoulder_radius_mm`. A `SheetBend` row has `material`, `thickness_mm` (0.01 to 100 mm), `punch`, `die`, `convention` (`ansi` or `din`), exactly one of `k` and `k_by_r_over_t`, each K at most 1 under `ansi` and at most 2 under `din`, and a `source` of `kind` (`coupon`, `shop`, `vendor` or `standard`), `ref` and `date`, which a row can't lack. `SheetRules` is the named set of flatmat thresholds that a press brake's entry may override, with a required `source`, and any other field is refused. `SheetMachineOverride` holds a machine's fields, all optional, for a project's override. `SheetMaterial` is a material's `[<id>.sheet]` sub-table and `SheetHints` a part's `[hints.sheet]`. Rules across fields, such as a row's `die` against the entry's dies, a gooseneck's throat against its height and `bend.k_ambiguous`, are the machine resolver's. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Process.Sheet;

/** Provisional: the sheet process plugin's press brake, material sub-table and part hints (design-v8.7 §§6, 7). A definitions-only contract: machines.toml, materials.toml and part.toml refer to its definitions */
@summary("SheetProcess")
@id("https://benchhand.dev/contracts/process/sheet.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
union SheetProcess {
  unknown,
}

/** A tool's name in a press brake entry: a punch's or a die's, which a bend row and a part's hints name */
@minLength(1)
scalar SheetToolName extends string;

/** A calendar date, YYYY-MM-DD */
@pattern("^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
scalar SheetDate extends string;

/** Where a figure came from. coupon is measured bends, shop the shop's published table, vendor a material supplier's table, and standard DIN 6935 (design-v8.7 §6 The bend table). A result's basis follows it: coupon gives calibrated, shop and vendor give machine, and standard gives generic */
union SheetSourceKind {
  "coupon",
  "shop",
  "vendor",
  "standard",
}

/** The source of a bend row, a rules table or a material's figures: its kind, a reference a person can follow, and the date it was taken or read. A figure without one is refused */
model SheetSource {
  kind: SheetSourceKind;

  /** A reference a person can follow, such as the coupon's description or the table's name */
  @minLength(1)
  ref: string;

  date: SheetDate;
}

/** A punch: flatmat's tool fields, in millimetres and degrees. No open standard exists for tool geometry (design-v8.7 §7). A gooseneck sets throat_depth_mm. The object is closed */
model SheetPunch {
  name: SheetToolName;

  /** The height from the tip to where the clamp begins, in millimetres */
  @minValueExclusive(0)
  height_mm: float64;

  /** The angle of the tip, in degrees, over 0 and under 180 */
  @minValueExclusive(0)
  @maxValueExclusive(180)
  tip_angle_deg: float64;

  /** The radius of the tip, in millimetres */
  @minValue(0)
  tip_radius_mm: float64;

  /** How far a gooseneck's throat leans back, in millimetres; omitted for a straight punch */
  @minValueExclusive(0)
  throat_depth_mm?: float64;

  /** Where a gooseneck's nose ends and its throat begins, measured from the tip, in millimetres */
  @minValue(0)
  throat_bottom_mm?: float64;

  /** Where a gooseneck's throat ends, measured from the tip, in millimetres; omitted, the full height */
  @minValueExclusive(0)
  throat_top_mm?: float64;
}

/** A die: flatmat's tool fields, in millimetres and degrees. The object is closed */
model SheetDie {
  name: SheetToolName;

  /** The width of the V opening, in millimetres */
  @minValueExclusive(0)
  v_mm: float64;

  /** The angle of the V, in degrees, over 0 and under 180 */
  @minValueExclusive(0)
  @maxValueExclusive(180)
  angle_deg: float64;

  /** The radius of the shoulders, in millimetres */
  @minValue(0)
  shoulder_radius_mm: float64;
}

/** How a bend row states its K. ansi: the neutral axis's offset over the thickness, from 0 to 1, as flatmat takes it. din: DIN 6935's k, which is 2K, from 0 to 2; the core converts it to K (design-v8.7 §6 The bend table) */
union SheetConvention {
  "ansi",
  "din",
}

/** One point of a K table: K by the inner radius over the thickness. The value is read in the row's convention */
model SheetKPoint {
  /** The inner radius over the thickness */
  @minValue(0)
  r_over_t: float64;

  /** K, or for a din row k, which the row's convention bounds: ansi from 0 to 1, din from 0 to 2 */
  @minValue(0)
  @maxValue(2)
  k: float64;
}

/** One row of a press brake's bend table: the material, the thickness to 0.01 mm, the punch and die, the convention and the K, and its source (design-v8.7 §6). A row gives exactly one of k and k_by_r_over_t. Each K is at most 1 under ansi and at most 2 under din. Two rows with the same material, thickness, punch and die are bend.k_ambiguous. A row's punch and die name tools of the entry. A row without a source is refused. The object is closed */
@extension("if", #{ required: #["k"] })
@extension("then", #{ not: #{ required: #["k_by_r_over_t"] } })
@extension("else", #{ required: #["k_by_r_over_t"] })
@extension(
  "dependentSchemas",
  #{
    convention: #{
      `if`: #{ properties: #{ convention: #{ `const`: "ansi" } } },
      then: #{
        properties: #{
          k: #{ maximum: 1 },
          k_by_r_over_t: #{ items: #{ properties: #{ k: #{ maximum: 1 } } } },
        },
      },
    },
  }
)
model SheetBend {
  /** The material id, as materials.toml or the plugin's built-in materials name it */
  @pattern("^[a-z0-9][a-z0-9_-]*$")
  material: string;

  /** The sheet's thickness, in millimetres, from 0.01 to 100; a part's measured thickness is matched to 0.01 mm, half a step rounding up */
  @minValue(0.01)
  @maxValue(100)
  thickness_mm: float64;

  /** The punch, by its name in the entry */
  punch: SheetToolName;

  /** The die, by its name in the entry */
  die: SheetToolName;

  convention: SheetConvention;

  /** A scalar K, or for a din row k. Its range follows the convention: ansi from 0 to 1, din from 0 to 2 */
  @minValue(0)
  @maxValue(2)
  k?: float64;

  /** K by the inner radius over the thickness, each point in the row's convention, with distinct r_over_t; at most 64 points, the most a cad-app/unfold kTable takes */
  @minItems(1)
  @maxItems(64)
  k_by_r_over_t?: SheetKPoint[];

  source: SheetSource;
}

/** The overrides of flatmat's rule thresholds that a press brake's entry may set, with the source of the figures. These are the thresholds that the sheet-bracket and sheet-box fixtures use; any other flatmat field comes after v1 (design-v8.7 §6 Limits and basis; K-4). A check judged on one has basis machine. The object is closed */
model SheetRules {
  /** The shortest flange as a multiple of the die's V */
  @minValueExclusive(0)
  min_flange_v?: float64;

  /** The shortest flange as a multiple of the thickness, plus the inner radius */
  @minValueExclusive(0)
  min_flange_t?: float64;

  /** The share of a bend's length that must meet the shortest flange, from over 0 to 1 */
  @minValueExclusive(0)
  @maxValue(1)
  flange_fraction?: float64;

  /** A hole's edge from the bend's tangent line, as a multiple of the thickness plus the inner radius */
  @minValueExclusive(0)
  hole_to_bend_t?: float64;

  /** A hole's edge from the bend's centre line, as a multiple of the die's V */
  @minValueExclusive(0)
  hole_to_bend_v?: float64;

  /** The width of a bend relief as a multiple of the thickness */
  @minValueExclusive(0)
  relief_width_t?: float64;

  /** The share of the band beyond a bend's end that material may fill before a relief is missing, from 0 to 1 */
  @minValue(0)
  @maxValue(1)
  relief_fill?: float64;

  /** The relief radius round the corner where two bends meet, as a multiple of the thickness */
  @minValueExclusive(0)
  corner_relief_t?: float64;

  /** The share of that disc that material may fill, from 0 to 1 */
  @minValue(0)
  @maxValue(1)
  corner_fill?: float64;

  /** The gap between folded flanges at a corner, in millimetres */
  @minValue(0)
  corner_gap?: float64;

  source: SheetSource;
}

/** The fields of a press brake after process. Required: at least one punch and at least one die. Optional: the largest force, the bed's length, the rule overrides and the bend table (design-v8.7 §7) */
model SheetMachineFields {
  /** The largest force the press brake gives, in kilonewtons; a tonnage rule without it is unknown */
  @minValueExclusive(0)
  max_force_kn?: float64;

  /** The length of the bed, in millimetres; a tool length rule without it is unknown */
  @minValueExclusive(0)
  bed_length_mm?: float64;

  /** The punches, each named once */
  @minItems(1)
  punches: SheetPunch[];

  /** The dies, each named once */
  @minItems(1)
  dies: SheetDie[];

  rules?: SheetRules;

  /** The bend table: a row per material, thickness, punch and die */
  bends?: SheetBend[];

  /** Free text, such as where the values came from */
  notes?: string;
}

/** A complete press brake, benchhand.machine.sheet/1: a library entry, or a project entry whose id the library lacks. process, at least one punch and at least one die are required. Unknown fields are refused (design-v8.7 §7) */
model SheetMachine {
  /** The process plugin id */
  process: "sheet";

  ...SheetMachineFields;
}

/** A project's machines.toml entry over the library entry of the same id: any subset of the press brake's fields, merged field by field, a list replaced whole (design-v8.7 §7). The merged machine must be a complete SheetMachine */
model SheetMachineOverride {
  /** The process plugin id */
  process?: "sheet";

  ...OptionalProperties<SheetMachineFields>;
}

/** A material's [<id>.sheet] sub-table in materials.toml: the figures the sheet checks read, and the source of them. flatmat's built-in materials are typical values, so a check that reads one has basis generic (design-v8.7 §6 Material) */
model SheetMaterial {
  /** The tensile strength in MPa, for the bending force */
  @minValueExclusive(0)
  rm_mpa: float64;

  /** The smallest inner radius over the thickness for a bend line across the rolling direction */
  @minValue(0)
  min_r_over_t: float64;

  /** The smallest inner radius over the thickness for a bend line along the rolling direction */
  @minValue(0)
  min_r_over_t_along_grain: float64;

  /** Whether the material may be hemmed */
  hem_allowed: boolean;

  source: SheetSource;
}

/** A part's [hints.sheet] table in part.toml: the punch and die that serve every bend of the part, and the rolling direction when it is known. A part without the table has no hints (design-v8.7 §6 Selection) */
model SheetHints {
  /** The punch, by its name in the press brake's entry */
  punch: SheetToolName;

  /** The die, by its name in the press brake's entry */
  die: SheetToolName;

  /** The rolling direction in the flat pattern, in degrees from its x axis, from 0 up to but not including 360 */
  @minValue(0)
  @maxValueExclusive(360)
  rolling_direction_deg?: float64;
}

@@example(
  SheetProcess,
  #{ punch: "straight-88", die: "v12", rolling_direction_deg: 90 }
);
