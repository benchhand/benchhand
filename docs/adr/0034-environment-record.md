# ADR-0034: The environment store records each provider's last environment

Status: accepted 2027-01-02 (the lead, under the owner's rule for reversible changes; bead `bhn-kv5q6`). Source: bead `bhn-90mcr`, which named this record a new on-disk cache format that needs an ADR, and the owner's report of 2027-01-02 that a plain `benchhand doctor` read every provider environment `unknown` after earlier warm-ups had built them.

## Context

A provider's environment lives in `<cache>/envs/<key>`, where the key covers the interpreter's exact version, the platform and the resolved set (spec 010, FR-030). Only a run of Python and uv can compute the key, and for an unlocked provider only a resolution against the index can. A plain `doctor` must start, install and download nothing (spec 009, FR-019; design-plan section 7), so since bead `bhn-z49g3` it read each environment no warm-up of its own process had looked at as `unknown`, and its verdict was `unknown` even right after `setup`.

## Decision

1. **Each build or reuse of a `uv` environment writes a receipt.** When the builder hands out a finished `uv` environment for a provider's request, it writes `<cache>/env-records/<provider>.json`, an `EnvironmentReceipt` of `contracts/provider/environment-receipt.tsp`: `provider`, `key`, `inputs`, `files` and `at`. `inputs` is the sha256 of the manifest's name and its `environment` table (`requires-python`, dependencies, the lock's path and sha256, pinned files). `files` is the name and sha256 of each pinned file the environment was built with, at most 64. `at` is UTC to the second. When the warm-up merges two providers' jobs into one build of the same key, each finished provider gets its own receipt with its own `inputs`. The file is synced under a unique temporary name and renamed into place through the `env-records` folder opened with no link followed, so two writers leave one whole receipt and a reader sees a whole old or new one. A failed write is logged and the environment is still used.
2. **A `freecad` provider gets no receipt.** The provider builds its own environment when it starts, and the builder's `uv` path never runs for it, so a plain doctor still reads it `unknown` with the fix that starts it, even after a launch. Preflight only resolves and inspects, so it writes none either.
3. **A plain doctor reads the receipt and credits nothing else.** It resolves, builds, downloads and repairs nothing. The receipt counts only while its key names a folder a launch would use: `locate_environment` reuses it with the receipt's own pinned files, each rehashed up to the download cap, and it holds `bin/python` and the manifest's program as the launcher checks them, a dangling link counting as missing. The installed packages aren't checked. Then the environment check is `pass`, "Built as of `at`", while the manifest's inputs match, and `warn` when they changed, since the folder is checked against the pins it was built with. No receipt, or a keyed folder removed whole, is `fail`, "not built". A receipt that isn't one (malformed, a member twice, over its cap, a link) or a folder a launch wouldn't use is `fail` with the reason. `unknown` is kept for evidence that can't be read, an OS error on the receipt or the folder, with the reason. A receipt never reads `ready`: an unlocked provider may resolve a newer wheel, and an interpreter upgrade changes the key, which only `doctor --warm` checks.
4. **An environment check passing isn't the report passing.** The environment check is required, so a fresh install with no receipt fails the doctor's verdict. A `warn` for changed inputs can still fold into a `pass` verdict (spec 009, FR-022).
5. **The receipt is derivable.** Losing it only makes a plain doctor read `fail` until the next warm-up or launch. Nothing migrates it: a receipt an earlier build of this change wrote without `files` reads `fail` until the next warm-up rewrites it.

## Alternatives

- **Keep `unknown` (option B, `bhn-z49g3`).** Honest, but the doctor's verdict can't pass without `--warm`, and its six fixes repeated 60 words each.
- **Compute a locked provider's key offline.** It needs the interpreter's exact version and, for an installed release, the wheels' hashes, which only running Python and uv reads. Against FR-019.
- **One shared index file for all providers.** Two processes would need a lock or would lose each other's entries. One file per provider needs neither.

## Consequences

- A plain `benchhand doctor` passes each `uv` provider's environment check after any earlier warm-up, setup or build whose environment is still there, in any process, whether or not this process finds uv. The report's verdict still folds every other check.
- A locked provider's receipt can be out of date only when the interpreter or a release's wheelhouse changed under unchanged manifest inputs. The check says "built as of", not "ready", and `--warm` resolves the key again.
- `benchhand providers` (PR #1847) reads only its own process's state. It may read the same receipt later, with the same wording rule.
