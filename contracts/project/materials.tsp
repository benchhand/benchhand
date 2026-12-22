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
namespace Project.Materials;

/** Provisional: materials.toml, the project's materials by id. A part's material names one of these or a built-in of its process plugin. The object is closed (design-v8.3 §2) */
@summary("MaterialsFile")
@id("https://benchhand.dev/contracts/project/materials.schema.json")
@extension("x-version", "0.1.0")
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
  ...Record<Record<unknown>>;
}

@@example(
  MaterialsFile,
  #{
    petg: #{
      name: "PETG",
      density_g_cm3: 1.27,
      fdm: #{ nozzle_c: #[230, 250], bed_c: #[70, 90], enclosure: "none" },
    },
  }
);
