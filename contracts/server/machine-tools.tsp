// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The four machine.* tools (design-v8.7 §7, Tooling and Library writes; bead bhn-gp6tx.6): new and edit write the
// user's machine library through the one-path write, and list and show read it with the project's overrides. A
// call with fields missing is the guided flow of design-v4 §7: it returns the missing fields and writes nothing.

import "@typespec/json-schema";
import "../process/fdm.tsp";
import "../process/sheet.tsp";
import "../store/machine-snapshot.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/server/machine-tools/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `server/machine-tools.schema.json` 0.2.0 takes a press brake: `process` of `machine.new`, `machine.show` and each payload is `fdm` or `sheet`, and `fields` and `machine` are the FDM machine's or the press brake's (design-v8.7 §7; M3.23, bead `bhn-ni4ib.24`). A `machine.new` call for a press brake without a punch or without a die is `refused` with `MachineMissingField` for each, as one for an FDM machine without a volume is. Every call and payload that validated still does. Migration note: none.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `server/machine-tools.schema.json` (version `0.1.0`) is provisional and new. Its root is `MachineNewInput`, the arguments of `machine.new`, and it holds the arguments and payloads of `machine.edit`, `machine.list` and `machine.show` with the four tool descriptors, each `v8_layout` (design-v8.7 §7; bead `bhn-gp6tx.6`). A `machine.new` call with a required field missing is `refused` with `MachineMissingField` entries and writes nothing. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Server.MachineTools;

const machineNewTool: Tool.Descriptor.ToolDescriptor = #{
  name: "machine.new",
  title: "Add a machine to the library",
  description: "Adds a machine to the user's machine library, ~/.config/benchhand/machines.toml, under the id given. Takes the process, fdm or sheet, and the fields known so far. A press brake needs at least one punch and one die. When a required field is missing it returns each missing field with its type, unit, help and an example, writes nothing, and the call is made again with the answers. Refuses an id that the library holds, and a machine that breaks its schema, naming each field. Takes the library lock and writes through the one-path write, so a save an editor made to the file meanwhile is never overwritten.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: #{
    read_only: false,
    destructive: false,
    idempotent: false,
    open_world: false,
  },
};

const machineEditTool: Tool.Descriptor.ToolDescriptor = #{
  name: "machine.edit",
  title: "Edit a machine of the library",
  description: "Sets fields of a machine that the user's machine library holds, keeping the file's comments and layout, and checks the whole machine against its schema before it writes. A field that the call names replaces the field; a table such as calibrated is set field by field. Takes the library lock and writes through the one-path write: an editor's save that lands meanwhile gives write.conflict and its bytes stay where they are, and the bytes the edit replaces are kept under ~/.config/benchhand/recovered/. A version already saved keeps its own snapshot of the machine; the next save records the change.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: #{
    read_only: false,
    destructive: false,
    idempotent: true,
    open_world: false,
  },
};

const machineListTool: Tool.Descriptor.ToolDescriptor = #{
  name: "machine.list",
  title: "List the machines",
  description: "Lists the machines of the user's library and the entries of the open project's machines.toml, the machine each process of the project uses, and the machines with no calibrated values. A project with no machine for the process of its made parts gets machine.missing and the next action machine.new, and a machine it names that neither source holds gets machine.not_found and machine.new with that id. While the project's machines.toml fails to load, no machine in use resolves. Changes nothing.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

const machineShowTool: Tool.Descriptor.ToolDescriptor = #{
  name: "machine.show",
  title: "Show a machine",
  description: "Shows a machine as the open project resolves it: the library entry with the project's overrides merged field by field, and where each field came from. Without an id it shows the machine the project uses for the process, fdm by default, or sheet, and refuses with machine.missing and the next action machine.new when the project has none, or with machine.not_found and machine.new with the id when neither source holds it. Gives no machine while the project's machines.toml fails to load. Changes nothing.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

