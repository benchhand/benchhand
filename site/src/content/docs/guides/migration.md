---
title: Migrate a prototype record
description: See what a project record from the prototype, record version 2, needs to reach record version 3.
sidebar:
  order: 1
---

benchhand reads a record at `record_version: 3` only.
A record from the prototype is at record version 2, under the folder `hw/`.
benchhand keeps its own record under `design/`, and never writes under `hw/`.
`benchhand record migrate` is deprecated: it shows the changes a prototype record needs, and writes nothing.
The [record migration contract](/reference/contracts/record-migration/) lists every change, and the rule that makes it.

## When to run it

Run it when you have a prototype project and want to see how far its record is from version 3.
benchhand refuses a record with the finding `record.version_unsupported` for any `record_version` in `design/product.yaml` other than 3, or for none, and changes nothing.

The migration accepts two sources:

- prototype record version 2;
- record version 1, from an early prototype release, which has the same format.

A record already at version 3 needs nothing, and the migration reports it as `current`.
Any other version is refused, and nothing changes.

Some records are refused whatever the rules would change:

- **A frozen record.** A record with `flow.frozen` is refused with `migrate.frozen_anchor`. The freeze's acceptance digest covers the bytes of the ledgers and the artifacts they cite, and the migration never recomputes it.
- **A `deprecated` decision without a replacement.** A decision with `status: deprecated` and no `superseded-by` is refused with `migrate.deprecated_status`. It asks you to pick `accepted`, `rejected` or `superseded`.
- **A layout the editor can't change in place.** The rules edit YAML at the positions of the values they change, so they keep comments, key order, quoting and line endings as written. A node they can't locate that way is refused with `migrate.unsupported_layout`, such as a tagged mapping, an anchored node or a merge key (`<<`). The finding names the file, the place in it and the hand fix, which is usually to write the node out in full.
- **Symbolic links that leave the record.** `hw/` itself as a link, `hw/product.yaml` as a link, a link whose target is outside the project and a link to a directory are all refused before any file is read.

## Dry run

Give it the project's `hw/` directory:

```sh
benchhand record migrate hw
```

A dry run writes nothing under the project.
For each file it would change, it prints a header line with the path and the rules that apply, then a unified diff:

```text
# hw/product.yaml: record-version, human-approval
```

It then validates a copy of the migrated record in a temporary directory, and prints every finding, from the rules and from that validation.
Each finding gives its severity, its code, the path and its message, and a fix when there is one:

```text
error migrate.deprecated_status hw/decisions/DR-007-motor.md#/status: status deprecated has no record version 3 counterpart, and the file names no superseded-by
  fix: Set status to accepted, rejected, or superseded with superseded-by: [DR-###] naming its replacement, then migrate again.
```

The last line is the status and the count of files, such as `ready: 12 files`.
`ready` means the rules convert the record cleanly.
`refused` means a refusal, or a migrated record that doesn't validate, and the dry run lists every finding to fix.

The command exits 1 on a refusal, and 2 on bad arguments.

## Apply and undo are deprecated

`benchhand record migrate --apply hw`, `--apply --resume hw` and `--undo <backup>` refuse with the finding `migrate.deprecated` and exit 1.
They read no file and write nothing.
A `.benchhand/migrate-backups/` folder that an earlier apply left stays as it is, until you delete it by hand.

A future apply will copy `hw/` to `design/` with the rules' changes, and leave `hw/` untouched.

## What the rules change

- **Every gate asks.** The rules write no `policy.yaml`, so every gate asks you for approval. A prototype setting that let some gates pass without you gives the finding `migrate.gates_now_ask`, and its fix says how to set [`policy.yaml`](/concepts/policy/policy-yaml/).
- **Gate decisions become design decisions.** A prototype decision that recorded a gate keeps its status as a design decision, with the finding `migrate.gate_decision`. It doesn't become a gate decision, because it has no approval channel, approver or quote to give.
- **Migrated approvals are confirmed at the next human gate.** A prototype approval doesn't list the items it covers, so a migrated decision has no [approval scope](/concepts/process/approvals/). It doesn't count as covering the whole stage, and the next human gate confirms it.
- **Sealed history keeps its bytes.** `hw/versions/`, `hw/checks/` and `hw/releases/` are never rewritten, because a seal or a digest states their bytes. benchhand reads a built version still at version 2 by upgrading it in memory, and writes nothing back. A digest recorded for that version stays valid.
