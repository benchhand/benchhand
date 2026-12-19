<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->

---
document_type: security-review
review_type: plan
codebase_analyzed: benchhand-next
reviewed_revision: 4eab4a7ca
total_findings: 7
overall_risk: HIGH
critical_count: 0
high_count: 5
medium_count: 2
low_count: 0
informational_count: 0
---

# Plan resilience review: MCP server

**Verdict: BLOCK. Resolve the transport, authority and lifecycle gaps before implementation.** ADR-0026 limits this review to honest mistakes, bad inputs, crashes and ordinary concurrent edits. A loopback client with the token deliberately shares one project session. Flow approval and a host’s sandbox hint are workflow signals, not authentication or sandbox enforcement. No vulnerability scores are assigned. References to spec artifacts below are relative to `specs/014-mcp-server/`.

## Design gaps and missing controls

### S1 (high): The provider authority handoff is unspecified at binding and warm-up

FR-003 requires warm-up, and FR-026/FR-040 allow the server to bind a project and load its settings after startup. The session model swaps a binding and a budget but does not name how the provider host receives the correct config snapshot. `ProviderHost` takes both a `LoadedConfig` and a project root when constructed (`packages/benchhand-core/src/benchhand_core/providers/host.py:55-83`). A host created before binding could use stale selection; a new server-specific merge could confuse a project manifest recommendation with authority to run it.

**Fix:** Use the 009 loader and 010 host to resolve authority from installed plugins and the user’s `providers.manifests`; let the project narrow it with `providers.select` (ADR-0026 decision 6.1; 010 FR-074). Warm only the runnable selection for the bound configuration. Verify that a project-only manifest or an unselected provider triggers no install, build, warm-up or spawn. Keep `admin` refusals in 011 dispatch, including for debug and forwarded calls; retain the genuine stage check for gated tools. If a policy contribution is added later, use 010 FR-072’s contained regular-file read without starting the provider. Add no provider trust store, hash pin or sandbox.

### S2 (high): The project and schema entry points need explicit containment

Research R8 resolves a folder and checks for a product file, but does not say how the product marker is checked after links are resolved or what happens for a non-regular marker. R9 maps resource URIs to schema filenames; FR-048 authorizes only installed, published schemas. Neither route should turn a client identifier into a general file read. FR-018’s `provider` named root is also not assigned an owner; the existing CLI leaves it unset pending that decision (`packages/benchhand/src/benchhand/cli/edge.py:398-402`).

**Fix:** Treat `--project`, valid local `file:` roots and `project.open` as ways to select a canonical directory, not ways to set named roots. Use spec 003’s layout, require a contained regular marker, and refuse malformed candidates and special files without reading them. Use exact lookups in a packaged schema inventory and explicit resource-to-tool mappings; never fetch schema IDs or turn a pointer into a file path. Only the edge or provider host may supply the named roots. Cover a symlinked project directory that still resolves correctly, a marker that resolves outside it, a FIFO marker, and invalid resource identifiers.

### S3 (high): The request cap does not bound server memory or read time

R2 and R7 apply a byte limit to each line or body. R4 admits or queues calls after transport handling, and FR-039 caps calls by count. Those rules can still retain about 2 GiB of raw request data at defaults if 8 active and 64 queued calls each retain a full 2 MiB frame? At those defaults the raw total is **144 MiB**; at the stated ceilings it is **34 GiB**, before parser and SDK copies. Neither rule bounds concurrent HTTP body reads before admission. R2 also discards an oversized stdio line until newline with no discard-time limit.

**Fix:** Bound aggregate retained request bytes, concurrent HTTP reads and framing waits, including requests pending roots discovery and non-tool requests. Use a fixed recovery allowance for oversized stdio lines: resume at the next complete frame if it arrives within the allowance; otherwise end the broken transport cleanly. Test concurrent near-limit bodies, a partial body that stops arriving, and an oversized line with and without a timely newline.

### S4 (high): The raw-argument handoff needs ownership and cleanup rules

R2 keeps argument slices by connection and request ID; R7 applies the same handoff to concurrent HTTP. The plan covers repeated JSON members, but does not define who owns a retained slice when IDs repeat, or who frees it when validation, cancellation or disconnection prevents the handler from taking it. A later frame must not make an earlier call validate or audit the wrong arguments. The placeholder also has to be applied before the SDK materializes or validates the raw argument value, not after.

