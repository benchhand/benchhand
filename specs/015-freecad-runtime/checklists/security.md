<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# Security requirements checklist

**Reviewed**: 2026-12-18 · [Spec](../spec.md) · [Plan](../plan.md)

Written at the analyze step and first marked against the spec at `7a5302464`, then re-marked after the analyze fixes. ADR-0026 sets the scope: honest mistakes, crashes, bad inputs and ordinary concurrent edits. `[x]` means the requirement passes review; `[ ]` means it fails. Neither measures implementation progress.

- [x] CHK001 Pass (FR-015, FR-063): Is each archive checked against a shipped digest before use, and is the digest's upstream source recorded? Analyze: failed, because a re-pin could take its digest from the served bytes (S1).
- [x] CHK002 Pass (FR-064): Do the extraction caps hold while each actual format writes: DMG, AppImage and the addon tarball? Analyze: failed, because the caps were written for tar and zip only (S2).
- [x] CHK003 Pass (FR-065): Is publication atomic and safe on retry, on a crash and with two installers? Analyze: failed (S3).
- [x] CHK004 Pass (FR-066): Does a job end when the provider crashes, even when a child inherited a pipe? Analyze: failed, because the pipe's ownership and the watchdog's teardown were unspecified (S4).
- [x] CHK005 Pass (FR-067): Is each child process's argv, environment, stdin, working folder and output defined? Analyze: failed, because only the provider's own environment was specified, and FreeCAD's stdout could reach the protocol stream (S5).
- [x] CHK006 Pass (FR-068): Are result reads bounded reads of a regular file at a contained path? Analyze: failed (S6).
- [x] CHK007 Pass (FR-069): Is a shared ready environment free of state that jobs write? Analyze: failed, because `user/` sat in the shared environment (S7).
- [x] CHK008 Pass (FR-070): Are work caps fixed constants (ADR-0026 decisions 3 and 6)? Analyze: failed (S8).
- [x] CHK009 Pass (FR-035, FR-067): Are credentials kept out of diagnostics without a scanner or a mask (ADR-0026, cut 9)? Analyze: failed, because FR-035 named a disclosure filter that spec 010 FR-073 dropped, and T009 asked for redaction.
- [x] CHK010 Pass (FR-034): Does FreeCAD stay out of the host process (Constitution III)? Passed at `7a5302464`.
- [x] CHK011 Pass (FR-013, FR-019): Does a download need consent, with no MCP tool able to start one? Passed at `7a5302464`.
- [x] CHK012 Pass (FR-018, FR-023): Are the user's FreeCAD installs and their FreeCAD folders left unchanged? Passed at `7a5302464`.
