// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A version's machine snapshot, .benchhand/version/machines/<process>.json (design-v8.7 §§3, 7; design-v4 §§3, 7;
// bead bhn-gp6tx.6): the machine a save resolved for one process, with the source of each field. It is a recorded
// input, not derived from source, and the manifest's machines table holds the sha256 of its RFC 8785 bytes. A build
// reads the machine from it, never from the live library.

import "@typespec/json-schema";
import "../process/fdm.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/machine-snapshot/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `store/machine-snapshot.schema.json` (version `0.1.0`) is provisional and new. Its root, `MachineSnapshot`, is a version's `.benchhand/version/machines/<process>.json`, format `benchhand.machine.fdm/1`: the machine id, the merged `FdmMachine` and the source of each field, `library` or `project`, keyed by the field's name or `calibrated.<field>` (design-v8.7 §§3, 7; bead `bhn-gp6tx.6`). The manifest's `machines` table holds the sha256 of its RFC 8785 bytes. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.MachineSnapshot;

/** Provisional: the resolved FDM machine of one version, benchhand.machine.fdm/1. id is the machine's id in the library and in machines.toml. machine holds the merged field values, a complete FdmMachine. provenance names where each field's value came from: the library entry or the project's machines.toml override. A key is a field's name, or for a field of the calibrated table calibrated.<field>, and a field the machine omits has no key. A reader goes by format first, and refuses any other with store.format_unknown [C-40]. The object is closed (design-v8.7 §7) */
@summary("MachineSnapshot")
@id("https://benchhand.dev/contracts/store/machine-snapshot.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model MachineSnapshot {
  format: "benchhand.machine.fdm/1";
  id: MachineName;
  process: "fdm";
  machine: Process.Fdm.FdmMachine;
  provenance: Record<MachineSource>;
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
