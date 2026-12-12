<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Security requirements checklist

Reviewed 2026-11-28. Re-marked at analyze, 2026-11-28, against the fixed spec. A pass judges the written
requirement only.

- [x] CHK013. Pass: Is the engine the sole source of gates, and is the guide required to leave the record and stage unchanged? [FR-017, FR-019]
- [x] CHK014. Pass: Are retrieval and continuation defined as reads rather than execution of the original call? [FR-039]
- [x] CHK015. Pass: Is a handle tied to an authorized caller and project across same-process reconnects and stale lookups? The handle is opaque and bound to its project and session. A row from another project gets the unknown-handle refusal, with no replay data and no tool name. Another session of the same project gets the expired refusal. Benchhand serves one person (owner, 003-Q1), so the session is the caller. [FR-039, FR-040; analyze check S1]
- [x] CHK016. Pass: Are the allowed contents, access and retention of stored replay arguments defined? The lookup applies the retention itself, so an idle project can't replay an older row. [FR-040; analyze check S2]
- [x] CHK017. Pass: Do the requirements protect sensitive parser diagnostics in outputs and logs? [FR-035] *Superseded by ADR-0026; see FR-035: nothing is masked or redacted. A YAML error quotes only a rejected scalar, cut to the quote bound.*
- [x] CHK018. Pass: Do the requirements limit guide reads to trusted files when a fragment points outside the guide root or through a symlink? [FR-050]
- [x] CHK019. Pass: Do the requirements separate storage limits from the wire cap and say what happens when either store is full? A result that isn't kept leaves a fixed-size marker that counts toward both session limits, so the refusal state is bounded. [FR-037, FR-048; analyze check S4]
- [x] CHK020. Pass: Do the requirements apply current access, approval and idempotency rules to replay suggestions? Only a `read` tool that is still registered for the surface, with arguments that pass its current input contract, gets a re-run call. [FR-040]
- [x] CHK021. Pass: Do the requirements separate record values and diagnostic text from steps and gate instructions? [FR-051]

**Result: 9 pass, 0 fail** (before analyze: 2 pass, 7 fail).
