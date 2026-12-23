// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The user's machine library, ~/.config/benchhand/machines.toml (design-v8.3 §7; bead bhn-yxm1r.3): complete
// machines by id. A project picks one per process with [machines] in benchhand.toml.

import "@typespec/json-schema";
import "../process/fdm.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/config/machine-library/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `config/machine-library.schema.json` (version `0.1.0`) is provisional and new. Its root, `MachineLibrary`, is the user's `~/.config/benchhand/machines.toml`, complete machines by id, each `process/fdm`'s `FdmMachine` (design-v8.3 §7; bead `bhn-yxm1r.3`). Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Config.MachineLibrary;

/** Provisional: the user's machine library, complete machines by id. The object is closed (design-v8.3 §7) */
@summary("MachineLibrary")
@id("https://benchhand.dev/contracts/config/machine-library.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("propertyNames", #{ pattern: "^[a-z0-9][a-z0-9_-]*$" })
model MachineLibrary is Record<Process.Fdm.FdmMachine>;

@@example(
  MachineLibrary,
  #{
    h2d: #{
      process: "fdm",
      build_volume_mm: #[325, 320, 325],
      nozzle_mm: #[0.4],
      hotend_max_c: 350,
      bed_max_c: 120,
      notes: "Bambu Lab H2D; values from the vendor tech specs page, accessed 2026-11-18",
    },
  }
);