**Fix:** Carry the exact slice with its server-owned request context, or reject overlapping IDs within the relevant logical session and remove retained state on every terminal path. Keep the outer scan bounded and pass the placeholder to the SDK without parsing arguments a second time. Specify which malformed outer frames get protocol errors and which delimited argument values reach 011’s parser. Test overlapping IDs, cancellation before dispatch, and a rejected frame followed by a valid one.

### S5 (medium): Credential exclusions are stated but not assigned to every server sink

FR-005 and FR-042 prohibit leaking the bearer token. R6 removes SDK telemetry and R7 avoids echoing refused headers, but the exception path, HTTP access/debug logs, and the handoff to a tool’s findings or envelope have no explicit credential rule. A client or SDK error string is not an acceptable diagnostic if it contains headers or request data. Conversely, 008 FR-035/FR-051 and ADR-0026 permit bounded, quoted ordinary input and provider text; they do not call for secret scanning.

**Fix:** Treat the bearer token as transport-only: keep it out of tool contexts, envelopes, provider environments, audit, telemetry and logs. Use fixed codes and server-owned fields for transport failures; disable request-target/header logging where it can record credentials, and document that the token is never put in a URL. Specify how native clients with no `Origin` are handled and retain exact expected-origin checks when it is present. Test the actual generated token’s absence from server sinks on successful and failed requests, including a handler fault. Do not reinstate FR-047’s generic filter.

### S6 (high): The server-exit deadline is not the child-exit deadline

FR-006 and SC-005 require exit by one deadline and no session processes remaining after it. R11 can call `os._exit` before a queued close, blocked provider close or second-signal cleanup finishes; it relies on owner-loss supervision for the rest. The current provider-mode supervisor explicitly sends TERM on owner loss and waits its grace before KILL (`packages/benchhand-core/src/benchhand_core/jobs/supervisor.py:40-48,68`). That bounds cleanup but gives no evidence of zero children at the parent’s exit instant. Quickstart scenario 6’s check 15 seconds **after exit** cannot prove SC-005’s stronger claim. R11 also says to flush stderr before forced exit without a wait bound.

**Fix:** Define the normal-stop and forced-stop guarantees separately. Start child cleanup early enough to fit the normal deadline. When the parent must exit first, specify and test the separate bounded supervisor cleanup interval, or initiate the existing owned-group forced stop early enough to satisfy a single deadline. Revoke HTTP intake on the first signal, make token unlink an early cleanup action, and do not block forced exit on a log flush. Test a provider that ignores TERM and the second-signal path with separate parent and process-group deadlines.

### S7 (medium): Per-client hints and process-owned state are mixed

FR-008 makes modern HTTP profiles request-local and legacy profiles logical-session-local. The data model still stores `read_only` process-wide and gives legacy profiles no expiry or removal rule (`data-model.md:83-96,114-124`). R8 does not say which HTTP client settles the shared root-discovery state when clients connect concurrently. A normal reconnect can leave stale profile entries, and one client can see another client’s sandbox hint.

**Fix:** Keep sandbox hints on the requesting profile; report them without using them to authorize or refuse writes. Remove or bound legacy profiles on SDK session termination/expiry, not on TCP disconnect. Specify one atomic winner for initial project binding and keep the winner thereafter. Test two clients with different roots and sandbox hints, then reconnect and confirm that the project, jobs and valid retrieve handles remain shared but client hints do not.

## Controls to keep

- Stdio by default; explicit loopback-only HTTP, bearer authentication and Host/Origin checks before MCP handling (FR-001, FR-041 and FR-042; ADR-0010).
- One 011 registry and chain for tools and resource/prompt baselines. Keep admin dispatch refusals, audit allowlists and bounded results in their existing owners (014 FR-013, FR-017, FR-031; 011 FR-064 and FR-066; 008 FR-037 to FR-040).
- Reuse supervised process groups and the existing provider/environment shutdown. Do not reintroduce permission audits, tamper proofs or credential scanners (ADR-0026 decisions 2-3).

**Counts: high 5, medium 2, low 0.**
