# benchhand provider protocol v1

Status: contract for benchhand 1.0. Decisions: [ADR-0013](../adr/0013-provider-protocol.md), [ADR-0017](../adr/0017-contracts.md). Schema: [`protocol.schema.json`](../../packages/benchhand-contracts/src/benchhand_contracts/schemas/provider/protocol.schema.json), generated from [`contracts/provider/protocol.tsp`](../../contracts/provider/protocol.tsp). The schema is the source of truth for every message shape. The rules below cover what a schema can't express: ordering, timing and process handling.

This protocol is modelled on the slopvac 3.0 plugin protocol (`slopvac/docs/contract/plugin-protocol.md`). Where this document doesn't say otherwise, slopvac's framing rules apply. It adds progress and artifact messages for long CAD jobs and resident providers, and it drops slopvac's trust step, because benchhand isn't a security boundary ([ADR-0003](../adr/0003-gates-guide.md)).

"Must" binds the party named in the sentence. The **host** is the benchhand MCP server process, and the **provider** is the subprocess.

## 1. Transport

A provider is a separate program. The host starts it as a subprocess and speaks JSON-RPC 2.0 to it over the provider's stdin and stdout. The protocol follows JSON-RPC 2.0, except that a request whose id is not above the connection's highest id so far gets an error with a null id (§8).

- **Framing.** As in the Language Server Protocol, each message is `Content-Length: <n>\r\n\r\n<body>`. The body is one JSON object in UTF-8 without a BOM.
  - `Content-Length` is required and must not be repeated. A reader ignores every other header.
  - A header line has at most 1024 bytes, and a header block at most 8 lines.
  - A top-level array (a JSON-RPC batch) is invalid.
- **Standard output** carries frames and nothing else. Any other byte there is a framing error, which is fatal: the host has the provider's supervisor kill the provider's process group, and fails its pending requests with `provider-protocol-violation`.
- **Standard error** is a human log. The host reads it continuously, keeps the last 64 KiB, and shows the last 4 KiB when the provider fails. Structured logs go through `$/log` (section 5); the host treats stderr as opaque text.

| Limit | Default | Rule |
|---|---|---|
| `maxMessageBytes` | 16 MiB | The host proposes it in `initialize`. The provider may lower it but not raise it. The lower value binds both directions. Before `initialize` completes, 1 MiB applies. |
| JSON nesting depth | 64 | Deeper values are a framing error. |
| Duplicate object keys | none | A framing error. |
| Integers | ±(2^53−1) | Values outside this range are invalid. |

Geometry, images, STEP files and meshes travel as files, and messages carry their paths (section 6). The `maxMessageBytes` check rejects a message that inlines them.

## 2. Lifecycle

```text
host                                   provider
 |-- spawn ------------------------------->|
 |-- initialize (request) ---------------->|
 |<-- initialize (result) -----------------|
 |-- initialized (notification) ---------->|
 |-- hook requests  <-->  responses ------>|
 |<-- $/progress, $/log (notifications) ---|
 |-- shutdown (request) ------------------>|
 |<-- shutdown (null) ---------------------|
 |-- exit (notification) ----------------->|
```

1. **Spawn.** The host reads the provider manifest (section 7), resolves the provider's environment, and starts the provider through a supervisor with an allowlisted environment. The supervisor puts the provider in a process group of its own, held by an anchor, and owns that group's cleanup. When the server exits, the supervisor sends TERM, then KILL after a grace period, and reaps; when the host kills the provider, the supervisor sends KILL at once and reaps. The anchor kills the group if the supervisor dies (spec 010 FR-024, FR-025, research R3). The working directory is the project root.
2. **Initialize.** The first message must be `initialize`. Any other request gets `not-initialized`. The reply fixes the protocol version, the hooks, the features and the limits (section 3).
3. **Initialized.** The host then sends the `initialized` notification. The provider must not send notifications before receiving it.
4. **Work.** The host sends hook requests. The provider answers them and may send `$/progress` and `$/log` notifications about requests in flight.
5. **Shutdown.** The host sends `shutdown`. The provider finishes or abandons its work and answers `null`. The host then sends `exit`, and the provider exits with status 0.
6. **End of input.** A provider whose stdin closes behaves as if it got `exit`, and exits at once.
7. **Kill.** If the provider hasn't exited 2 s after `exit`, the host has the supervisor kill the provider's whole process group, so the provider's children (FreeCAD, Chromium, solvers) die too. The host signals only the supervisor.

**Residency.** A provider declared `resident = true` (section 7) stays up for the host's whole session, for example a viewer or renderer that keeps a warm Chromium, or a kernel that keeps OCP imported. Any other provider may be started for one job and shut down afterwards. No provider's process group outlives the host: the host runs shutdown on a clean exit. When the host ends any other way, each provider's supervisor kills that provider's group, and the anchor kills it if the supervisor itself dies.

A provider that crashes fails its pending requests with `provider-exited`. The host may restart a resident provider at most once per session; a second crash marks it unavailable, and its hooks then report UNKNOWN coverage.

