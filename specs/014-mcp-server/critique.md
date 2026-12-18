<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->

# Plan critique: MCP server

**Verdict: BLOCK — revise before implementation.** The spec has the right architecture: one descriptor-driven registry, one call chain, and plain tools that work without resources or prompts. The plan does not yet specify how the shipped server will use the existing configuration and stage-policy seams, or how it will keep unbuilt tools out of the Phase 3 surface.

Reviewed spec 014’s spec, plan, research, data model, quickstart, task graph and live task snapshot against `origin/main` at `4eab4a7ca`. References to `spec.md`, `plan.md`, `research.md`, `data-model.md` and `quickstart.md` below are relative to `specs/014-mcp-server/`.

## Product lens

### C3 (high): The Phase 3 tool list can contain an unbuilt Phase 4 tool

FR-011 lists the exact `mcp` view, but the registry filters by placeholder, flag and access, not phase (`packages/benchhand-core/src/benchhand_core/middleware/registry.py:116–156`). `provider.cli` is a Phase 4 `read` descriptor with no flag, and its current `_not_built` body is not a hidden placeholder (`contracts/provider/cli.tsp:21–36`; `packages/benchhand-core/src/benchhand_core/tools/wiring.py:39–66,128`). The plan solves this for `jobs.start`, but B5c and ruling D2 still say its descriptor ships with the real body. The flagged descriptor and the default-off flag have already shipped (`contracts/jobs/tools.tsp:24–32`; `packages/benchhand/src/benchhand/flags.yaml:19–22`).

**Fix:** Keep FR-011’s single registry view. Have spec 010 hide its unready tool at the registry seam, not in a second MCP allowlist; verify it is neither listed nor callable in Phase 3. Update D2 to describe replacing the existing flagged stub, not adding the descriptor for the first time.

### C5 (medium): A named-stage guide can be mistaken for live advice

Spec 008’s `flow.guide` gets open gates and next actions from the actual flow state (008 FR-014 and FR-017). FR-032 and plan ruling D1 add an arbitrary `stage` argument but do not say what happens to those live fields when the requested stage is not current. Comparing a resource with the new tool result only proves the two surfaces repeat the same answer; it does not prove that the advice is valid.

**Fix:** Have spec 008 define the non-current-stage response as reference guidance, explicitly distinguish it from the current stage, and omit live gate or transition advice for the requested stage. Test that a project at one stage cannot be told a gate is open at another. Keep the content and policy logic out of the MCP edge.

### C6 (medium): Resource and prompt parity has no defined comparison

FR-030 to FR-033 and SC-009 require the same content as the baseline tool; the plan’s Constitution Check says the same **payload**. Independently invoked chain calls can have different provenance and audit metadata. A payload-only projection also loses the reason or next action on a refusal or bounded fallback. The record-resource row in `data-model.md:165–175` names `record.read` but gives no URI inventory or argument mapping.

**Fix:** Define the shared projection for success, refusal and truncation, excluding only explicitly call-specific metadata from the comparison. Specify each record URI and its mapping to the owning spec’s `record.read` input once that contract lands. Test equality of the defined content and the separate presence of audit/provenance on each invocation.

## Engineering lens

### C1 (high): The plan rebuilds a binding seam that already exists

B1, M3, research R3 and Quickstart scenario 1 still prescribe `bound_registry()` and a new `tools/bindings.py`. The checked-in task graph has already rejected that duplication in T003. On this checkout, `build_chain()` binds `wiring.BODIES` inside the gate and returns the registry and chain; spec 009’s edge already uses it and supplies configured slots and state-directory handling (`packages/benchhand-core/src/benchhand_core/middleware/build.py:63–79`; `packages/benchhand/src/benchhand/cli/edge.py:366–450`). FR-019’s wording still sounds like a second debug entry that the server must own.

**Fix:** Update the plan, research, data model and quickstart to use `build_chain`, `RunInputs` and the existing CLI edge. Make spec 009 the owner of the one-shot debug entry and compare it with the real MCP entry in the parity test. Do not have the server import tool factories or implement a second configuration/error-mapping path.

### C2 (high): Late binding can compare a different limit from the one the chain enforces

