# Task review: Build kernel interface

**Verdict: BLOCK implementation dispatch until the high findings are resolved.** The graph has a sensible contracts-first shape, but it can declare readiness without a working provider launch, a real MCP integration, or a candidate verification run.

Reviewed `specs/016-build-kernel-interface/tasks.graph.json` and the supplied 44-entry `live-tasks.json` snapshot. Graph keys identify planned work; bead IDs identify live entries where relevant. No ledger changes or test runs were made.

## What is sound

- K1 separates the public hook contracts from the private child contracts and gives the latter independent review (`tasks.graph.json`, T001–T003). The live closing bead waits on the spec 010 seam swap and the adopted assembly and logging work (`live-tasks.json:1254–1384`).
- The written environment-key stub is fail-safe for reuse: no key means no hit, and the swap must run tests without the fake (`tasks.graph.json`, T017 and T025). The local-wheel standalone test is separate from the index swap (T032–T033).
- **Batch limit passes.** The largest live named batch is `k2-guards` at three; all other named live batches and all graph batches have at most two (`live-tasks.json`, `metadata.batch`; `tasks.graph.json`, `metadata.batch`). Unbatched work is not counted as a shared batch.

## Findings

### T1 (high): Kernel tasks can become ready without a host that can launch either kernel

**Location:** `tasks.graph.json`, T009, T010, T022–T024 and their edges; `live-tasks.json:4–112`; `plan.md`, X1.

T009 asks for real locked environments, T010 asks for provider conformance, and the coordinator tests require spec 010's real host. Main's `ProviderHost` still refuses every non-`system` environment under `STUB(bhn-5lyd)` (`packages/benchhand-core/src/benchhand_core/providers/host.py:151–160`). The graph and live package/hook beads do not tie the production launch to that producer. A manually started process or fake provider on a system manifest can pass a test without proving the built-in `uv` manifests work.

**Fix:** Add the spec 010 UV-launch producer as a prerequisite of the first real-host UV acceptance, or separate stub-testable work from a named integration swap that waits for that task. Keep the epic relation `related`. Verify one real-host request against each built-in manifest before flag removal.

### T2 (high): `related` records integration context but does not make its acceptance runnable

**Location:** `tasks.graph.json`, T020 and T034; live `bhn-0a0x4` and `bhn-9mvu1` (`live-tasks.json:1254–1384,2611–2680`).

T020 says its real spec 005 service test runs when `bhn-t069` lands; it has only related edges to the external producers and no stub-and-swap split. T034 says exactly the same about spec 014's stdio server, using a related edge to the epic rather than a checkable dependency on the server task. The closing bead can become ready before the tool path it must run exists. T034 also does not require the actual `version.seal` run promised by `quickstart.md:108`.

**Fix:** Keep cross-epic sequencing `related`. Give real-consumer acceptance a task-level dependency on the producing task or contract, or split out stub-backed tasks and make their real-integration swaps prerequisites of closing. Keep early fixture work runnable. Require the closing test to build, seal and read the two versions through the real MCP route; assert both its inspect result and the baseline `sdk.describe`/`sdk://describe` pairing.

### T3 (high): The proposed gate verifies a local build, not the release candidate

**Location:** `tasks.graph.json`, T035; live `bhn-y0xs5` (`live-tasks.json:1958–1961`); `docs/design-plan.md:532–539`.

The task has the right ordering and says to stop for the owner, but it substitutes wheels built from `main` and the public lamp-arm example for the installed prerelease wheels and a copy of a real `benchhand-test-project` record. The success criterion only asks that exit codes be listed, not that the operations succeed. An empty `git status --porcelain` does not establish byte equality for ignored contents.

**Fix:** Keep the local lamp-arm run as T034's integration evidence. For the candidate gate, record the released wheel versions, successful tool outcomes, and before/after checks of the authored record on a disposable real-record copy. Do not publish its data. Record the owner's approval separately from the worker's evidence before the phase advances.

### T4 (medium): The diff stub drops the deadline protection it is meant to enable

