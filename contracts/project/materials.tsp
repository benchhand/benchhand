// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// materials.toml (design-v8.3 §§2, 6; bead bhn-yxm1r.3): the project's materials by id, each with one
// sub-table per process, [<id>.<process>], typed by that process's plugin.

import "@typespec/json-schema";
import "../process/fdm.tsp";
import "./shared.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/project/materials/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `project/materials.schema.json` 0.2.0 adds the optional `mechanical` sub-table to `ProjectMaterial`, `MaterialMechanical`: `e_mpa` above 0, `nu` from 0 up to but not including 0.5, and `strength_mpa` above 0 (design-v8.7 §6 Static analysis; M3.13, bead `bhn-ni4ib.14`). Every field is optional, because a missing one is a check result, `fea.material_missing`, and the object is closed. `mechanical` was a free sub-table before, kept as it was written, so a `0.1.0` file that already held one with these three fields still validates, and a file whose `mechanical` table holds another key or a value out of range no longer does. Migration note: remove any other key from a `mechanical` table, or rename the table.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `project/materials.schema.json` (version `0.1.0`) is provisional and new. Its root, `MaterialsFile`, is `materials.toml` (design-v8.3 §§2 and 6; bead `bhn-yxm1r.3`): each material's `name` and `density_g_cm3`, an optional `fdm` sub-table, `process/fdm`'s `FdmMaterial`, and any other process's sub-table kept as it is. Every key past `name` and `density_g_cm3` is a table, so a scalar is refused. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Project.Materials;

/** Provisional: materials.toml, the project's materials by id. A part's material names one of these or a built-in of its process plugin. The object is closed (design-v8.3 §2) */
@summary("MaterialsFile")
@id("https://benchhand.dev/contracts/project/materials.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension("propertyNames", Project.Shared.ProjectMaterialId)
model MaterialsFile is Record<ProjectMaterial>;

/** One material. Every other key is a [<id>.<process>] sub-table, a table: one for a process that has no plugin is kept as it is, and a scalar is refused (design-v8.3 §§2, 6) */
@extension("propertyNames", #{ pattern: "^[a-z][a-z0-9_]*$" })
@extension(
  "x-keyword-order",
  #["propertyNames", "properties", "additionalProperties"]
)
model ProjectMaterial {
  @minLength(1)
  name: string;

  /** The density in g/cm3 */
  @minValueExclusive(0)
  density_g_cm3: float64;

  fdm?: Process.Fdm.FdmMaterial;

  /** The elastic data of static analysis, the `[<id>.mechanical]` sub-table (design-v8.7 §6 Static analysis) */
  mechanical?: MaterialMechanical;

  ...Record<Record<unknown>>;
}

/** The isotropic, linear elastic data of a material for static analysis. Every field is optional: a field a load case needs and the table lacks gives `unknown` with `fea.material_missing`, which is a check result, not a schema refusal. The object is closed */
model MaterialMechanical {
  /** Young's modulus in MPa */
  @minValueExclusive(0)
  e_mpa?: float64;

  /** Poisson's ratio, from 0 up to but not including 0.5. A value of 0.5 or more makes the solid incompressible and the stiffness matrix singular */
  @minValue(0)
  @maxValueExclusive(0.5)
  nu?: float64;

  /** The strength in MPa the safety factor is judged against: the user's figure for the part as printed, not a datasheet value for the filament */
  @minValueExclusive(0)
  strength_mpa?: float64;
}

@@example(
  MaterialsFile,
  #{
    petg: #{
      name: "PETG",
      density_g_cm3: 1.27,
      fdm: #{ nozzle_c: #[230, 250], bed_c: #[70, 90], enclosure: "none" },
      mechanical: #{ e_mpa: 2000, nu: 0.35, strength_mpa: 40 },
    },
  }
);

@@example(MaterialMechanical, #{ e_mpa: 2000, nu: 0.35, strength_mpa: 40 });