FR-040 requires plain precedence and says a bad project value is ignored for that limit. R12 adds two startup clamps, the data model says a malformed value can leave the entire startup budget unchanged, and plan M9 points at a default rather than the chain’s installed `ArgumentBounds`. Spec 009 FR-072 to FR-074 put `--limit` above the project for the life of the command and require a command reading a refused setting to refuse. The existing edge supplies resolved limits to the chain, which captures its slots at construction (`packages/benchhand/src/benchhand/cli/edge.py:417–432`; `packages/benchhand-core/src/benchhand_core/middleware/chain.py:188–191`). A late project can also supply configuration that existing factories capture, such as the record YAML bound (`packages/benchhand-core/src/benchhand_core/tools/wiring.py:69–81`).

**Fix:** Agree with 009 and 011 on one contract for late binding. State which settings are startup-only, preserve CLI overrides, distinguish loader refusal from the server’s cross-limit check, and publish one consistent project/configuration/budget snapshot at admission. Test a non-default enforced chain bound, CLI versus late-project precedence, one invalid alongside one valid project setting, and calls on either side of the bind.

### C4 (high): The plan does not wire the production stage check

FR-013 and B2 say to build the chain, but the default `ChainSlots.stage_check` refuses every `seal`, `freeze` or `release` call. The existing policy module marks the missing flow-engine wiring as `STUB(bhn-ibwg)`; `version.seal` is a `seal` descriptor (`packages/benchhand-core/src/benchhand_core/middleware/chain.py:99`; `packages/benchhand-core/src/benchhand_core/middleware/policy.py:61–80`; `contracts/version/seal.tsp:21–25`). A correctly shaped refusal can satisfy FR-044 without a working stage check. SC-010’s `flow.transition` does not exercise the seam because transition enforces its own rules (011 FR-017).

**Fix:** Name the spec 001/011 stage-check producer and connect its existing slot in B2/B7. Keep the default refusal for an unavailable check; do not add rules at the MCP edge. Demonstrate over MCP that the same seal tool refuses out of stage without running its body and reaches its operation at the permitted stage.

### C7 (medium): The wire-equality requirements measure the wrong representation

SC-002 asks for byte-equal schemas, but the registry exposes parsed schema objects, not the original file formatting (`packages/benchhand-core/src/benchhand_core/middleware/registry.py:158–162,266–282`). FR-023’s “at most about twice” is not a wire-size limit: embedding the compact JSON in a JSON string adds escaping and protocol overhead. FR-024 forbids reserializing the envelope while research R5 requires rendering a text copy.

**Fix:** Compare parsed schema objects for exact structural equality, or name a canonical byte representation for both sides. Freeze the chain’s final envelope value; permit transport serialization of it and its one text copy without modifying the value. Treat the 008 bound as an envelope bound, not a wire guarantee. Test the same envelope in both representations with Unicode and escaped characters.

### C8 (medium): Warm-up has a timing requirement but no owned integration

FR-003 requires initialization and provider-independent calls not to wait for warm-up. SC-004 also says initialization always precedes warm-up completion, which a no-work or already-warm run cannot demonstrate. B2 names no spec 010 warm-up handoff, even though 010 FR-036 owns the background warmer and its state. The design plan puts the provider runtime in Phase 4 (`docs/design-plan.md:571–584`).

**Fix:** Specify when Phase 3 starts an available spec 010 warmer and when there is intentionally none. Reuse that service rather than introducing another scheduler. Hold a synthetic warm-up open in a test and require both `initialize` and a provider-independent call to finish before releasing it. Measure the warm-cache startup target separately.

### C9 (medium): Conformance can pass without demonstrating a working tool

FR-044 and SC-001 require validating envelopes, audit entries and stamps, but do not specify the expected outcome for each valid call. A stub returning a valid `tool.not_built` error can satisfy that test. A valid input schema is also not a prepared project: sealing and assessing evidence need different record states. Conversely, requiring a stamp under all fault conditions contradicts 008 FR-045 and requiring an audit entry under all faults contradicts 011 FR-068.

**Fix:** Define an expected Phase 3 tool inventory and a suitable fixture state and outcome for each positive case; isolate calls that change the record. For generated invalid cases assert the intended validation finding and no body effect. Require audit and provenance in healthy conformance fixtures and test their named failure outcomes separately.

### C10 (low): An unbound `project.open` result is underspecified

FR-027 says the payload names its source; `data-model.md:19–23` says `root` is absent when unbound but gives `source` only four binding values. FR-026’s ordered fallbacks also need to say explicitly that multiple eligible roots with no working-directory match leave the session unbound, as the edge case already says (`spec.md:189,253–260`).

**Fix:** Make both `root` and `source` absent when unbound, define the no-argument outcome, and test it with multiple roots and an otherwise eligible working directory that is not among them.

**Counts: high 4, medium 5, low 1.**

