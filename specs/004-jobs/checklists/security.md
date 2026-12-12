<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# Security checklist: Jobs

_Dated record of an earlier review. [ADR-0026](../../../docs/adr/0026-threat-model.md) and the S2 spec cut supersede any redaction, private-mode (0600, 0700, umask) or staged-build-fence mechanism named below (the job fence of FR-014 stands), and the spec, research and data model govern. The text stays as history._

**Purpose**: Review the security requirements at the caller, worker and storage boundaries.
**Created**: 2026-11-28
**Feature**: [Jobs](../spec.md)

Reviewer-owned. Pass (`[x]`) means the requirement is clear and complete, not that it is implemented. Fail (`[ ]`) identifies a gap for analyze.

## Authority and inputs

- [x] CHK001 **Pass**: Do the requirements assign seal, freeze and release admission to their own tool and prohibit starting those kinds through `jobs.start`? [FR-048, Completeness]
- [x] CHK002 **Pass**: Do the requirements say which process identity can be signalled and which identity can only be inspected? [FR-014 to FR-016, Clarity]
- [x] CHK003 **Pass** (analyze 2026-11-28: FR-054: host-registered kinds only, a generated argument contract checked before spawn, approved executables, no shell, a working folder in the project, an environment allowlist (S4); fix pass 2: a `JobWork` kind names its approved provider ids, `jobs.provider_not_approved`): Do the registered-kind requirements say who can register a kind and how its arguments are constrained before launch? [FR-045, FR-046, FR-048, Gap]
- [x] CHK004 **Pass** (analyze 2026-11-28: FR-053: no secret values in arguments, keys, re-run calls, handles, reports, logs, progress or results; references resolved in the host (S3); fix pass 2: the worker's raw output is redacted at reap and deleted, FR-053 and research R9): Do the requirements for persistence and replay identify which argument values and diagnostics must not be written or echoed? [FR-003, FR-006, FR-012, FR-022, Gap]

## Files and resource use

- [x] CHK005 **Pass** (analyze 2026-11-28: FR-051: the host-owned result file is authoritative, read as a regular file without links and checked against its sha256; otherwise `jobs.result_changed` (S1)): Do the retrieval requirements define which file is authoritative and what happens when its contents are invalid or have changed? [FR-032, FR-049, Gap]
- [x] CHK006 **Pass** (analyze 2026-11-28: FR-052: a project-root handle, links refused, identity and `build.json` checked again before removal (S2)): Do the cleanup requirements define how scope is preserved if the staging root or a candidate changes during cleanup? [FR-033 to FR-038, Gap]
- [x] CHK007 **Pass** (analyze 2026-11-28: FR-055 and data-model.md Job settings: every limit, its default and its named outcome (S5); fix pass 2: the row limits hold after each final write, an oversized result is durable, and `writer_hold_ms` is a trigger): Are safety limits and over-limit outcomes specified for job admission, retained metadata, logs and result files? [FR-009, FR-029, FR-032, Gap]
- [x] CHK008 **Pass** (analyze 2026-11-28: FR-025: the next action keeps the key; a keyless start only as a separate named choice (S6)): Does the journal-unavailable requirement give a next action that preserves the retry guarantee of a keyed call? [FR-021, FR-023, FR-025, Coverage]

## Notes

This checklist assesses the written job requirements. Shared middleware and project storage remain with specs 011 and 003.
