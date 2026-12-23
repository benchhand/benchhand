// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The user's machine library, ~/.config/benchhand/machines.toml (design-v8.3 §7; bead bhn-yxm1r.3): complete
// machines by id, an FDM machine or a press brake (design-v8.7 §7; bead bhn-ni4ib.24). A project picks one per process with [machines] in benchhand.toml.

import "@typespec/json-schema";
import "../process/fdm.tsp";
import "../process/sheet.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/config/machine-library/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `config/machine-library.schema.json` 0.2.0 lets an entry be a press brake: `MachineLibraryEntry` is a `oneOf` of `process/fdm`'s `FdmMachine` and `process/sheet`'s `SheetMachine`, told apart by `process` (design-v8.7 §7; M3.23, bead `bhn-ni4ib.24`). Every entry that validated still does. Migration note: none.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `config/machine-library.schema.json` (version `0.1.0`) is provisional and new. Its root, `MachineLibrary`, is the user's `~/.config/benchhand/machines.toml`, complete machines by id, each `process/fdm`'s `FdmMachine` (design-v8.3 §7; bead `bhn-yxm1r.3`). Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Config.MachineLibrary;

/** Provisional: the user's machine library, complete machines by id, each an FDM machine or a press brake. The object is closed (design-v8.3 §7) */
@summary("MachineLibrary")
@id("https://benchhand.dev/contracts/config/machine-library.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension("propertyNames", #{ pattern: "^[a-z0-9][a-z0-9_-]*$" })
model MachineLibrary is Record<MachineLibraryEntry>;

/** One library entry: a machine of a process plugin, told apart by its process (design-v8.7 §7) */
@oneOf
union MachineLibraryEntry {
  Process.Fdm.FdmMachine,
  Process.Sheet.SheetMachine,
}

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
    `brake-a`: #{
      process: "sheet",
      max_force_kn: 400,
      bed_length_mm: 1250,
      punches: #[
        #{
          name: "straight-88",
          height_mm: 100,
          tip_angle_deg: 88,
          tip_radius_mm: 0.8,
        }
      ],
      dies: #[
        #{ name: "v12", v_mm: 12, angle_deg: 88, shoulder_radius_mm: 1.5 }
      ],
      bends: #[
        #{
          material: "dc01",
          thickness_mm: 2.0,
          punch: "straight-88",
          die: "v12",
          convention: "din",
          k: 0.84,
          source: #{
            kind: "coupon",
            ref: "three 90° coupons",
            date: "2026-12-20",
          },
        }
      ],
    },
  }
);
