<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->

# Plan critique: FreeCAD runtime

**Verdict: Block implementation handoff until the first provider can negotiate, qualification can gate the shipped version, and the runtime-report handoff has owners.**

Reviewed the spec, plan, research, data model, quickstart and checklist against the neighbouring specs and the provider runtime on `origin/main` (`6ff769d77`). The detached branch matches that ref in the provider runtime subtree. The plan correctly keeps FreeCAD out of core imports, reuses the provider boundary, and leaves hook-specific CAD work to its owning specs. The findings below concern the plan and its acceptance, not defects observed in a running FreeCAD implementation.

## Product lens

### C1 (high): The first provider cannot advertise the planned capabilities

**Where:** `spec.md`, FR-026, FR-032 and FR-036; `plan.md`, F5 to F6 and Project Structure.

F5 ships a `cad-app` provider with no CAD hook bodies; the only planned executable hook, `cli/run`, arrives in F6. Both the manifest and `InitializeResult` require at least one hook, and the host checks that the kinds in the reply equal the manifest's kinds (`contracts/provider/manifest.tsp:43-48`, `contracts/provider/protocol.tsp:137-149`, `providers/negotiation.py:115-128`). Merely adding a manifest `cli` entry does not register a protocol hook. A `cli` hook alone does not substantiate a `cad-app` declaration.

**Fix:** Make the first runnable release a probe-only provider with a matching manifest and registered `cli/run`, or land the first real CAD hook with the provider. Use a test-only CAD hook for runner acceptance if real hooks remain out of scope. Do not advertise unimplemented production hooks. Prove the shipped manifest negotiates through spec 010's host.

### C2 (high): The candidate cannot be qualified before it is supported

**Where:** `spec.md`, User Story 6 and FR-001 to FR-003, FR-014, FR-039, FR-049; `plan.md`, F1 and F7; `data-model.md`, Supported-version list.

The story requires adding a candidate, testing it, then promoting it. The list has no candidate status, the managed download takes only supported offers, and the CI matrix is specified only for supported entries. Conversely, F1 puts 1.1.4 on the shipped list as supported before F7 exists. Neither path establishes a pass before support is shipped.

**Fix:** Define a CI-only candidate input or status that is never offered by setup or accepted by normal lookup. Let the harness install that exact pinned archive without taking the normal setup offer path. Qualify it through the real launch and environment path, then require a pass on the promotion tree as well. Make the first release carrying 1.1.4 meet the same gate.

### C3 (high): The workflow does not qualify the tree that merges or ships

**Where:** `research.md`, R10; `spec.md`, SC-007; `quickstart.md`, §7.

R10 requires same-run evidence but gives a green required check for an irrelevant PR and defines qualification triggers only for PRs, main pushes and the nightly. This repository tests the merge-queue tree on `merge_group` and the candidate tag's tree by `workflow_call` (`.github/workflows/ci.yml:8-25`). A main push or nightly happens after merge; neither is a pre-release assertion about the tagged candidate. The quickstart further reduces the gate to a list change and an archive SHA match.

**Fix:** Give merge groups the required check and qualify relevant changes on the actual tested tree. Make candidate/release verification require the full FR-049 matrix for the candidate commit, not a path-based skip. Define the CI source digest over `inputs.toml` explicitly: spec 010 R14's provider `codeDigest` hashes provider code roots and an environment-key trailer, not this workflow's source set. Reuse the encoding if useful, but do not substitute the provider's digest for the CI digest.

### C4 (medium): The probe cannot obtain all its facts through the specified seam

**Where:** `spec.md`, FR-010, FR-037, FR-052 and A-5; `plan.md`, X1; `research.md`, R9.

The locator hands over an executable and status; the probe must also report where the selection came from. The current `FreeCADInterpreter` carries only a path, and FR-052 adds status, not origin (`providers/environments/freecad.py:20-38`). A subprocess cannot infer whether the same path was found via `FREECADCMD`, PATH or a managed install. A-5 also names `doctor` and `mcp` for the opt-in, but does not specify how a user reaches the unlisted probe case.

**Fix:** Have the host carry the lookup facts into the probe's public response or pass them through a defined host-to-provider input. Do not repeat lookup inside the provider. Specify whether and how the probe accepts `--allow-unsupported`, and test the mounted command's envelope and exit status for supported, deprecated, unlisted, refused and absent selections.

## Engineering lens

### C5 (high): The provenance schema landed; the runtime report still has no route

**Where:** `plan.md`, Contracts, F5 and X5; `research.md`, R13; `spec.md`, FR-033, FR-050 and FR-053.

`contracts/common/runtime.tsp:28-37` and `contracts/tool/provenance.tsp:86` already define the shared shape and its destination. `InitializeResult` does not carry it, negotiation retains only `codeDigest`, and middleware's `RegisteredProvider` and `_provider_wire` do not carry it (`contracts/provider/protocol.tsp:137-159`, `providers/negotiation.py:149-160`, `middleware/provenance.py:49-73,166-181`). Sending an extra field before the protocol change is not a usable bridge: the stock provider builds and checks the generated reply, and spec 010 FR-009 drops unknown receiver fields.

