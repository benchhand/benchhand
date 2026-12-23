// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The project's machines.toml (design-v8.3 §7; bead bhn-yxm1r.3): overrides of the user's machine library,
// field by field. An id the library lacks must merge to a complete machine; the resolver checks that (M2.5).

import "@typespec/json-schema";
import "../process/fdm.tsp";
import "../process/sheet.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/project/machines/")
namespace Project.Machines;

/** Provisional: a project's machines.toml, its overrides of library machines by id. The object is closed (design-v8.3 §7) */
@summary("ProjectMachines")
@id("https://benchhand.dev/contracts/project/machines.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension("propertyNames", #{ pattern: "^[a-z0-9][a-z0-9_-]*$" })
model ProjectMachines is Record<ProjectMachineEntry>;

/** One override: any subset of the fields of an FDM machine or of a press brake. The two have no field in common but process, so an override fits the one whose fields it names */
union ProjectMachineEntry {
  Process.Fdm.FdmMachineOverride,
  Process.Sheet.SheetMachineOverride,
}

@@example(ProjectMachines, #{ h2d: #{ nozzle_mm: #[0.4, 0.6] } });
