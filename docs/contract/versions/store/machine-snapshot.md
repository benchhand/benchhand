# `store/machine-snapshot` version history

`store/machine-snapshot.schema.json` (version `0.1.0`) is provisional and new. Its root, `MachineSnapshot`, is a version's `.benchhand/version/machines/<process>.json`, format `benchhand.machine.fdm/1`: the machine id, the merged `FdmMachine` and the source of each field, `library` or `project`, keyed by the field's name or `calibrated.<field>` (design-v8.7 §§3, 7; bead `bhn-gp6tx.6`). The manifest's `machines` table holds the sha256 of its RFC 8785 bytes. Migration note: none, because the contract is new.
