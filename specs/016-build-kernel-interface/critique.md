# Plan critique: Build kernel interface

**Verdict: BLOCK implementation.** Resolve the failed-job result, reproducibility, cache-key and version-input contracts before K1 merges. Keep the planned separation between the host, the two kernel environments and the part SDK.

Reviewed the spec, plan, research, data model, quickstart and requirements checklist against the constitution, the ADRs, specs 004, 010, 011 and 015, and the provider runtime at `origin/main` (`6ff769d77`). This was a read-only review; no tests were run.

## Product lens

### C1 (high): The job finaliser discards the failure details the build promises

**Location:** `spec.md`, FR-003, FR-016, FR-057 and FR-062; `research.md`, R16 and R18; `data-model.md:104`, tool table.

R16 promises that a failed build preserves the part outcomes, and the coordinator tests require the first actionable model finding and the original slot refusal. But spec 011 FR-062 and `packages/benchhand-core/src/benchhand_core/middleware/finaliser.py:117–132` discard the output of a failed or cancelled job and substitute a generic finding. Marking the work succeeded to preserve the payload instead produces an `ok` envelope and changes spec 004's keyed retry behavior. The proposed `BuildPayload` also has no place for the promised per-part result rows. The distinction matters even if one child finishes successfully before a sibling fails.

**Fix:** Agree on a shared 004/011 path that preserves typed domain findings and supported detail on a failed job, without changing the job's terminal status or bypassing chain finalisation. Define the row for cancelled or unreached parts. Test a model failure, a failed child after a sibling completed, and a refused slot through both the waiting call and `jobs.result`; assert the same kept result, the actionable finding, no staging and a fresh keyed retry. Either declare the optional spec 004 idempotency key in `BuildInput` and its descriptor or remove the keyed-build promise from R16.

### C2 (high): The proposed reproducibility test cannot pass for `build.json`

**Location:** `spec.md`, US1 scenario 3, FR-019 and SC-002; `plan.md`, Contracts and K4a; `quickstart.md:62`.

The spec requires identical manifests and digests across independent jobs, while the plan expressly leaves spec 003's manifest unchanged. `contracts/record/staged-build.tsp:16–25` requires a job ID and completion timestamp and defines the build digest over the whole document. Two independently completed jobs therefore cannot produce the same manifest digest, even if every output byte matches.

**Fix:** Keep spec 003's manifest and digest. Compare the STEP and GLB bytes, deterministic part records and stable input/output maps across independent builds. If a stable content digest is needed, define its separate purpose and inputs with spec 003 rather than calling it the existing build digest. Run the comparison with cold runs at one and several workers as well as a warm run.

### C3 (high): A cache hit can hide a geometry-affecting record edit

**Location:** `spec.md`, FR-020, FR-025 to FR-028 and FR-059; `research.md`, R4; `data-model.md:24,45–53`.

R4 hashes the part folder except metadata plus the provider environment key. Yet the provider request also consumes the record's model frame, manufacturing state and tolerance, expected solid count, product name and pinned font. For example, changing only the expected solid count could reuse an old passing read-back, and changing only a product name could reuse a STEP with the old label. An updated `build.json` input hash would not correct the reused output.

**Fix:** Derive the key from the normalized inputs actually used for part output and acceptance, including the font digest when used. Exclude paths, timing and unrelated metadata, not metadata as a class. State which preflight checks still run on a cache hit. Test edits to expected solids, manufacturing tolerance, product name and font separately, with a finish-only edit as a reuse control.

### C4 (medium): A required build-time read-back has no staging rule

**Location:** `spec.md`, FR-004, FR-024, FR-025 and FR-057; `data-model.md`, `PartBuildRecord` and State transitions.

The spec distinguishes GLB agreement, disagreement and abstention, but a part ends only `pass` or `fail`, and staging waits for successful children. Nothing says whether a disagreement fails, or whether a budget-abstaining read-back can stage an otherwise valid part. A recorded `unknown` is not enough if the enclosing job treats it as a passing read-back.

**Fix:** Specify the part, hook and staging outcome for each agreement state, including the finding and what later consumers may credit. Test a disagreeing mesh and a budget-abstaining mesh through `model.build`, not just the agreement helper. Keep record-level verdicts in list item 31.

