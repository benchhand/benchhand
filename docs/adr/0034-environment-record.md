# ADR-0034: The environment store records each provider's last environment

Status: proposed 2027-01-02, for the owner's review with the PR of bead `bhn-kv5q6`. Source: bead `bhn-90mcr`, which named this record a new on-disk cache format that needs an ADR, and the owner's report of 2027-01-02 that a plain `benchhand doctor` read every provider environment `unknown` after earlier warm-ups had built them.

## Context

A provider's environment lives in `<cache>/envs/<key>`, where the key covers the interpreter's exact version, the platform and the resolved set (spec 010, FR-030). Only a run of Python and uv can compute the key, and for an unlocked provider only a resolution against the index can. A plain `doctor` must start, install and download nothing (spec 009, FR-019; design-plan section 7), so since bead `bhn-z49g3` it read each environment no warm-up of its own process had looked at as `unknown`, and its verdict was `unknown` even right after `setup`.

## Decision

1. **Each build or reuse writes a record.** When the builder hands out a finished environment for a provider's request, it writes `<cache>/env-records/<provider>.json`: `{"provider", "key", "inputs", "at"}`. `inputs` is the sha256 of the manifest's name and its `environment` table (`requires-python`, dependencies, the lock's path and sha256, pinned files). `at` is UTC to the second. The file is written under a unique temporary name and renamed into place, so two writers leave one complete record. A failed write is logged and the environment is still used.
2. **A plain doctor reads the record and credits nothing else.** The record counts only while its key names a folder that `locate_environment` would reuse now: the marker records the key and each pinned file still hashes to its sha256. Then the check is `pass`, "Built as of `at`", while the manifest's inputs match, and `warn` when they changed. No record, or a folder gone or refused, is `fail`. `unknown` is kept for a store that can't be read, with the reason. A record never reads `ready`: an unlocked provider may resolve a newer wheel, and an interpreter upgrade changes the key, which only `doctor --warm` checks.
3. **The record is derivable.** Losing it only makes a plain doctor read `fail` until the next warm-up or launch. Nothing migrates it. A record this benchhand doesn't recognise is `unknown`, never trusted.

## Alternatives

- **Keep `unknown` (option B, `bhn-z49g3`).** Honest, but the doctor's verdict can't pass without `--warm`, and its six fixes repeated 60 words each.
- **Compute a locked provider's key offline.** It needs the interpreter's exact version and, for an installed release, the wheels' hashes, which only running Python and uv reads. Against FR-019.
- **One shared index file for all providers.** Two processes would need a lock or would lose each other's entries. One file per provider needs neither.

## Consequences

- `benchhand doctor` passes after any earlier warm-up, setup or build whose environment is still there, in any process.
- A locked provider's record can be out of date only when the interpreter or a release's wheelhouse changed under unchanged manifest inputs. The check says "built as of", not "ready", and `--warm` resolves the key again.
- `benchhand providers` (PR #1847) reads only its own process's state. It may read the same record later, with the same wording rule.
