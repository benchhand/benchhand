# `project/machines` version history

`project/machines.schema.json` (version `0.1.0`) is provisional and new. Its root, `ProjectMachines`, is a project's `machines.toml`, overrides by machine id, each `process/fdm`'s `FdmMachineOverride` (design-v8.3 §7; bead `bhn-yxm1r.3`). That an id the library lacks merges to a complete machine is the resolver's rule (M2.5). Migration note: none, because the contract is new.

`project/machines.schema.json` 0.2.0 lets an override be a press brake's: `ProjectMachineEntry` is `process/fdm`'s `FdmMachineOverride` or `process/sheet`'s `SheetMachineOverride` (design-v8.7 §7; M3.23, bead `bhn-ni4ib.24`). The two share only `process` and `notes`, so an override fits the one whose fields it names. A project's `rules` table replaces the library's whole, because its `source` states where all of its figures came from; that is the resolver's rule. Every override that validated still does. Migration note: none.