**Kernel workers** ([ADR-0028](../adr/0028-resident-kernels-fork-a-worker-per-job.md)). A kernel provider declares `resident = true` only once list item 30 (the fast edit loop) has landed as a whole (spec 016 FR-052). Bead `bhn-6t0` implements residency, but its landing alone isn't enough. From then on a `kernel` provider is resident. It imports OCP once and runs no job in that process. For each warm job it forks a job worker before any boolean runs, and the job worker runs that one job. A cold job runs in a freshly started process instead. Job workers stay in the provider's process group (spec 010 FR-024, FR-028). The part workers of spec 016's build pool are a separate layer, unchanged: each is a fresh interpreter under a guard that leads a process group of its own, reused after a reset and killed with its group on a discard, a crash or a cancel. The guard also kills the group when the pool's pipe closes (spec 016 FR-066 to FR-068).

- **Cleanup.** The supervisor that starts the provider holds its process group with an anchor, and the supervisor and anchor clean up that group, as in step 1. The host signals only the supervisor (spec 010 FR-024, FR-025, research R3). The group may still hold job workers after the provider's leader has exited, so any restart waits until the supervisor has cleaned up the old group. Signalling a job worker's pid doesn't kill its descendants. Ending one job's descendants while the provider is up is bhn-6t0's work.
- **A job-worker crash is not a provider crash.** A job worker that exits, or dies on a signal, without sending its reply doesn't count against the restart above, and the provider stays up. A bounded error reply is no crash: a part value over 512 KiB becomes that part's error, a reply over the negotiated limit becomes `message-too-large` for the same id, and a dead part worker fails its part with `kernel.worker_died` while its siblings run on a replacement. Only the death of the resident provider process is a provider crash. It fails every pending request, with `provider-exited`, or with `provider-protocol-violation` when the exit cuts a frame short, and none of them is replayed. For a cancel or a deadline, see section 8.
- **Retry.** A job-worker crash follows the owner's ruling of 2026-12-14: "retry once, in a fresh cold process, only when all of these hold: the hook declares idempotent, at least half the deadline remains, and the crash didn't already happen on a cold run." A resident provider crash isn't a job-worker crash, and it replays no pending request. A dead part worker isn't retried. A hook declares idempotent with `idempotent = true` in its `HookDecl`, in the manifest and in the `initialize` reply (schema 2.41.0). The host takes a hook as idempotent only when both declare it, so a hook that either leaves out is never replayed. The terminal error code of a crashed job that isn't retried, and who runs the retry, are separate choices, not yet decided (ADR-0028, Proposed).
- **Warm or cold.** Every kernel hook result says whether its job ran warm, in the hook-level field `warm: {warm, reason?}`, with `reason` required when `warm` is false. A job that can't use the warm path runs cold and reports `warm: false` with the reason. It never falls back without a report. On a platform without `fork` the reason is `no fork on the platform`, and the list of reasons stays open ([ADR-0036](../adr/0036-resident-providers.md) adds more). Schema 2.41.0 has the field, `HookResultBase.warm`, a `HookWarm`, for every hook, with a `reason` of 1 to 200 characters. The host reads a result without it as cold, so a provider that predates the field takes no warm credit. The envelope's existing top-level `warm` and `warm_reason` stay as they are, and the host fills them from both: a provider use is cold when its process started for the call or its result said it ran cold, and `warm_reason` then names that provider with the reason, such as `the kernel-build123d provider ran cold: fork probe failed`. Any other change to the envelope is bead B4's.
- **Windows.** A host that runs natively on Windows starts no provider (spec 010 FR-069). The cold path (a freshly started process, `warm: false`; per-job spawn-based pools stay a spike, owner decision Q1) applies on native Windows only once native support exists. Spec 016's per-part pool is unaffected. In a Windows container `fork` exists, and jobs use the normal fork path unless the cold path is needed or forced.

## 3. Capability negotiation

