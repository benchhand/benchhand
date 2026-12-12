<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Security checklist: Record validation and evidence

**Purpose**: Check what the requirements trust when reading records and accepting evidence.
**Created**: 2026-11-28
**Feature**: [Record validation and evidence](../spec.md)

Checked means the written requirement passes. Unchecked means it fails this review. Re-marked at analyze, 2026-11-28: each item cites the FR that covers it, or gives its reason and the phase that defers it.

## Files and integrity

- [x] CHK001 Do the requirements exclude paths outside the project, scratch, temporary files and home-directory paths from evidence? [Boundary, FR-013] **Pass:** FR-013.
- [x] CHK002 Do the requirements specify regular files, symbolic links and how to apply the location rules before testing existence or reading bytes? [Edge-case coverage, FR-011, FR-013, FR-034; S2] **Pass:** FR-039: location, then the no-follow link check and the regular-file check, before existence or any read, for validate's evidence cells and the assessment's reader (spec 003 FR-063). *Superseded by ADR-0026; see FR-039: the path resolves inside its allowed root and the file is regular. There is no no-follow link check.*
- [x] CHK003 Do the requirements reject staged checks as evidence and require a sealed path with a manifest hash? [Integrity, FR-034, FR-035] **Pass:** FR-034 and FR-035, settled by lead 007-Q1.
- [x] CHK004 Do the requirements tie credited findings to the same verified bytes and version used to form the acceptance digest? [Integrity, FR-034 to FR-036; S2] **Pass:** FR-039: the check is credited only after the manifest hash, payload hashes, sealed version and build binding agree, and the inventory comes from the bytes parsed; FR-034 credits a carried check only through that read. Each file is read once: FR-039 detects an unstable read with `fstat` on the one open file, so the parse never reopens the path (analyze check S2).
- [x] CHK005 Does a version-label collision have a shared finding rather than a separately defined collision rule? [Consistency, FR-037] **Pass:** FR-037.

## Exposure and limits

- [x] CHK006 Do the requirements distinguish safe diagnostic text sent to the client from private record content, subprocess diagnostics and host paths? [Privacy, FR-004, FR-010, FR-025, FR-026; S3] **Pass:** FR-040: safe labels only, no host path, traceback or subprocess output in results, saved results or logs, and the one quoted text, FR-004's criteria, as safe comparison text: paths and credential-shaped words masked, then cut at 120 characters and escaped (analyze check S3). `bhn-i1k9` seeds a secret and a host path inside the quoted span. *Superseded in part by ADR-0026; see FR-040: the quoted text isn't masked.*
- [x] CHK007 Does the plan define how to limit record parsing, evidence enumeration, hashing and subprocess work, independently of the MCP argument and result budgets? [Resource limits, FR-026, FR-027, FR-035; S4] **Pass:** FR-041 names the limits for the matrix, record YAML, part folders and the assessment's files and hashed bytes, cites spec 003's budgets for sealed manifests, and refuses with no partial digest; FR-042 bounds the git run.
- [x] CHK008 Does the plan constrain the Git process to the selected project and specify failure behavior when that cannot be guaranteed? [Trust boundary, FR-013, FR-026; S5] **Pass:** FR-042: one absolute executable outside the project, no inherited `GIT_*` variables, the top level checked against the project, bounded run, and `evidence.git_unavailable` with no credit on failure.
- [x] CHK009 Do the requirements keep test-project data out of fixtures and preserve the public behavioral oracle? [Privacy, FR-030] **Pass:** FR-030.
