# `server/machine-tools` version history

`server/machine-tools.schema.json` (version `0.1.0`) is provisional and new. Its root is `MachineNewInput`, the arguments of `machine.new`, and it holds the arguments and payloads of `machine.edit`, `machine.list` and `machine.show` with the four tool descriptors, each `v8_layout` (design-v8.7 §7; bead `bhn-gp6tx.6`). A `machine.new` call with a required field missing is `refused` with `MachineMissingField` entries and writes nothing. Migration note: none, because the contract is new.