## Engineering lens

### C5 (high): A version label does not tell a provider which geometry to read

**Location:** `data-model.md:86–110`, kernel export and inspect params; `spec.md`, FR-030 and FR-034 to FR-040; `research.md`, R13 and R17.

R17 defines a host-to-provider handoff for assembly: actual verified geometry for each leaf. For export and inspect, the proposed inputs name versions and parts but not the resolved geometry or the snapshot declarations the operation needs. Diff also needs a pair of geometries for each compared part. The omissions leave implementers to invent provider-side staging and object-store lookup, or to resolve the same label again against a different state. The tool table also offers only `{step}` for an external STEP query, despite promising distance queries that need targets.

**Fix:** Have the host resolve and retain the spec 003 snapshot, then send each operation its typed, bounded geometry inputs and just the required declarations, following the R17 handoff. Define export's staged/sealed semantics, inspect and diff's snapshot identity, and the STEP-query selectors. Test querying an old version after working-tree geometry and material change, a two-version diff, and a STEP distance query with explicit targets.

### C6 (medium): The diff schema cannot express all the promised outcomes

**Location:** `data-model.md:115–125`, `VersionDiffResult`; `spec.md`, FR-039 to FR-042 and SC-008; `plan.md:330–331`; `quickstart.md:90–92`.

A timed-out candidate might not be known to have changed, but `DiffRow` has no unknown state; a `changed` row requires volumes that the stopped computation did not produce. `complete` is false for approximate or unknown rows but has no rule for an error row. Separately, SC-008 and the quickstart say a one-part change returns only that part, while the data model requires a row for every part. The 4-second deadline test cannot keep completed provider rows with the default 5-second headroom: R13 sends no request in that case.

**Fix:** Define legal state/method/field combinations, completeness in the presence of an error, and whether unchanged rows are returned or only hidden in presentation. Use a positive remaining budget for the partial-results test and keep a separate no-dispatch case for a deadline below headroom.

### C7 (medium): The plan does not distinguish resolution, execution and provenance

**Location:** `spec.md`, FR-005, FR-008, FR-010 and A-12; `data-model.md:73`; `research.md`, R1 and R4; `plan.md`, X13 and X16.

The inline header pins Python and dependencies, but the provider's manifest lock actually selects them. The plan does not say what happens if those pins disagree, or who reads the header before choosing a provider. The result shape names only the kernel and its version, although FR-005 requires every pin. On main, `EnvironmentKey` is an opaque digest, not an inventory; the builder already separates `resolve()` from `build_resolved()` and derives the key from the resolved set (`providers/environments/key.py:50–74`, `providers/environments/builder.py:214–247,307–321`, under `packages/benchhand-core/src/benchhand_core/`). Spec 015's `RuntimeReport` is not a substitute for the selected pins.

**Fix:** Specify one kernel-free header preflight on the host, when the new-part default applies, and a named refusal for an incompatible header. Have spec 010's accessor reuse its resolved-environment seam and return the key and the provenance inputs separately, without a second resolver or a provider-reported key. Verify the stamp, not just the provider reply, against the selected environment.

### C8 (medium): Kernel self-readback does not verify the FreeCAD exchange boundary

**Location:** `plan.md`, K4a and X10; `spec.md`, FR-021 to FR-023 and A-3; `specs/015-freecad-runtime/spec.md`, FR-045; `specs/015-freecad-runtime/research.md`, R10.

The plan checks AP242 with the writer's kernel and tests a mixed-kernel assembly. Neither demonstrates that the supported FreeCAD reader preserves the product tree, labels and placements its downstream hooks need. Spec 015 already assigns consumer golden cases to its compatibility harness; X10 correctly avoids a FreeCAD runtime dependency but leaves the file handoff without an owner for that case.

**Fix:** Agree on a small mixed-kernel AP242 fixture and the expected hierarchy, names and placements. Assign its readback to the first FreeCAD hook that consumes it, using spec 015's compatibility harness. Keep this a file-interface test, not a dependency on FreeCAD at kernel runtime.

Counts: high 4, medium 4, low 0.