**Location:** `tasks.graph.json`, T025 and T030–T031; `live-tasks.json:692–759`; `research.md`, R13.

The no-key stub safely disables reuse; the no-deadline stub instead sends the configured diff budget even if the real hook deadline is shorter. T025 correctly gates closing on the swap, but no spec 010 producer task is identified, and the lowered-deadline acceptance as written cannot dispatch with the default headroom.

**Fix:** While the deadline seam is absent, keep the diff undispatched and return unknown rows, or restrict that stub to test fixtures. Retain the spec 010 epic's `related` edge; add a block to the precise producer when filed. Give the swap two real-host cases: a positive reduced budget that keeps completed rows and a deadline below headroom that sends nothing.

### T5 (medium): The index swap waits for a publish action that does not publish the SDK

**Location:** `tasks.graph.json`, T032–T033; `live-tasks.json:2384–2403,2683–2745`.

Live T033 (`bhn-w137b`) blocks on `bhn-ktmb.speckit.implement.1`. That owner action covers `benchhand-kernel` and `benchhand-freecad`, not `benchhand-sdk`. Closing the action cannot make the exact SDK version installable from the index. It can also hold the SDK verification for an unrelated FreeCAD publication.

**Fix:** Point the swap at list item 42's SDK-specific producer once assigned. Keep the owner-only first publish separate from the automated task and the distribution epic relation `related`. Keep the local wheel as interim evidence, not as proof of SC-009's index installation.

### T6 (medium): Some FR citations lack a behavior that can fail the task

**Location:** `tasks.graph.json`, T006–T007, T011, T013–T015 and T021; corresponding live tasks, including `bhn-7rfwe`, `bhn-75lt9` and `bhn-q6w5z`.

T011 tests header refusals and mixed-kernel dispatch, not the FR-010 default for a newly authored part. T007 tests that a guard runs, not FR-048's per-printer calibration or refusal of wrong volume or solid count. T013–T014 do not demand byte-identical GLB across fresh runs and worker counts under FR-019. T021 tests absence from registry views, not FR-060's separate prohibition on dispatching a known private name; T003 already identifies why that matters on main.

**Fix:** Add explicit behavioral cases to the existing tasks: a new default-build123d part plus an existing CadQuery part; calibration changes and a wrong-result thread refusal; cold-run STEP/GLB equality; and actual dispatch refusals on MCP, debug and CLI. Also require the stage-specific child contract and admission mismatch cases from S7. A contract example or `just check` alone does not exercise these behaviors.

### T7 (medium): The conformance command and phase do not match the current kit

**Location:** `tasks.graph.json`, T010 and T013/T027/T028 edges; `quickstart.md`, K3; `justfile:333–338`; `tools/provider_conformance/provider_conformance/cli.py:105–151`.

`just provider-conformance` takes no provider argument on main and runs all built-ins plus the reference provider under the invoking interpreter. T010 calls it by provider name from two isolated environments, but does not assign the recipe change or the kit input fixtures. Full conformance is also demanded before the functional hook beads that depend on T010.

**Fix:** Reuse the kit's per-manifest runner with explicit fixtures inside each pinned environment. Let T010 deliver registration and a checkable smoke case. Put full typed build/export/inspect conformance after the functional hooks, and require it before T034 removes the flag.

### T8 (low): Two acceptance counts contradict the detailed requirements

**Location:** `tasks.graph.json`, T002, T004 and T034; `data-model.md:100–112`; `research.md`, R16 slot table.

T002 expects eight total descriptors when enabled and T034 repeats that count. The tool table has eight `model.*` tools plus `sdk.describe`. T004's prose adds the assembly child to the simultaneous slot count, although R16 starts assembly only after the parts children end. Its acceptance asks for counts but does not pin the expected values.

**Fix:** Assert the exact public descriptor names and flag behavior rather than just a total. Document and test the peak slots: one for full reuse, two for a one-kernel build, three for a two-kernel build; assembly uses a released child slot.

Counts: high 3, medium 4, low 1.