- **Versions.** `InitializeParams` carries `protocolVersion` (the highest version the host speaks) and `minProtocolVersion` (the lowest). The provider replies with the highest version in both ranges, or with `protocol-version-unsupported` and its own range. A version is a major version. Changes within a major version are additive.
- **Hooks.** The host lists the hook kinds it can call. The provider replies with each hook it implements, as `{kind, id}`. The host calls only hooks that were declared, and qualifies them in diagnostics as `<provider>:<kind>/<id>`.
- **Features.** The host lists the features it offers. The provider splits the features it wants into `required` and `optional`. A missing required feature stops the load with `required-feature-missing`. A missing optional feature is skipped silently. Names starting with `x-` are private.

  | Feature | Meaning |
  |---|---|
  | `progress` | The host accepts `$/progress` notifications. |
  | `artifacts` | Results may carry `artifacts` (section 6). |
  | `project-root` | `initialize` carries `projectRoot`. |
  | `cancel` | The host sends `$/cancelRequest`. |
  | `rich-unfold` | The host may send `cad-app/unfold` a `kTable`, `kStandard` or `check`, and reads the output's bend ids, `check` and `readback`. A provider lists it to take that input. The host sends a provider that doesn't list it only scalar-K requests without a check. It doesn't send any other unfold request, which is UNKNOWN with `sheet.provider_outdated` (design-v8.7 §6 Sheet metal, C-24). |
  | `integer-parameters` | The host may send a `kernel/build` part an integer parameter, such as part.toml's `grip_flutes = 20`, as a JSON integer (schema 2.9.0). A kernel provider lists it when its model gets that value as an `int`. The host sends a provider that doesn't list it no part with an integer parameter: such a part fails with `kernel.provider_outdated`, whose fix is to upgrade the provider, and the stage's other parts still go. An older provider would read the integer as a float, and nothing is coerced (bead bhn-ni4ib.43). |
  | `step-import` | The host may send a `kernel/build` part whose `modelFormat` is `step`, a part imported as STEP (schema 2.24.0). A kernel provider lists it when it builds such a part from its STEP file. The host sends a provider that doesn't list it no such part: the part fails with `kernel.provider_outdated`, whose fix is to upgrade the provider, and the stage's other parts still go. An older provider would drop the field it doesn't know (section 9) and take the STEP file for a model, so the field is never stripped and sent (bead bhn-jathi). |
  | `reach-engagement` | The host may send `kernel/inspect` a `tool_reach` request and reads its pass with schema 2.26.0's meaning: the operated part and its unit are obstacles past the engagement tolerance, and the envelope holds them no deeper than it within it. A kernel provider lists it when its reach has that meaning. The host sends a provider that doesn't list it no `tool_reach` request: the call fails with `kernel.provider_outdated`, whose fix is to upgrade the provider, and every reach it would have asked stays unknown. An older provider exempts the unit over the whole travel, and its pass is never credited (bead bhn-bn3w.9.21). |
  | `reach-insertion` | The host may send `kernel/inspect` a `tool_reach` request whose reaches set `unit_travels`, a part's own insertion path for `assembly.insertion_access`, and carry `fits` (schema 2.36.0). With it, the unit travels with the envelope and is no obstacle at any pose. The receiver, `receiving`, is an obstacle when the host lists it in `in_place`: it takes the engagement tolerance at the seat, and an overlap with it is intended only inside a region of `fits`. An overlap with it at the installed pose that no fit explains leaves the reach `unknown` with `reach.clearance_unbounded`, never a pass. A kernel provider lists it when its `tool_reach` reads both fields so. A provider must list `reach-engagement` too: the host sends a provider that lacks either feature no insertion request, so every `assembly.insertion_access` result is `unknown` with `insertion.not_run`, whose fix is to upgrade the provider. An older provider would drop both fields (section 9) and meet the part's own unit, so the host never sends such a reach to it (bead bhn-i1lhf). |
  | `fit-diameter` | The host checks a fit that a `kernel/inspect` `draw_sheet` sheet paints on the diameter `<feature>_diameter` it adds to a fitted feature no size dimension of the table gives, and expects that fit's `drawing.limit_source` (schema 2.30.0). It credits the fit only when the reply's annotation model has exactly one `diameter` of that feature alone, under that id, reading the painted text. A kernel provider lists it when its sheet adds that diameter. It adds the diameter only when the host offers the feature: for a host that doesn't, it refuses such a feature with `drawing.unsupported`, as a 2.29.0 provider does, because that host checks no fit on an added diameter and expects no `drawing.limit_source` for it (bead bhn-hdcaj.36; PR #1527 review r1, P0). |
  | `multi-sheet` | The host reads a `kernel/inspect` `draw_sheet` sheet of several pages, `drawing/sheet` 0.5.0's `sheets`, paints each page of one PDF and checks each page as it checks sheet 1 (schema 2.37.0). A kernel provider lists it when its `draw_sheet` honours a view's `sheet` and `multi_sheet = true`. Under a host that doesn't offer it, the provider refuses both with `drawing.unsupported`, as before. |
  | `deadline` | The host writes the seconds left on a hook request's deadline, as the request's first byte goes out, into its params' `deadlineSeconds` (schema 2.41.0). A slot wait has taken its share. A provider lists it to stop its own work at the deadline and answer before the host's kill (ADR-0036). The host sends a provider that doesn't list it no `deadlineSeconds`. |
  | `sweep-reuse` | The host may send `kernel/inspect` a `joint_sweep` request with `sweep`, the joints to sweep out of the whole joint table, and reads each swept side's `moving`, `engaged` and `envelope` (schema 2.38.0), which let it reuse a side from the result cache while nothing they leave out changes. A kernel provider lists it when its sweep honours `sweep` and gives the three fields. An older provider would drop `sweep` (section 9) and sweep every joint, so the host sends `sweep` only to a provider that lists the feature, and reuses no side of one that doesn't (bead bhn-2nzqh). |
- **Manifest agreement.** The `initialize` reply must agree with the manifest: the same kinds, no hooks the manifest doesn't list, and the same external needs. A mismatch is `provider-declaration-mismatch`, and the provider isn't used.