**Fix:** Keep the report in-process until the additive protocol field exists. Extend the stock provider runtime and spec 010's per-call provider-use port, then extend spec 011's existing stamp step. Do not add a parallel stamp builder. Test the same inputs and provider code with only an addon commit changed, as well as only a FreeCAD version changed; equal reports must still give equal stamps.

### C6 (medium): The FreeCAD builder seam is described as if it already existed

**Where:** `spec.md`, Current state, FR-022 to FR-025 and A-1; `plan.md`, F4 and X2; `research.md`, R6 to R7.

The host has a FreeCAD locator stub and refuses non-system launches pending `bhn-5lyd` (`providers/host.py:151-176`). It does have a generic builder with bounded tool execution, pinned HTTPS streaming, a per-key staging and publication lifecycle, and a canonical key that includes pinned-file **names** as well as hashes (`providers/environments/builder.py:5-38`, `downloads.py:5-27`, `key.py:115-140`). F4 describes its own lock/fetch/build pieces and omits the pinned-file names from its stated key. Renaming a pinned file without changing its bytes can change where the provider finds it while leaving that key unchanged.

**Fix:** Specify the extension point: spec 010 owns the verified lock bytes, build deadline and cancel signal, cache key lifecycle and ready marker; F4 supplies the FreeCAD-specific ABI, install and addon steps. Reuse the streaming fetch and canonical key components, including pin names, instead of building a second lifecycle. Test a pin rename with equal bytes.

### C7 (medium): FreeCAD packaging stops short of the shared release rule

**Where:** `plan.md`, Project Structure and F5; `spec.md`, FR-026 and FR-046; spec 016 `plan.md`, decision D1.

Spec 016 D1 already covers both provider families: the manifest pins the exact release version, while development and CI use a wheel built from the workspace. Spec 015 lists the package and lock but does not say how the provider's own wheel reaches FreeCAD's environment before first publication. A manifest under `providers/freecad` also does not reach spec 010's built-in scan, which reads package data under `benchhand_core.providers.builtin` (`providers/discovery.py:279-283,451-465`). T012 correctly rejects the plan's `providers/*` glob, which would pull the separate `sheet-flatmat` project into the root workspace.

**Fix:** Apply D1 to FreeCAD explicitly. Name one manifest source and how it is packaged for inert discovery, pin the released distribution at the matching version, and feed the development wheel through the same builder path. Add `providers/freecad` explicitly. Verify discovery and launch from installed wheels, not just from the checkout. Reuse spec 016's packaging convention, not its kernel implementation: STEP remains the later hook boundary (016 A-3).

### C8 (medium): The ABI requirement does not say which wheel tags are compatible

**Where:** `spec.md`, FR-046; `research.md`, R6 and D1; `data-model.md`, Provider lock; task T008.

T008 compares each wheel's ABI tag to `cp311`, but FR-022 also installs pure-Python packages. Universal wheels and compatible stable-ABI wheels need not have that literal tag. A requirements lock with package hashes is also not necessarily a list of wheel filenames. The one `cp312` mismatch case cannot distinguish a correct compatibility check from literal equality.

**Fix:** Define what ABI data comes from the selected FreeCAD and what the lock records, and let the wheel installer select compatible wheel tags from pinned distributions. Test a valid mixed lock containing a universal wheel, an incompatible compiled-only lock, and platform-specific wheel selection.

### C9 (medium): The job deadline has no source on the provider side

**Where:** `spec.md`, FR-027 and FR-031; `data-model.md`, FreeCAD job; `research.md`, R8.

The job document requires a deadline, but `HookParamsBase` carries only `projectRoot`, `outDir` and hook input (`contracts/provider/protocol.tsp:218-224`). Spec 010 FR-019 starts its host deadline before admission, and FR-020 to FR-021 distinguish host timeout from provider cancellation after cleanup. Starting a fresh full timeout inside the provider does not implement that contract.

**Fix:** Name the existing signal or the agreed handoff for a remaining deadline. Define which outcome the provider sends after cleanup and which the host synthesizes. Test a request that spent time waiting for admission and another cancelled with a sibling still running.

### C10 (low): Lookup policy still leaves fixture-dependent choices

**Where:** `spec.md`, FR-004 to FR-006, FR-009 and FR-042; `data-model.md`, Lookup; `research.md`, R5 and R11.

The policy does not name the searched bundle and user AppImage paths, whether an explicit unreadable override is usable with the opt-in, or which candidate is attempted when several are unsupported. FR-004's “exactly three” also reads as an asset-coverage requirement, while R5 permits missing platform assets. `bhn-ro6f` already tracks the explicit unlisted override wording.

**Fix:** State the concrete locations and tie-breaking rule, clarify that the three names are the supported platform set rather than mandatory assets on every entry, and fold the `bhn-ro6f` clarification into the normative lookup table. Test the no-download manual fix and the override exceptions without fallback.

**Counts: high 4 · medium 5 · low 1.**
