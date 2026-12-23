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
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `project/machines.schema.json` 0.2.0 lets an override be a press brake's: `ProjectMachineEntry` is `process/fdm`'s `FdmMachineOverride` or `process/sheet`'s `SheetMachineOverride` (design-v8.7 §7; M3.23, bead `bhn-ni4ib.24`). The two share only `process` and `notes`, so an override fits the one whose fields it names. A project's `rules` table merges with the library's field by field, and one that gives another `source` while keeping a figure of the library's is refused by the resolver as `machine.rules_relabel`. Every override that validated still does. Migration note: none.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `project/machines.schema.json` (version `0.1.0`) is provisional and new. Its root, `ProjectMachines`, is a project's `machines.toml`, overrides by machine id, each `process/fdm`'s `FdmMachineOverride` (design-v8.3 §7; bead `bhn-yxm1r.3`). That an id the library lacks merges to a complete machine is the resolver's rule (M2.5). Migration note: none, because the contract is new.
        """,
    }
  ]
)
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
