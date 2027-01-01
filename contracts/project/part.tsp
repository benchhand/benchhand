// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// parts/<PN>/part.toml (design-v8.3 §2; bead bhn-yxm1r.3): one part's fields, its build parameters, its
// input bindings and its process hints. supply replaces make_buy (OA-9). Reference and sourcing rules, such as
// a buy part's manufacturer and mpn or designation, or a binding to a missing [build.inputs] entry, are save
// checks (M2.7), not schema rules. The schema holds one pairing: an mpn needs its manufacturer.

import "@typespec/json-schema";
import "../common/quantity.tsp";
import "../process/fdm.tsp";
import "../process/sheet.tsp";
import "./drawing.tsp";
import "./shared.tsp";
import "../record/common.tsp";
import "../store/features.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}project/part/")
@extension(
  "x-history",
  #[
    #{
      version: "0.9.0",
      note: """
        `project/part.schema.json` 0.9.0 bounds what the kernel's part request holds (bead `bhn-dgnlw`), so the record check refuses a value the request would refuse at build with `kernel.request_invalid`: a name in `parameters` or `inputs` is at most 128 characters (`KernelParameterName`), `parameters` holds at most 1,000 entries, a vector parameter at most 1,000 numbers, and `inputs` at most 64 entries. It takes `project/shared` 0.2.0's bound of 128 characters on a material id (bead `bhn-6xr6s`). Migration note: a part that went past a bound was accepted by 0.8.0 and failed at build; it is now refused by the record check.
        """,
    },
    #{
      version: "0.8.0",
      note: """
        `project/part.schema.json` 0.8.0 adds the optional `features` table to `PartFile`, `store/features`' `RecordFeatures` (bead `bhn-4umo9`, design note bhn-7m48k section 1): the named features of a part imported as STEP, which runs no `drawing_features` hook, each a `kind` (`bore`, `shaft` or `plane_face`) and a witness on each of its faces. The table needs `step`, so a part with a `model`, whose hook gives its features, has none. The kernel checks the table against the STEP it reads back, and a table that doesn't hold fails the part with `kernel.features_invalid`. Migration note: none, because the field is new.
        """,
    },
    #{
      version: "0.7.0",
      note: """
        `project/part.schema.json` 0.7.0 bounds `PartDeclaredMass`'s `source` to at most 256 characters, as a string parameter is (`PartParameterText`; bead `bhn-vxfcy`). The source is copied once per part into a build's `checks.json`, so an unbounded one could push it past the 64 MiB its evidence reader reads, and the build now fails with `build.checks_too_large` rather than publish it. The bound is new on a field `0.6.0` left open, so the minor version goes up. Migration note: a `part.toml` whose `mass.source` is longer than 256 characters shortens it. `0.6.0` is the version the field first shipped in, so no such file is expected.
        """,
    },
    #{
      version: "0.6.0",
      note: """
        `project/part.schema.json` 0.6.0 adds the optional `mass` table to `PartFile`, `PartDeclaredMass` (design-v8.8 M6.9c; bead `bhn-9ga8a`): the part's mass as a `value`, a mass quantity, and its `source`, nonblank text such as `weighed` or `slicer estimate for the print settings`, the pattern of a motion joint's `friction_nm`. Both are required. A build's motion cases run the part at it and count it as known, so an FDM part that declares its mass earns `motion.hold` a verdict where its solid volume times density is only an estimate (`motion.mass_estimated`). A value that is no single mass above 0 sends no motion case. Migration note: none, because the field is new.
        """,
    },
    #{
      version: "0.5.0",
      note: """
        `project/part.schema.json` 0.5.0 adds the optional `manufacture` table to `PartFile`, `PartManufacture`, ported from `record/part`'s `manufacture` (design-v8.7 §2 Manufactured state; M3.1, C-22, bead `bhn-ni4ib.1`): `relationship` (`same` or `different`), and for `different` the `state` and `reason`, lower-case names, and at least one of `volume_rel_tolerance` (above 0, at most 0.1) and `volume_abs_tolerance_mm3` (above 0, at most 1000). A `same` table holds no other key. The kernel builds a `different` part twice, the second time through the model's `build_manufacture` hook, and refuses a hook that has no such table with `kernel.manufacture_refused`. `record/part`'s `decision` and `mesh` aren't ported: a decision is its own file in v8, and no build reads the mesh override. Migration note: none, because the field is new.
        """,
    },
    #{
      version: "0.4.0",
      note: """
        `project/part.schema.json` 0.4.0 adds the optional `sheet` table to `PartHints`, `process/sheet`'s `SheetHints`: the `punch` and `die` that serve every bend of the part, both required, and an optional `rolling_direction_deg` from 0 up to but not including 360 (design-v8.7 §6 Selection; M3.23, bead `bhn-ni4ib.24`). `hints.sheet` was a free table before, kept as it was written, so a file whose `[hints.sheet]` holds other keys or lacks `punch` or `die` no longer validates. Migration note: name the punch and die, and remove any other key, or rename the table.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `project/part.schema.json` 0.3.0 types `drawing`, the `[drawing]` table, as `project/drawing`'s `ProjectPartDrawing` in place of an open object (design-v8.7 §2, §10 Part sheets; M4.11, bead `bhn-hdcaj.11`). A table that a `0.2.0` file could hold with other keys, or with a `type` other than `detail`, `vendor_specification` or `source_control`, is now refused, which on a provisional `0.x` contract is a minor change. Migration note: a `[drawing]` table that held a placeholder `type` states one of the three, as `bracket-sheet`'s parts do.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `project/part.schema.json` 0.2.0 adds the optional `load_case` list to `PartFile`, the `[[load_case]]` tables of static analysis (design-v8.7 §6 Static analysis; M3.13, bead `bhn-ni4ib.14`). Each `LoadCase` is closed and holds `id`, `fixed` (at least one feature id whose faces are held in every direction), `forces` (at least one `LoadCaseForce`, a `feature` and `n`, a vector of exactly three numbers in newtons) and an optional `exclude_mm` above 0. A feature id is the lower case name that `drawing_features` gives. That a part has the feature, that ids are unique within a part and that the material has the elastic data are checks of the build and of the save (M2.7, M3.17), not schema rules. The change is minor, because the list is optional. Migration note: none, because a `0.1.0` file holds no `load_case`.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `project/part.schema.json` (version `0.1.0`) is provisional and new. Its root, `PartFile`, is `parts/<PN>/part.toml` (design-v8.3 §2; bead `bhn-yxm1r.3`): `title` and `supply` (`make`, `buy` or `existing`; it replaces `make_buy`, OA-9) are required, and `material`, `process`, `kernel`, `finish`, `mass_target_g`, `model` or `step` (not both), `density_g_cm3`, `manufacturer`, `mpn`, `supplier` and `designation` are optional. `mpn` is the manufacturer's part number and needs `manufacturer`. `supplier`, who the part is bought from, is independent of both and is omitted while none is selected; a supplier's own order number is out of scope in v1. `process` is required when `supply` is `make`, by any plugin id, a registered one or not, and refused for `buy` and `existing`. `parameters` maps a Python-identifier name to a number, a vector, a string of at most 256 characters, a boolean or the long form `{value, min, max}`. `inputs` maps a model parameter to a `[build.inputs]` name. `hints` holds one table per process: `fdm` is `process/fdm`'s `FdmHints`, and a table for a process without a plugin is kept as it is. The other sourcing rules, such as a bought part's manufacturer and `mpn` or its designation, and the binding and range rules are save checks (M2.7). Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Project.Part;

/** Provisional: one part.toml. model and step are exclusive, an mpn needs its manufacturer, and a features table needs step. A made part names its process plugin, by an id that need not be registered, and a bought or existing part names none. The object is closed (design-v8.3 §2) */
@summary("PartFile")
@id("${ID_PREFIX}project/part.schema.json")
@extension("x-version", "0.9.0")
@extension("x-status", "provisional")
@extension("not", #{ required: #["model", "step"] })
@extension("if", #{ properties: #{ supply: #{ `const`: "make" } } })
@extension("then", #{ required: #["process"] })
@extension("else", #{ not: #{ required: #["process"] } })
@extension(
  "dependentRequired",
  #{ mpn: #["manufacturer"], features: #["step"] }
)
model PartFile {
  @minLength(1)
  title: string;

  supply: PartSupply;

  /** A material id of materials.toml or a built-in of the part's process plugin */
  material?: Project.Shared.ProjectMaterialId;

  /** The process plugin id: required for a made part and refused for any other. An id with no plugin is kept, and its process checks are unknown (design-v8.3 §§2, 6) */
  process?: Project.Shared.ProjectProcessId;

  /** The kernel that builds it; omitted, [build] kernel */
  @pattern("^[a-z][a-z0-9_-]*$")
  kernel?: string;

  @minLength(1)
  finish?: string;

  /** The mass target in grams, which mass_target checks */
  @minValueExclusive(0)
  mass_target_g?: float64;

  /** The geometry script, relative to the part's folder */
  `model`?: PartFilePath;

  /** The STEP file of an imported part, relative to the part's folder */
  step?: PartFilePath;

  /** The named features of a part imported as STEP, by id, which its interfaces' ends and load cases name: it needs step, as a part with a model gets its features from its drawing_features hook. The kernel checks each against the STEP it reads back, else the part fails with kernel.features_invalid (bead bhn-4umo9) */
  features?: Store.Features.RecordFeatures;

  /** The density in g/cm3; omitted, the material's */
  @minValueExclusive(0)
  density_g_cm3?: float64;

  /** The part's mass as declared, weighed or reported for the settings it is made with. A motion case runs the part at it, as a known mass, in place of its solid volume times its density, and names it with its source in the verdict. The part still needs a density, its own or its material's: the kernel's inertia at it is scaled to the declared mass (design-v8.8 M6.9c) */
  mass?: PartDeclaredMass;

  /** The manufacturer of a bought part, who owns its mpn */
  @minLength(1)
  manufacturer?: string;

  /** The manufacturer's part number; it needs manufacturer */
  @minLength(1)
  mpn?: string;

  /** The supplier the part is bought from, which may be its manufacturer or a distributor. It is independent of manufacturer and mpn, and omitted while no supplier is selected. A supplier's own order number is out of scope in v1 */
  @minLength(1)
  supplier?: string;

  /** A commodity designation, such as DIN 471 5x0.6 */
  @minLength(1)
  designation?: string;

  /** Why a bought part has no supplier, mpn or eligible designation yet, or that it is ordered against its own drawing (design-v8.7 §2, C-10) */
  sourcing?: PartSourcing;

  /** The customer-furnished ranges of an existing part: authored, never checked (design-v8.7 §2, Q3 (c)) */
  furnished?: PartFurnished;

  /** The part's drawing table, from which the build draws its part sheet (design-v8.7 §10 Part sheets). The save checks also read whether it is there, as a to_drawing part needs it */
  drawing?: Project.Drawing.ProjectPartDrawing;

  /** The build parameters, by the name the model reads; TOML is authoritative (design-v8.3 §2) */
  @maxProperties(1000)
  @extension("propertyNames", PartParameterName)
  parameters?: Record<PartParameter>;

  /** How the part is made relative to its installed shape. Omitted, it is made as installed (design-v8.7 §2, C-22) */
  manufacture?: PartManufacture;

  /** The input bindings: each model parameter that receives a staged input file's path, by the name of a [build.inputs] entry of benchhand.toml */
  @maxProperties(64)
  @extension("propertyNames", PartParameterName)
  inputs?: Record<PartInputName>;

  hints?: PartHints;

  /** The part's static-analysis load cases, the `[[load_case]]` tables. Each id names one case of this part, which the build solves on its own (design-v8.7 §6 Static analysis). At most 64: each is a solve, and each gives two expected pairs */
  @maxItems(64)
  load_case?: LoadCase[];
}

/** Where a part comes from: make, buy, or existing, a part that is there already and is checked but never bought or shipped (design-v8.3 §2; OA-9) */
union PartSupply {
  "make",
  "buy",
  "existing",
}

/** How a bought part is sourced when it has no supplier, mpn or eligible designation: unresolved, or to_drawing, ordered against its own drawing */
@extension("if", #{ properties: #{ status: #{ `const`: "unresolved" } } })
@extension("then", #{ required: #["reason"] })
model PartSourcing {
  status: PartSourcingStatus;

  /** Why it is unresolved, such as "no catalogue M10x1 heat-set insert found" */
  @minLength(1)
  reason?: string;

  /** The requirement the part serves, if any */
  @pattern("^REQ-[0-9]{3}$")
  requirement?: string;
}

/** unresolved: nothing is ordered yet. to_drawing: the part is ordered against its own [drawing] table */
union PartSourcingStatus {
  "unresolved",
  "to_drawing",
}

/** How a made part is manufactured relative to its installed shape: the same, or a different state that the model's build_manufacture(params) builds, such as a strap printed flat and installed bent. A different state names the state, why it differs and the volume tolerance its read-back is held to: the larger of the relative one of the installed volume and the absolute floor. A same table holds nothing else (design-v8.7 §2, C-22) */
@extension("if", #{ properties: #{ relationship: #{ `const`: "different" } } })
@extension(
  "then",
  #{
    required: #["state", "reason"],
    anyOf: #[
      #{ required: #["volume_rel_tolerance"] },
      #{ required: #["volume_abs_tolerance_mm3"] }
    ],
  }
)
@extension(
  "else",
  #{
    not: #{
      anyOf: #[
        #{ required: #["state"] },
        #{ required: #["reason"] },
        #{ required: #["volume_rel_tolerance"] },
        #{ required: #["volume_abs_tolerance_mm3"] }
      ],
    },
  }
)
model PartManufacture {
  /** same: made in its installed shape; different: build_manufacture(params) defines the manufacturing state */
  relationship: "same" | "different";

  /** The manufacturing state's name, such as flat */
  @maxLength(64)
  @pattern("^[a-z][a-z0-9_]*$")
  state?: string;

  /** Why the states differ, such as elastic_bending */
  @maxLength(64)
  @pattern("^[a-z][a-z0-9_]*$")
  reason?: string;

  /** The allowed |V_manufactured - V_installed| / V_installed */
  @minValueExclusive(0)
  @maxValue(0.1)
  volume_rel_tolerance?: float64;

  /** The absolute floor of the allowed volume difference, in mm³ */
  @minValueExclusive(0)
  @maxValue(1000)
  volume_abs_tolerance_mm3?: float64;
}

/** The equipment a customer furnishes for an existing part, with the ranges the product is modelled over. The ranges are authored and never checked (design-v8.7 §2) */
model PartFurnished {
  @minLength(1)
  description?: string;

  ranges?: PartFurnishedRange[];
}

/** One range of customer-furnished equipment, with where the figures come from */
model PartFurnishedRange {
  /** What the range measures, such as hole_pitch */
  @minLength(1)
  dimension: string;

  min: float64;
  max: float64;
  unit: Common.Quantity.units;

  /** Where the range comes from, such as the customer's drawing */
  @minLength(1)
  basis: string;
}

/** A file in the part's folder or below it, with / separators: not absolute, and no . or .. segment */
@pattern("^[^/\\\\\\u0000][^\\\\\\u0000]*$")
@extension("not", #{ pattern: "(^|/)\\.{1,2}(/|$)" })
scalar PartFilePath extends string;

/** A parameter name as the model reads it: a Python identifier */
@pattern("^[A-Za-z_][A-Za-z0-9_]*$")
@maxLength(128)
scalar PartParameterName extends string;

/** The name of a [build.inputs] entry of benchhand.toml */
@pattern("^[A-Za-z_][A-Za-z0-9_-]*$")
scalar PartInputName extends string;

/** A build parameter: a number or a vector in project units, a string of at most 256 characters, a boolean, or the long form of a number with its range. Strings and booleans are passed as they are (design-v8.3 §2) */
union PartParameter {
  float64,
  PartParameterVector,
  PartParameterText,
  boolean,
  PartParameterRange,
}

/** A vector of numbers, in project units */
@minItems(1)
@maxItems(1000)
model PartParameterVector is float64[];

/** A string parameter, at most 256 characters */
@maxLength(256)
scalar PartParameterText extends string;

/** A number with the range the schema save check reads: a value above max or below min is out of range, and one on a bound is in range */
model PartParameterRange {
  value: float64;
  min?: float64;
  max?: float64;
}

/** The part's process hints, one table per process plugin and typed by it. A table for a process that has no plugin is kept as it is (design-v8.3 §§2, 6) */
@extension("propertyNames", Project.Shared.ProjectProcessId)
model PartHints {
  fdm?: Process.Fdm.FdmHints;
  sheet?: Process.Sheet.SheetHints;
  ...Record<Record<unknown>>;
}

/** A load case id, which with the part number names its checks, as BEAM-0001/tip. Lower case, digits, _ and -, starting with a letter */
@pattern("^[a-z][a-z0-9_-]*$")
@maxLength(64)
scalar LoadCaseId extends string;

/** A feature id of the part's `features.json`, as `drawing_features` names it. Whether the part has the feature is the build's check (`fea.feature_unknown`), not the schema's */
@pattern("^[a-z][a-z0-9_]*$")
@maxLength(64)
scalar LoadCaseFeature extends string;

/** One static load case of a part: the faces held in every direction, and the forces on others. It is solved alone, in the part's own frame, with no contact (design-v8.7 §6 Static analysis). The object is closed */
model LoadCase {
  id: LoadCaseId;

  /** The features whose faces are held in every direction. At least one: a part with nothing held has no solution */
  @minItems(1)
  @maxItems(64)
  fixed: LoadCaseFeature[];

  /** The forces, each spread evenly over the faces of its feature. At least one */
  @minItems(1)
  @maxItems(64)
  forces: LoadCaseForce[];

  /** The size in mm of the zone round a held or loaded face that stress is not judged in, because a fully held face gives a singularity at its edge. Omitted, the solver's default of 5 mm (design-v8.7 §6 Convergence) */
  @minValueExclusive(0)
  exclude_mm?: float64;
}

/** A total force on the faces of one feature: n is [x, y, z] in newtons, in the part's frame */
model LoadCaseForce {
  feature: LoadCaseFeature;
  n: Project.Shared.ProjectVec3;
}

/** A part's declared mass and where it comes from, such as a scale or a slicer's estimate for the print settings. Both are required, and a blank source is none. The object is closed */
model PartDeclaredMass {
  /** The mass: a single value, not an interval, above 0. One that isn't sends no motion case */
  @extension("x-dimension", "mass")
  value: global.Common.Quantity.quantity;

  /** Where the mass comes from, at most 256 characters */
  @maxLength(256)
  source: Records.Common.nonblank_text;
}

@@example(
  PartDeclaredMass,
  #{
    value: #{ value: 42.5, units: "g" },
    source: "weighed on the kitchen scale, 2026-12-24",
  }
);

@@example(
  PartFile,
  #{
    title: "Lamp head housing",
    supply: "make",
    material: "petg",
    process: "fdm",
    mass_target_g: 60,
    `model`: "model.py",
    parameters: #{ wall: #{ value: 2.4, min: 1.6, max: 4.0 } },
    hints: #{
      fdm: #{
        nozzle_mm: 0.4,
        layer_height_mm: 0.2,
        walls: 3,
        infill_pct: 25,
        orientation: "as-modelled",
        supports: "auto",
      },
    },
  }
);

@@example(
  LoadCase,
  #{
    id: "tip",
    fixed: #["fixed_end"],
    forces: #[#{ feature: "load_end", n: #[0, 0, -10] }],
  }
);

@@example(LoadCaseForce, #{ feature: "load_end", n: #[0, 0, -10] });

@@example(
  PartManufacture,
  #{
    relationship: "different",
    state: "flat",
    reason: "elastic_bending",
    volume_rel_tolerance: 0.005,
  }
);

@@example(PartManufacture, #{ relationship: "same" });
