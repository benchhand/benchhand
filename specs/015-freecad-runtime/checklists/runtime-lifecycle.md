<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# Runtime lifecycle requirements checklist

**Reviewed**: 2026-12-18 · [Spec](../spec.md) · [Plan](../plan.md)

Written at the analyze step and first marked against the spec at `7a5302464`, then re-marked after the analyze fixes. `[x]` means the requirement passes review; `[ ]` means it fails. Neither measures implementation progress.

- [x] CHK001 Pass (FR-005, FR-006, FR-042): Are the lookup's order, its override and its rule for several unsupported candidates specified? Passed at `7a5302464`. The concrete bundle and AppImage paths and the explicit unreadable override (C10, low) are in the low bead `bhn-ro6f`, Phase 4.
- [x] CHK002 Pass (FR-055): Must qualification run on the tree that merges and on the tree that ships? Analyze: failed, because the triggers were pull requests, pushes to `main` and the nightly run (C3).
- [x] CHK003 Pass (FR-054): Is there a path that qualifies a version before it becomes `supported`, 1.1.4 included? Analyze: failed (C2).
- [x] CHK004 Pass (FR-059): Is the split between this spec's environment steps and spec 010's builder specified: who owns the key, the marker, the deadline and the lock bytes? Analyze: failed, because F4 described its own lifecycle and a key without pin names (C6).
- [x] CHK005 Pass (FR-061): Is wheel compatibility with FreeCAD's Python defined beyond one literal ABI tag? Analyze: failed, because universal and `abi3` wheels didn't fit the `cp311` rule (C8).
- [x] CHK006 Pass (FR-065): Do a same-version retry and two installers of one version keep a working install? Analyze: failed, because one rename can't replace a non-empty folder (S3).
- [x] CHK007 Pass (FR-062, FR-066): Is each job outcome defined: success, timeout, cancel, the provider gone, FreeCAD failing to start and a crash? Analyze: failed, because the deadline had no source and the watchdog's start-up failure and reaping were undefined (C9, S4).
- [x] CHK008 Pass (FR-045, A-8): Do the hooks this spec serves match the current design? Analyze: failed, because User Story 4, FR-045 and A-8 still named sheet-metal unfold and SheetMetal, which the D-44 and D-45 amendments of 2026-12-16 moved to flatmat.
- [x] CHK009 Pass (plan, F8): Does the phase gate name its candidate, how it is installed, its acceptance marker and a runnable path? Analyze: failed, because it asked for a hook run that this spec doesn't ship (T5).
