// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A version's machine snapshot, .benchhand/version/machines/<process>.json (design-v8.7 §§3, 7; design-v4 §§3, 7;
// bead bhn-gp6tx.6): the machine a save resolved for one process, with the source of each field. It is a recorded
// input, not derived from source, and the manifest's machines table holds the sha256 of its RFC 8785 bytes. A build
// reads the machine from it, never from the live library.

import "@typespec/json-schema";
import "../process/fdm.tsp";
import "../process/sheet.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/machine-snapshot/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `store/machine-snapshot.schema.json` 0.2.0 lets a snapshot hold a press brake: `format` is `benchhand.machine.fdm/1` or `benchhand.machine.sheet/1`, `process` is `fdm` or `sheet`, and `machine` is an `FdmMachine` or a `SheetMachine`, and the three agree: a `sheet` snapshot has the sheet format and a `SheetMachine`, and any other pairing is refused (design-v8.7 §§3, 7; M3.23, bead `bhn-ni4ib.24`). A field of the `rules` table is keyed `rules.<field>`, and `bends`, `punches` and `dies` each by their own name, because a project's entry replaces a list whole. Every snapshot that validated still does. Migration note: none.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `store/machine-snapshot.schema.json` (version `0.1.0`) is provisional and new. Its root, `MachineSnapshot`, is a version's `.benchhand/version/machines/<process>.json`, format `benchhand.machine.fdm/1`: the machine id, the merged `FdmMachine` and the source of each field, `library` or `project`, keyed by the field's name or `calibrated.<field>` (design-v8.7 §§3, 7; bead `bhn-gp6tx.6`). The manifest's `machines` table holds the sha256 of its RFC 8785 bytes. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.MachineSnapshot;

/** Provisional: the resolved machine of one version for one process: an FDM machine, benchhand.machine.fdm/1, or a press brake, benchhand.machine.sheet/1. id is the machine's id in the library and in machines.toml. machine holds the merged field values, a complete FdmMachine or SheetMachine, the one that format and process name: an fdm snapshot has format benchhand.machine.fdm/1 and an FdmMachine, a sheet snapshot benchhand.machine.sheet/1 and a SheetMachine, and any other pairing is refused. provenance names where each field's value came from: the library entry or the project's machines.toml override. A key is a field's name, or for a field of a table such as calibrated or rules <table>.<field>, and a field the machine omits has no key. A reader goes by format first, and refuses any other with store.format_unknown [C-40]. The object is closed (design-v8.7 §7) */
@summary("MachineSnapshot")
@id("https://benchhand.dev/contracts/store/machine-snapshot.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension("if", #{ properties: #{ process: #{ `const`: "fdm" } } })
@extension(
  "then",
  #{
    properties: #{
      format: #{ `const`: "benchhand.machine.fdm/1" },
      machine: #{ properties: #{ process: #{ `const`: "fdm" } } },
    },
  }
)
@extension(
  "else",
  #{
    properties: #{
      format: #{ `const`: "benchhand.machine.sheet/1" },
      machine: #{ properties: #{ process: #{ `const`: "sheet" } } },
    },
  }
)
model MachineSnapshot {
  format: MachineFormat;
  id: MachineName;
  process: MachineProcess;
  machine: SnapshotMachine;
  provenance: Record<MachineSource>;
}

/** The format of a snapshot, by the process it holds: benchhand.machine.<process>/1 */
union MachineFormat {
  "benchhand.machine.fdm/1",
  "benchhand.machine.sheet/1",
}

/** The process plugin a machine belongs to: fdm or sheet */
union MachineProcess {
  "fdm",
  "sheet",
}

/** The machine a snapshot holds: an FdmMachine or a SheetMachine, told apart by its process */
@oneOf
union SnapshotMachine {
  Process.Fdm.FdmMachine,
  Process.Sheet.SheetMachine,
}

/** A machine's id: lower case letters, digits, _ and -, starting with a letter or digit */
@pattern("^[a-z0-9][a-z0-9_-]*$")
scalar MachineName extends string;

/** Where a field's value came from: the user's machine library, or the project's machines.toml */
union MachineSource {
  "library",
  "project",
}

@@example(
  MachineSnapshot,
  #{
    format: "benchhand.machine.fdm/1",
    id: "h2d",
    process: "fdm",
    machine: #{
      process: "fdm",
      build_volume_mm: #[325, 320, 325],
      nozzle_mm: #[0.4, 0.6],
      hotend_max_c: 350,
      bed_max_c: 120,
    },
    provenance: #{
      process: "library",
      build_volume_mm: "library",
      nozzle_mm: "project",
      hotend_max_c: "library",
      bed_max_c: "library",
    },
  }
);

@@example(
  MachineSnapshot,
  #{
    format: "benchhand.machine.sheet/1",
    id: "brake-a",
    process: "sheet",
    machine: #{
      process: "sheet",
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
    },
    provenance: #{ process: "library", punches: "library", dies: "library" },
  }
);
