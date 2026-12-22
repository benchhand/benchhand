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
import "./shared.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/project/part/")
namespace Project.Part;

/** Provisional: one part.toml. model and step are exclusive, and an mpn needs its manufacturer. A made part names its process plugin, by an id that need not be registered, and a bought or existing part names none. The object is closed (design-v8.3 §2) */
@summary("PartFile")
@id("https://benchhand.dev/contracts/project/part.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("not", #{ required: #["model", "step"] })
@extension("if", #{ properties: #{ supply: #{ `const`: "make" } } })
@extension("then", #{ required: #["process"] })
@extension("else", #{ not: #{ required: #["process"] } })
@extension("dependentRequired", #{ mpn: #["manufacturer"] })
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

  /** The density in g/cm3; omitted, the material's */
  @minValueExclusive(0)
  density_g_cm3?: float64;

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

  /** The part's drawing table, typed by M4.11. The save checks read only whether it is there, as a to_drawing part needs it */
  drawing?: PartDrawing;

  /** The build parameters, by the name the model reads; TOML is authoritative (design-v8.3 §2) */
  @extension("propertyNames", PartParameterName)
  parameters?: Record<PartParameter>;

  /** The input bindings: each model parameter that receives a staged input file's path, by the name of a [build.inputs] entry of benchhand.toml */
  @extension("propertyNames", PartParameterName)
  inputs?: Record<PartInputName>;

  hints?: PartHints;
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

/** The part's drawing table. Its fields are M4.11's: until then the table is kept as it is */
model PartDrawing is Record<unknown>;

/** A file in the part's folder or below it, with / separators: not absolute, and no . or .. segment */
@pattern("^[^/\\\\\\u0000][^\\\\\\u0000]*$")
@extension("not", #{ pattern: "(^|/)\\.{1,2}(/|$)" })
scalar PartFilePath extends string;

/** A parameter name as the model reads it: a Python identifier */
@pattern("^[A-Za-z_][A-Za-z0-9_]*$")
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
  ...Record<Record<unknown>>;
}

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