## 4. Hooks

Each hook is one request method named `<kind>/<hook>`. Its params and result are defined in the schema under `$defs`, as `<Kind><Hook>Params` and `<Kind><Hook>Result`.

| Kind | Methods | Purpose |
|---|---|---|
| `kernel` | `kernel/build`, `kernel/export`, `kernel/inspect` | Run `model.py` part scripts to STEP, export formats, query geometry. Schema 1.5.0 publishes their bodies (spec 016). `kernel/build` carries a `KernelBuildInput`, a `parts` or an `assemble` stage, and answers a `KernelBuildOutput`. `kernel/export` carries a `KernelExportInput` and answers a `KernelExportOutput`. `kernel/inspect` carries a `KernelInspectInput`, one of seven operations with `diff` among them, and answers a `KernelInspectOutput`. Each output names its kernel and version. It never names its pins, which the host takes from the selected environment (spec 016 FR-072). Every output path is a destination the host made under `outDir` before dispatch (FR-069). The params and results stay the shared base shapes. No provider implements the hooks yet. The build stages, the reuse rule, the child jobs, the job slots and the fixed caps are in [the kernel contract](kernel.md). |
| `cad-app` | `cad-app/drawing`, `cad-app/assembly`, `cad-app/fem`, `cad-app/unfold`, `cad-app/document-export` | CAD application jobs. `cad-app/unfold` is implemented: the sheet-flatmat provider ([`providers/flatmat`](../../providers/flatmat/README.md)) unfolds sheet metal with flatmat, not FreeCAD ([CAD-libraries](../design/cad-libraries-2026-11-27.md) D-44 as amended 2026-12-16). `cad-app/document-export` writes a build's FreeCAD document: it carries a `CadAppDocumentExportInput`, one version's scene, and answers a `CadAppDocumentExportOutput`, the document's object tree as a second FreeCAD job reads it back from the saved file, with the `sha256` of the bytes it read. The tree includes the Assembly's `Joints` group: a joint per record joint, with its type, references, frames in world coordinates and limits, and a grounded joint per occurrence that no joint moves (M4.19). The core credits the document only when its artifact has those bytes. The document is `outDir/cad/<project>.FCStd`, an artifact with role `document`, and the result sets `nondeterministic`, because FreeCAD stamps each save with a fresh Uid and time. The FreeCAD provider ([`providers/freecad`](../../providers/freecad/README.md)) serves it, through `freecadcmd` jobs (design-v8.7 §22, O26). TechDraw drawings, assembly solve and FEM preparation are planned for the FreeCAD provider in Phase 4, and no provider serves them yet. |
| `solver` | `solver/solve`, `solver/mesh`, `solver/render`, `solver/density` | Solve an analysis case, for example CalculiX static FEA. The topology handoff has two more: `solver/mesh` (`solver-calculix` meshes a design space with held, loaded and kept groups, and writes no deck and runs no solve) and `solver/density` (`topopt-scikit` takes the core's own copy of that mesh and its group map, and returns a density field, never a solid or a check result). Their request, group map and result are `SolverMeshInput`, `SolverGroupMap`, `SolverMeshOutput`, `SolverDensityInput` and `SolverDensityOutput`. A request with a group or element id that the group map doesn't hold is refused with `invalid-params`. The host checks a `solver/density` request's `input` before it sends it, and the result's `output` as it arrives, as it does for `cad-app/unfold` ([`density.py`](../../packages/benchhand-core/src/benchhand_core/providers/density.py)). The `field` lies beneath `outDir` and isn't the `mesh` or the `groupMap`, nor inside one. A result is never a `pass`, and a run with figures lists its verified `density-field` at `field`. |
| `dynamics` | `dynamics/hold` | Run a motion case of the record: hold some joints at a start pose under gravity and payloads, and measure each held joint's drift (schema 2.14.0, design-v8.8 M6.9a). It carries a `DynamicsHoldInput` and answers a `DynamicsHoldOutput`. A drift is simulated motion and never clearance evidence: no collision check reads it. |
| `collision` | `collision/check`, `collision/sweep` | Interference, clearance and motion sweeps. |
| `renderer` | `renderer/render`, `renderer/snapshot` | PBR renders and quick snapshots. |
| `viewer` | `viewer/show`, `viewer/compare`, `viewer/capture` | Interactive viewing and captures. |
| `process-check` | `process-check/check` | Manufacturing-process checks for a part and route. |
| `store` | `store/put`, `store/get`, `store/list` | Artifact storage. |
| `policy` | `policy/evaluate` | Extra policy rules ([ADR-0014](../adr/0014-flow-rules-cel.md)). |
| `cli` | `cli/run` | A provider-declared CLI subcommand ([ADR-0001](../adr/0001-mcp-only-interface.md)). |

Rules that apply to every hook:

- **Reproducible.** The same request on the same inputs gives the same result, so the host may cache results by input digest. A result that depends on something the request doesn't carry (time, randomness, the network) must say so in `nondeterministic: true`.
- **Coverage is honest.** A hook that can't assess something returns `status: "unknown"` with a reason. The conformance kit checks that a hook given an input outside its declared coverage returns `unknown`. When no provider implements a needed hook, the host reports UNKNOWN coverage itself.
- **Writes stay in the output directory.** A hook may write files only under the `outDir` the request names. The host owns the design record (`design/`); it accepts provider files only through `artifacts`.

## 5. Notifications from the provider

| Method | Params | Rule |
|---|---|---|
| `$/progress` | `{id, fraction?, message?, stage?}` | About request `id`, which must be in flight. `fraction` is 0..1 and must not decrease. The host forwards it as MCP progress, as task status, or as job-handle status. It doesn't extend any deadline. The host drops and logs a progress notification for an id that isn't in flight, or whose fraction decreases, and the request goes on. |
| `$/log` | `{level, message, data?}` | Levels are `debug`, `info`, `warning` and `error`. The host writes them to its log, and never to the MCP stream unless the client asked for logging. |

Any other notification method from the provider is dropped and logged once. In v1 only the host sends requests; the host answers a request from the provider with `invalid-request`.

## 6. Artifacts and paths

- Paths in requests are absolute. `projectRoot` and `outDir` are absolute directories.
- A result that produces files lists them in `artifacts`, each with an absolute `path` under `outDir`, a `mediaType`, a `role` (for example `step`, `glb`, `png` or `report`), `bytes` and `sha256`. The host opens each listed path as a regular file beneath `outDir`, one path part at a time, without following a link at any part, and checks the size and digest while it copies the bytes into storage that the host controls. A link, a file that isn't regular, a path outside `outDir`, or a size or digest that differs is `provider-output-invalid`.
- The host hands on the verified copy, never the provider's path, and the server is the only writer of the record.

## 7. Provider manifest

Each provider ships a `benchhand-provider.toml`, validated against the published schema `https://benchhand.dev/contracts/provider/manifest.schema.json`. The host reads the manifest before spawning anything, and `benchhand doctor` checks it without starting the provider.

```toml
name = "kernel-build123d"
version = "1.0.0"
protocol = { min = 1, max = 1 }
kinds = ["kernel"]
hooks = [{ kind = "kernel", id = "build" }, { kind = "kernel", id = "export" }, { kind = "kernel", id = "inspect", idempotent = true }]
resident = true                   # once list item 30 lands: the kernel stays up and forks a worker per warm job (section 2)
command = ["python", "-m", "benchhand_kernel"]

[environment]
kind = "uv"                       # "uv" | "freecad" | "system"
requires-python = ">=3.12,<3.13"
dependencies = ["build123d==0.13.0", "cadquery-ocp-novtk==8.0.1.1.0", "bd_warehouse==0.4.0", "benchhand-provider"]

[needs]
freecad = false
chromium = false
network = false

[[cli]]                           # optional: mounted as `benchhand kernel-build123d <name>`
name = "probe"
summary = "Check the build123d environment."
```

- `environment.kind = "uv"`: the host builds a uv environment from the manifest's lock when it names one, and otherwise from `requires-python` and `dependencies`. `requires-python` is a PEP 440 version specifier such as `>=3.12,<3.14`. The host refuses a bare version such as `3.12` when it reads the manifest, and refuses to build for a range that no CPython of 3.12 to 3.14 meets. The environment key covers every build input: the interpreter's exact version, the platform tag, the resolved dependency set (each distribution's name, version, wheel sha256 and source) and each pinned file's name and sha256. Providers with equal keys share one environment.
- `environment.kind = "freecad"`: the provider runs under FreeCAD's own Python (`freecadcmd`) from a supported version ([ADR-0005](../adr/0005-freecad-supported-versions.md)). Pinned addons (`addons: [{url, commit}]`) join this environment, and so does a hashed lock of pure-Python dependencies (`environment.lock`, below): manifest schema 1.1.0 has them ([CAD-libraries decision D-45](../design/cad-libraries-2026-11-27.md)).
- `environment.lock` (`uv` and `freecad`, optional) is `{path, sha256}`: a lock file of the resolved dependency set, with `path` relative to the provider package root. The environment builder checks the file's bytes against `sha256` before it installs, so a rebuild installs the same versions.
- `environment.files` (`uv` and `freecad`, optional) lists the upstream files the provider needs, each as `{name, url, sha256}`. `name` is one path segment, unique in the list. `url` is an https URL. The environment builder downloads each file into the environment's files folder and keeps it only when the sha256 of its bytes matches. A failed download or a mismatch fails the build with `provider-environment-failed`, and the file isn't used. benchhand never rehosts these files.
- `cli[].access` is `read` or `admin`, and an absent `access` is `read`. `read` runs diagnostics. `admin` administers the provider's own environment. Neither writes the design record.
- The host starts each provider as its own process, so CadQuery (OCP 7.9) and build123d (OCP 8.0) run in separate interpreters.

## 8. Requests in flight, cancellation and timeouts

- **Ids.** Request ids are integers counting up from 1, never reused on a connection. A response to an unknown id is ignored and logged. A request whose id is not above the connection's highest id so far is refused with an error response whose `id` is null; this is the one exception to JSON-RPC 2.0's rule of echoing a detectable id. The host logs that response and ignores it, so the original request's own reply still settles that request.
- **Concurrency.** The provider states `maxInFlight` in its reply, at most 16; a larger value is a protocol violation, not a value to cap (spec 010 FR-010). The host keeps at most that many requests pending. Each request of a resident kernel runs in one job worker (section 2), so the job workers map one-to-one to requests. The part workers a request runs don't count against `maxInFlight`: spec 016 FR-067 bounds them across the server.
- **Cancellation.** The host sends `$/cancelRequest {id}`. The provider should stop and answer, with the result or with `request-cancelled`. A provider sends `request-cancelled` only once its work has stopped, and sends nothing more about that request. A provider that can't stop leaves the request pending. Cancellation is advisory: if there is no answer within the 5 s grace period, the host has the supervisor kill the process group (section 2). A reply that arrives during the grace period, a result or an error, ends the request with that reply.
- **Timeouts.** The host owns every timeout. A hook's deadline comes from its manifest `timeouts` table, or else from the defaults below. Per-project overrides go in `benchhand.toml`. A hook's deadline starts once the provider's environment is ready, and before the request waits for a `maxInFlight` slot, so the slot wait counts against it and the environment wait doesn't. A deadline that passes before the host sends the request fails the request with `provider-timeout`, and the host doesn't send it. A provider that lists the feature `deadline` gets the seconds left in `deadlineSeconds` (section 3).
- **Kernel workers.** The rules above apply unchanged. A deadline that passes before the host sends a request fails it with `provider-timeout`, and no worker starts for it. Any reply during the grace period ends the request with that reply, whether or not the worker stopped. A cancelled provider-backed job still ends `cancelled` when its request gets a reply (spec 010 FR-049). Of these cases, only a sent request with no reply within the grace period kills the group, through the supervisor (section 2). A job-worker crash isn't a provider crash (section 2).
- **Kill.** When a sent request's timeout or cancel gets no reply within the 5 s grace period, the host has the supervisor send KILL to the process group at once, with no TERM. That request then ends with its own outcome, and every other request in flight on the provider fails with `provider-exited`.

| Timer | Default | On expiry |
|---|---|---|
| `initialize` reply | 60 s | The provider is killed and reported as `provider-timeout`. First imports of OCP or FreeCAD are slow. |
| Hook request | 300 s | `$/cancelRequest`, then the cancel grace period. |
| `solver/solve`, `collision/sweep`, `cad-app/*` | 3600 s | The same. |
| Cancel grace | 5 s | The process group is killed. |
| `shutdown` reply | 5 s | `exit` is sent, then the kill rule applies. |
| Exit after `exit` | 2 s | The process group is killed. |

MCP-level deadlines are separate. A tool whose provider work can run past about 30 s returns a job handle to the client (plan section 11, ADR-0018), while the provider request keeps running under these timers.

## 9. Compatibility

- Each side drops the properties that the schema doesn't define in what it receives, before it validates the rest, and never sends fields that aren't in the negotiated version's schema. The runtime validators enforce this in both directions ([ADR-0017](../adr/0017-contracts.md)). A violation is a typed error with the schema path, and nothing is coerced. The error names that path in `data.detail.schemaPath`, as the absolute schema URI or as its `#/...` fragment in the protocol schema, for example `#/$defs/Request/required`.
- `provider.codeDigest` in the `initialize` reply is provenance that the provider reports, and nobody attests it. The host doesn't verify it. A consumer never treats an absent digest as a match.
- `runtime` in the `initialize` reply is the provider's runtime report, such as FreeCAD's version and each addon's commit, and it is provenance that the provider reports too. The host keeps it for the process and doesn't verify it. A provider that sends none has none in its stamp.
- A new hook, feature, optional field or error code is a minor change. Removing or retyping anything needs a new major protocol version.
- Schema 2.9.0 keeps a kernel parameter's integer an integer, and the wire protocol stays 1, so the feature `integer-parameters` carries the change (section 3). A 2.9.0 host sends an older kernel provider no part with an integer parameter. A host before 2.9.0 turns a part.toml integer into a float, such as `20.0`, before it sends it, and a 2.9.0 provider can't tell that from a declared `20.0`, so its model gets a float. Nothing on the provider's side can fix that pairing. Only the release candidates before 0.3.0 are such hosts: upgrade the host with the provider.
- Schema 2.41.0 adds `HookResultBase.warm`, `HookDecl.idempotent` and `HookParamsBase.deadlineSeconds`, each optional (ADR-0028 decisions 5 and 7, ADR-0036), and the wire protocol stays 1. An absent field fails closed: a result without `warm` is cold, a hook without `idempotent` is never replayed, and the feature `deadline` carries `deadlineSeconds`, so a provider that doesn't list it gets none (section 3).
- Schema 2.38.0 gives a kernel provider's `joint_sweep` the optional `sweep`, a subset of the joint table to sweep, and each swept side the optional `moving`, `engaged` and `envelope` (bead bhn-2nzqh), and the wire protocol stays 1, so the feature `sweep-reuse` carries the change (section 3). A 2.37.0 provider doesn't list it, and the host then sweeps every joint and reuses no side.
- Schema 2.37.0 has a kernel provider's `draw_sheet` draw a part on several sheets (bead bhn-ap1t7), and the wire protocol stays 1, so the feature `multi-sheet` carries the change (section 3). A 2.36.0 host doesn't offer it, and the provider then refuses a view's `sheet` other than 1 and `multi_sheet = true` with `drawing.unsupported`, as a 2.36.0 provider does.
- Schema 2.35.0 lets the `features` select of a `step_query` write a `ribbed_bore` (bead bhn-2ehl1): a choice names the faces of each region, `tip`, `seat`, `flank` and optionally `lead_in`, and its rib count `ribs`, and the kernel writes them as patches with their regions and `ribs` in the table, holding it to what a build holds a `ribbed_bore` to. `faces` becomes optional, so a choice that leaves out what its kind needs, or names the fields of another kind, is refused with `kernel.query_invalid` rather than by the schema. A request that 2.34.0 accepted still validates. Each counted rib must hold a flank and no tip may wrap the whole axis, in a table the kernel writes or one written by hand, so a collar at the tips' radius is never credited as a rib. The wire protocol stays 1, and no feature carries it. A provider before 2.35.0 drops unknown fields before it validates, so a new field alone doesn't fail: it refuses a `ribbed_bore` in the new form with `invalid-params` because the choice has no `faces`, which it still requires, and it still processes a bore with `faces`, dropping any new field.
- Schema 2.34.0 adds two selects to a `step_query` (bead bhn-dyj9j): `face_list`, a STEP file's faces in pages of at most 500, each with its surface type, axis and radius where it has them, and a witness point with its outward normal that lies on that face alone, and `features`, the `[features]` table of a part.toml as TOML text for chosen faces, which the kernel holds to what a build holds a table to and refuses with `kernel.query_invalid` when it fails. Both read the faces a build of the file as an imported part checks, and refuse a file that build refuses, such as one of two top-level shapes. A page holds no more rows than the negotiated `maxMessageBytes` takes. Face indexes are the B-rep indexes `distance` uses. The wire protocol stays 1, and no feature carries it; a provider before 2.34.0 refuses either select with `invalid-params`.
- Schema 2.33.0 reads a press fit whose hole feature is a `ribbed_bore` (store/features 0.3.0; bead bhn-gaqnh) by its rib set, holds its tip diameter to the new optional `KernelFitFeatures.hole_diameter_mm`, reports its ribs in `KernelSurfaceFit.ribbed` and `KernelSurfaceReading.ribs`, and gives `wall_thickness` the optional `features` and its rows the optional `ribs`, the rays between two faces of one rib set apart from the rest. The wire protocol stays 1, and no feature carries the change. A kernel provider that predates it drops the new request fields, but it holds the features file to `store/features` 0.2.0, which allows no `ribs`. So it refuses a features file that holds a `ribbed_bore` with `kernel.input_unreadable`: every `interference` and `joint_sweep` request that sends one fails whole, its other fits and pairs included, not the ribbed fit alone. A features file without a `ribbed_bore` reads as before. Its `wall_thickness` drops `features` and sets no ray apart, so the host judges every ray as a wall. Upgrade the kernel provider with the host.
- Schema 2.32.0 gives `KernelPartRequest` the optional `recordFeatures`, the `[features]` table of a part imported as STEP (bead bhn-4umo9), which the kernel checks against the STEP it reads back and writes with source `record`, and lets a press fit's bore hold coaxial `lead_in` cones and a component's coaxial cone face be read as a cylinder's is. The wire protocol stays 1, and no feature carries the change: the host sends the table only for a part that states one. A kernel provider that predates it drops it and writes no feature, so the part's fits stay unresolved with their reason and nothing is credited.
- Schema 2.31.0 gives an `interference` pair the optional `fits` and the request the optional `features`, and a `joint_sweep` fit the optional `surfaces` (bead bhn-5ecrd, D18): the mating surfaces of a press fit that states its limits and no region, which the kernel reads each overlap component against. The wire protocol stays 1, and no feature carries the change: the host sends them only for such a fit. A kernel provider that predates them drops them and gives no reading, and the host then judges the fit as 2.30.0 did: one component at most, unlocalized.
- Schema 2.30.0 has a kernel provider's `draw_sheet` add the diameter of a fitted feature that no size dimension of the table gives, followed by its fit, and the wire protocol stays 1, so the feature `fit-diameter` carries the change (section 3). A 2.29.0 host doesn't offer it: it checks no fit on an added diameter and expects no `drawing.limit_source` for it, so a 2.30.0 provider keeps 2.29.0's refusal for that host, `drawing.unsupported`. A 2.29.0 provider refuses such a sheet for a 2.30.0 host the same way, and the host reads that as what the layer can't draw yet, never as a pass.
- Schema 2.28.0 gives an `ExportTree` the optional `joints` (bead bhn-bn3w.9.10), the scene's joints whose parent and child are both scene leaves, which the `assemble` stage writes into the scene GLB as joint frames under a hidden `[Joints]` group. The wire protocol stays 1, and no feature carries the change: the host always sends them. A kernel provider that predates them drops them and writes a scene GLB with no joint frame, and the viewer refuses to open it when the scene has joints.
- Schema 2.25.0 gives an `ExportTreeLeaf` the optional `role` (bead bhn-bn3w.9.9), what the occurrence is to a viewer, which the `assemble` stage writes into the mark of the GLB node. The wire protocol stays 1, and no feature carries the change: the host always sends it, and a kernel provider that predates it drops it, writes a GLB whose occurrences hold no role, and gets a viewer that refuses to open it. The `assemble` stage of this repository's kernel provider refuses a leaf that has none, with `kernel.tree_refused`.
- Schema 2.24.0 gives a kernel part `modelFormat`, and the wire protocol stays 1, so the feature `step-import` carries the change (section 3). A 2.24.0 host sends an older kernel provider no part imported as STEP: that provider would drop `modelFormat`, as a receiver drops a field its schema doesn't define, and take the STEP file for a model.py. It still gets every part with a model.
- Schema 2.26.0 makes the operated part and its unit obstacles of a `tool_reach` envelope past the first 1/64 mm of travel from the engaged pose, and no deeper than that within it, and the wire protocol stays 1, so the feature `reach-engagement` carries the change (section 3). No shape changes, but a kernel provider before 2.25.0 exempts the unit over the whole travel and may pass a reach that a 2.25.0 provider fails, so a 2.25.0 host asks it no tool reach, and those reaches stay unknown. Build with the kernel provider released beside the host.
- Schema 2.11.0 has a kernel provider write each solid's box and pose into the part's build record (`record/part-build` 0.3.0, `metrics.per_solid`), measured from the STEP file it wrote, and the wire protocol stays 1. A record from an older provider has none, and the core builds no expected FreeCAD document tree that checks the geometry from it: rebuild the part with a 2.11.0 provider.
- The schema's `x-version` is separate from the wire `protocolVersion`: schema 1.2.1, wire protocol 1. Schema 1.2.0 narrowed the `cli/run` params before the first release and before any peer implemented that hook, so the wire protocol stays 1 ([versioning](versioning.md#version-bumps)).

## 10. Error codes

Errors use the JSON-RPC error object. `data.code` holds the stable kebab-case name, and the schema requires it.

| Code | `data.code` | Meaning |
|---|---|---|
| -32700 | `parse-error` | The body isn't valid JSON. |
| -32600 | `invalid-request` | Not a valid message, a batch array, or the provider is shut down. |
| -32601 | `method-not-found` | Unknown method, or a hook the provider didn't declare. |
| -32602 | `invalid-params` | The params don't match the schema. |
| -32603 | `internal-error` | The provider failed. |
| -32001 | `protocol-version-unsupported` | No common version. `data.supported` holds the provider's range. |
| -32002 | `required-feature-missing` | The host lacks a feature the provider requires. |
| -32003 | `not-initialized` | A request arrived before `initialize` finished. |
| -32004 | `message-too-large` | A message exceeds `maxMessageBytes`. |
| -32005 | `request-cancelled` | The provider stopped after a cancel. |
| -32006 | `input-unsupported` | The provider can't process this input, for example an unsupported process or format. The host records UNKNOWN coverage. |
| -32007 | `external-missing` | A declared external need is unavailable, for example FreeCAD isn't installed or isn't a supported version. `data.fix` says what to do. |

The host also raises these codes in its own diagnostics. No message carries them: `provider-timeout`, `provider-exited`, `provider-protocol-violation`, `provider-output-invalid`, `provider-spawn-failed`, `provider-declaration-mismatch`, `provider-environment-failed` and `provider-busy`. `provider-busy` means a full request queue or a full build queue: the request fails at once and the host sends the provider nothing.

## 11. Conformance

`benchhand-provider` ships a conformance kit with two halves.

- **Host half:** a fake provider that commits each fault: each malformed frame (missing or duplicate `Content-Length`, oversized body, deep nesting, duplicate keys), stray bytes on standard output, a hang on `initialize`, a hang on a hook, an ignored cancel, an exit in the middle of a request, and progress for an unknown id. The host must react as sections 1, 2, 5 and 8 say.
- **Provider half:** a fake host that runs the lifecycle against a real provider. It sends requests before `initialize`, unknown methods, invalid params, a version range with no overlap, and a cancel. It checks every reply against the schema and the manifest.

The kit's valid and invalid example messages are generated from the `examples` in the schema, so the contract and the tests can't drift apart.
