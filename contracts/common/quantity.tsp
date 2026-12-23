// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/common/quantity/")
@extension(
  "x-history",
  #[
    #{
      version: "2.0.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `common/quantity.schema.json` moves from 1.0.0 to 2.0.0.
        """,
    },
    #{
      version: "1.0.0",
      note: """
        `common/quantity.schema.json` 1.0.0 is new. It holds the one quantity type, the closed unit list and the 22 dimensions. Its `x-units` table gives each unit its dimension and factor, `deg_C` its offset, and each dimension its canonical unit.
        """,
    }
  ]
)
namespace Common.Quantity;

/** The one quantity type of every benchhand contract: a value or a closed interval, in a unit of one closed list. Each unit has one dimension and an exact conversion to its dimension's canonical unit, which the x-units table of units gives. The record service adds the checks a schema cannot state: finite numbers, ordered intervals and unit dimensions */
@summary("benchhand quantity and unit table")
@id("https://benchhand.dev/contracts/common/quantity.schema.json")
@extension("x-version", "2.0.0")
union QuantityTable {
  unknown,
}

/** The physical dimension of a unit. Each dimension has one canonical unit, which x-units on units names */
union dimension {
  "length",
  "area",
  "volume",
  "plane_angle",
  "force",
  "torque",
  "pressure",
  "mass",
  "density",
  "temperature",
  "time",
  "frequency",
  "speed",
  "energy",
  "energy_per_length",
  "energy_per_area",
  "power",
  "thermal_conductivity",
  "thermal_expansion",
  "ratio",
  "cycle_count",
  "count",
}

/** The closed unit set. x-units gives each unit its dimension and its factor to the dimension's canonical unit (canonical = value * factor + offset; only deg_C has an offset), and each dimension its canonical unit. An unlisted unit is refused, never guessed */
@extension(
  "x-units",
  #{
    units: #{
      mm: #{ dimension: "length", factor: 1 },
      um: #{ dimension: "length", factor: 0.001 },
      m: #{ dimension: "length", factor: 1000 },
      mm2: #{ dimension: "area", factor: 1 },
      mm3: #{ dimension: "volume", factor: 1 },
      deg: #{ dimension: "plane_angle", factor: 1 },
      rad: #{ dimension: "plane_angle", factor: 57.29577951308232 },
      N: #{ dimension: "force", factor: 1 },
      kN: #{ dimension: "force", factor: 1000 },
      N_mm: #{ dimension: "torque", factor: 0.001 },
      N_m: #{ dimension: "torque", factor: 1 },
      MPa: #{ dimension: "pressure", factor: 1 },
      GPa: #{ dimension: "pressure", factor: 1000 },
      bar: #{ dimension: "pressure", factor: 0.1 },
      g: #{ dimension: "mass", factor: 1 },
      kg: #{ dimension: "mass", factor: 1000 },
      kg_m3: #{ dimension: "density", factor: 1 },
      g_cm3: #{ dimension: "density", factor: 1000 },
      deg_C: #{ dimension: "temperature", factor: 1, offset: 273.15 },
      K: #{ dimension: "temperature", factor: 1 },
      s: #{ dimension: "time", factor: 1 },
      min: #{ dimension: "time", factor: 60 },
      h: #{ dimension: "time", factor: 3600 },
      d: #{ dimension: "time", factor: 86400 },
      cycles: #{ dimension: "cycle_count", factor: 1 },
      count: #{ dimension: "count", factor: 1 },
      rpm: #{ dimension: "frequency", factor: 0.016666666666666666 },
      Hz: #{ dimension: "frequency", factor: 1 },
      mm_s: #{ dimension: "speed", factor: 1 },
      m_s: #{ dimension: "speed", factor: 1000 },
      percent: #{ dimension: "ratio", factor: 0.01 },
      dimensionless: #{ dimension: "ratio", factor: 1 },
      J: #{ dimension: "energy", factor: 1 },
      J_m: #{ dimension: "energy_per_length", factor: 1 },
      kJ_m2: #{ dimension: "energy_per_area", factor: 1 },
      W: #{ dimension: "power", factor: 1 },
      kW: #{ dimension: "power", factor: 1000 },
      W_m_K: #{ dimension: "thermal_conductivity", factor: 1 },
      um_m_K: #{ dimension: "thermal_expansion", factor: 0.000001 },
      per_K: #{ dimension: "thermal_expansion", factor: 1 },
    },
    canonical: #{
      length: "mm",
      area: "mm2",
      volume: "mm3",
      plane_angle: "deg",
      force: "N",
      torque: "N_m",
      pressure: "MPa",
      mass: "g",
      density: "kg_m3",
      temperature: "K",
      time: "s",
      frequency: "Hz",
      speed: "mm_s",
      energy: "J",
      energy_per_length: "J_m",
      energy_per_area: "kJ_m2",
      power: "W",
      thermal_conductivity: "W_m_K",
      thermal_expansion: "per_K",
      ratio: "dimensionless",
      cycle_count: "cycles",
      count: "count",
    },
  }
)
union units {
  "mm",
  "um",
  "m",
  "mm2",
  "mm3",
  "deg",
  "rad",
  "N",
  "kN",
  "N_mm",
  "N_m",
  "MPa",
  "GPa",
  "bar",
  "g",
  "kg",
  "kg_m3",
  "g_cm3",
  "deg_C",
  "K",
  "s",
  "min",
  "h",
  "d",
  "cycles",
  "count",
  "rpm",
  "Hz",
  "mm_s",
  "m_s",
  "percent",
  "dimensionless",
  "J",
  "J_m",
  "kJ_m2",
  "W",
  "kW",
  "W_m_K",
  "um_m_K",
  "per_K",
}

/** A value or a closed interval (lower <= upper) in one unit */
@extension(
  "oneOf",
  #[
    #{
      required: #["value"],
      not: #{ anyOf: #[#{ required: #["lower"] }, #{ required: #["upper"] }] },
    },
    #{ required: #["lower", "upper"], not: #{ required: #["value"] } }
  ]
)
model quantity {
  value?: float64;
  lower?: float64;
  upper?: float64;
  units: units;
}

@@example(QuantityTable, #{ value: 3, units: "mm" });
@@example(quantity, #{ value: 3, units: "mm" });
@@example(quantity, #{ lower: 20, upper: 60, units: "deg_C" });
@@example(units, "N_m");
@@example(dimension, "plane_angle");
