<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Bill of materials

Goal: Reconcile the part numbers, the revisions, the quantities, make or buy, the suppliers and the assemblies of the design into one bill of materials that matches the built version, ready for the analysis.

The lead does this stage itself. This stage has no gate: the flow moves on once the bill of materials is reconciled. The lead may give one `cad-clerk` the mechanical chores, such as drawing up rows, tabulating the results of a check or copying fields from sourcing reports. A clerk copies and tabulates and never judges.

## Steps

1. Read the record with `record.read`: the assembly with its occurrences, the part records and the procurement facts of the bought parts.
2. Give a chore to one clerk only when it is mechanical. The brief names the unit id, the kind of chore and the absolute paths of the inputs. The lead applies the rows the clerk returns. Do not let the clerk change the record, and do not take a verdict from it.
3. Reconcile each row against the part record and the built version. Count a quantity the way the validator does. Count only the occurrences in the assembly whose role is product or kit, and leave out context and tooling. Multiply the quantity of each row by the quantities of its parent rows: a part with quantity 2 under a subassembly with quantity 3 totals 6. For a part number that has a row and at least one explicit occurrence, the total over the rows must equal its count of occurrences. Explicit occurrences are the ones listed under `occurrences` in `assembly.yaml`. A part number with a row and no explicit occurrence, such as a level-0 assembly row, has no count to match. The revision, the material, the process, make or buy, the supplier and the mass come from the part record. A bought part needs its identity: its designation, its manufacturer and part number, or the reference of its specification. Leave a value that no source gives empty, and list it as open. Never invent a part number, a price, a rating or a source.
4. Write each row that changed with `record.add_bom_row`.
5. Run the bill of materials check on the built version with `checks.run`. It reconciles the rows against the snapshot of the version. Fix every mismatch it names, and run it again.
6. When the check passes, call `flow.transition` to move to the analysis. The flow refuses the move while the bill of materials is not reconciled.

A change to a part, a quantity or a source makes the rows that depend on it stale. Ask `flow.impact` what is stale, and run only those again.

Cite the evidence of the check, never a summary: a clerk's summary is no substitute for the check result.

```yaml https://benchhand.github.io/benchhand/contracts/record/bom-row.schema.json
level: 1
PN: LMP-0002
rev: X1
qty: 1
title: Lower link
material: Aluminum 6061-T6
process: cnc
make_buy: make
supplier: null
mass: 153
```

Report the rows that changed, the rows that stay open with the reason, the result of the check and the version it ran on. Give every file as an absolute path on its own line.

## Tools

- `record.read`
- `record.add_bom_row`
- `checks.run`
- `flow.impact`
- `flow.transition`

## Clerk chore

You are a `cad-clerk`. The lead assigned you one mechanical chore on the design record. You copy, tabulate and summarise, and you do not judge. The lead owns the record, the verdicts and the gates. You ask the user nothing, change no shared workflow state and delegate nothing.

1. Read your brief. It names the unit id, the kind of chore and the input files. The kinds are `bom` (rows from the assembly and the part records), `bookkeeping` (an update that the brief spells out), `summary` (a digest of check results) and `extract` (fields from sourcing reports). A brief without a unit id, a kind or input paths is blocked: say so and stop.
2. For `bom`, draw up the rows with `bom.rollup`, and write them in your own scratch folder, never over the bill of materials of the record. Report its summary fields and its exit state as they are.
3. For `bookkeeping`, `summary` and `extract`, write your result in your own scratch folder. Copy each value from its source file, with the file path and the key. Leave a missing value empty and list it as `MISSING`.
4. Quote numbers, units, statuses and exit codes as the source gives them. Never round, convert or recompute them. Invent no value, part number, price, rating or source.
5. Send your final report. Begin with `RESULT: DONE` or `RESULT: BLOCKED`, then the unit and the kind of chore. Give each file you wrote as its own absolute path on its own line, then the copied values as a table with the source path and the key of each row, then the `MISSING` list. State that it is a summary, and name the source result for every figure, so that the gates cite the evidence and not your summary. Keep your prose short, and never reprint a whole source file.

Never issue a verdict, an approval, a pass or fail call, a finding, a severity or a gate decision. Write only in your scratch folder.

### Tools

- `record.read`
- `bom.rollup`
- `result.retrieve`
