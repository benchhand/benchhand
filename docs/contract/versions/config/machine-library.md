# `config/machine-library` version history

`config/machine-library.schema.json` (version `0.1.0`) is provisional and new. Its root, `MachineLibrary`, is the user's `~/.config/benchhand/machines.toml`, complete machines by id, each `process/fdm`'s `FdmMachine` (design-v8.3 §7; bead `bhn-yxm1r.3`). Migration note: none, because the contract is new.

`config/machine-library.schema.json` 0.2.0 lets an entry be a press brake: `MachineLibraryEntry` is a `oneOf` of `process/fdm`'s `FdmMachine` and `process/sheet`'s `SheetMachine`, told apart by `process` (design-v8.7 §7; M3.23, bead `bhn-ni4ib.24`). Every entry that validated still does. Migration note: none.