/** Provisional: the arguments of machine.new, which adds a machine to the user's library (design-v8.7 §7). process names the process plugin, fdm or sheet, id the machine's id in the library, and fields the values known so far, any subset of the machine's fields. The root carries the machineNewTool descriptor, and the payload is MachineNewPayload. A call that leaves a required field out is refused with the missing fields and writes nothing */
@summary("benchhand machine.new arguments, provisional")
@id("https://benchhand.dev/contracts/server/machine-tools.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension("x-tool", machineNewTool)
@extension("x-tool-payload", MachineNewPayload)
model MachineNewInput {
  process: Store.MachineSnapshot.MachineProcess;
  id: Store.MachineSnapshot.MachineName;
  fields?: MachineFields;
}

/** The fields of a machine, any subset: an FDM machine's or a press brake's. A call's process says which, and the machine that results must be complete and valid for it */
union MachineFields {
  Process.Fdm.FdmMachineOverride,
  Process.Sheet.SheetMachineOverride,
}

/** The arguments of machine.edit: the machine's id and the fields to set. A field is set to the value given, and the machine that results must be complete and valid */
@extension("x-tool", machineEditTool)
@extension("x-tool-payload", MachineEditPayload)
model MachineEditInput {
  id: Store.MachineSnapshot.MachineName;
  fields: MachineFields;
}

/** The arguments of machine.list: none */
@extension("x-tool", machineListTool)
@extension("x-tool-payload", MachineListPayload)
model MachineListInput is Tool.Descriptor.NoArguments;

/** The arguments of machine.show: the machine's id, or the process whose machine in use is shown */
@extension("x-tool", machineShowTool)
@extension("x-tool-payload", MachineShowPayload)
model MachineShowInput {
  /** The machine to show; absent shows the machine the project uses for process */
  id?: Store.MachineSnapshot.MachineName;

  /** The process whose machine the project uses, when no id is given; fdm when absent */
  process?: Store.MachineSnapshot.MachineProcess;
}

/** One field that a machine.new call left out: its name, its type, its unit when it has one, what it means and an example value */
model MachineMissingField {
  /** The field's name */
  @minLength(1)
  field: string;

  /** The field's type: number, integer, boolean, string or a list of one */
  @minLength(1)
  type: string;

  /** The unit of a number, such as mm or degC; absent for a field with none */
  unit?: string;

  /** What the field means and where to read it */
  @minLength(1)
  help: string;

  /** A value that the field accepts */
  example: unknown;
}

/** What machine.new returns: the machine's id and process, whether it was written, and the machine that was written, or the required fields still missing. A written call has the machine and no missing field; a refused one has missing fields, or none when the id is taken or the machine is invalid, and no machine */
model MachineNewPayload {
  id: Store.MachineSnapshot.MachineName;
  process: Store.MachineSnapshot.MachineProcess;
  written: boolean;
  machine?: Store.MachineSnapshot.SnapshotMachine;
  missing: MachineMissingField[];
}

/** What machine.edit returns: the machine as it is now, and the names of the fields the call set */
model MachineEditPayload {
  id: Store.MachineSnapshot.MachineName;
  process: Store.MachineSnapshot.MachineProcess;
  machine: Store.MachineSnapshot.SnapshotMachine;
  changed: string[];
}

/** One machine of the library or of the project's machines.toml. calibrated is whether it is a usable machine that holds measured values: calibrated values for an FDM machine, and a coupon-measured bend row for a press brake. An entry that breaks a machine rule, such as a bend row whose die the entry lacks, is never calibrated, and machine.list names the rule it breaks */
model MachineEntry {
  id: Store.MachineSnapshot.MachineName;
  process: Store.MachineSnapshot.MachineProcess;
  calibrated: boolean;
}

/** The machine a project uses for a process: its id, and whether it resolves to a complete machine of that process. A machine of another process never resolves for it */
model MachineInUse {
  process: Store.MachineSnapshot.MachineProcess;
  id: Store.MachineSnapshot.MachineName;
  resolved: boolean;
}

/** What machine.list returns: the library's machines, the ids of the project's overrides, the machine each process uses, and the ids of the machines with no calibrated values */
model MachineListPayload {
  library: MachineEntry[];

  /** The ids that the project's machines.toml holds, in file order */
  project: Store.MachineSnapshot.MachineName[];

  in_use: MachineInUse[];
  uncalibrated: Store.MachineSnapshot.MachineName[];
}

/** What machine.show returns: the machine merged from the library and the project's override, and the source of each of its fields */
model MachineShowPayload {
  id: Store.MachineSnapshot.MachineName;
  process: Store.MachineSnapshot.MachineProcess;
  machine: Store.MachineSnapshot.SnapshotMachine;
  provenance: Record<Store.MachineSnapshot.MachineSource>;
}

@@example(
  MachineNewInput,
  #{
    process: "fdm",
    id: "h2d",
    fields: #{
      build_volume_mm: #[325, 320, 325],
      nozzle_mm: #[0.4],
      hotend_max_c: 350,
    },
  }
);
@@example(MachineNewInput, #{ process: "fdm", id: "h2d" });
@@example(MachineEditInput, #{ id: "h2d", fields: #{ bed_max_c: 120 } });
@@example(MachineListInput, #{});
@@example(MachineShowInput, #{});
@@example(MachineShowInput, #{ id: "h2d" });
@@example(
  MachineMissingField,
  #{
    field: "hotend_max_c",
    type: "number",
    unit: "degC",
    help: "The hotend's highest temperature, from the vendor's spec sheet",
    example: 350,
  }
);
@@example(
  MachineNewPayload,
  #{
    id: "h2d",
    process: "fdm",
    written: false,
    missing: #[
      #{
        field: "hotend_max_c",
        type: "number",
        unit: "degC",
        help: "The hotend's highest temperature, from the vendor's spec sheet",
        example: 350,
      }
    ],
  }
);
@@example(
  MachineNewPayload,
  #{
    id: "h2d",
    process: "fdm",
    written: true,
    machine: #{
      process: "fdm",
      build_volume_mm: #[325, 320, 325],
      nozzle_mm: #[0.4],
      hotend_max_c: 350,
    },
    missing: #[],
  }
);
@@example(
  MachineEditPayload,
  #{
    id: "h2d",
    process: "fdm",
    machine: #{
      process: "fdm",
      build_volume_mm: #[325, 320, 325],
      nozzle_mm: #[0.4],
      hotend_max_c: 350,
      bed_max_c: 120,
    },
    changed: #["bed_max_c"],
  }
);
@@example(MachineEntry, #{ id: "h2d", process: "fdm", calibrated: false });
@@example(MachineInUse, #{ process: "fdm", id: "h2d", resolved: true });
@@example(
  MachineListPayload,
  #{
    library: #[#{ id: "h2d", process: "fdm", calibrated: false }],
    project: #["h2d"],
    in_use: #[#{ process: "fdm", id: "h2d", resolved: true }],
    uncalibrated: #["h2d"],
  }
);
@@example(
  MachineShowPayload,
  #{
    id: "h2d",
    process: "fdm",
    machine: #{
      process: "fdm",
      build_volume_mm: #[325, 320, 325],
      nozzle_mm: #[0.4, 0.6],
      hotend_max_c: 350,
    },
    provenance: #{
      process: "library",
      build_volume_mm: "library",
      nozzle_mm: "project",
      hotend_max_c: "library",
    },
  }
);

@@example(
  MachineNewInput,
  #{
    process: "sheet",
    id: "brake-a",
    fields: #{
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
  }
);
@@example(MachineNewInput, #{ process: "sheet", id: "brake-a" });
@@example(
  MachineMissingField,
  #{
    field: "dies",
    type: "list of tables",
    help: "The dies of the press brake, each with name, v_mm, angle_deg and shoulder_radius_mm in millimetres and degrees, from the tool maker's catalogue",
    example: #[
      #{ name: "v12", v_mm: 12, angle_deg: 88, shoulder_radius_mm: 1.5 }
    ],
  }
);
@@example(
  MachineNewPayload,
  #{
    id: "brake-a",
    process: "sheet",
    written: false,
    missing: #[
      #{
        field: "dies",
        type: "list of tables",
        help: "The dies of the press brake, each with name, v_mm, angle_deg and shoulder_radius_mm in millimetres and degrees, from the tool maker's catalogue",
        example: #[
          #{ name: "v12", v_mm: 12, angle_deg: 88, shoulder_radius_mm: 1.5 }
        ],
      }
    ],
  }
);
@@example(MachineEntry, #{ id: "brake-a", process: "sheet", calibrated: true });
