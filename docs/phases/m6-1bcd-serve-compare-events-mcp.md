<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.1b, M6.1c, M6.1d and M6.10c: compare, events, serve from MCP and the explorations routes

Beads bhn-bn3w.9.2, bhn-bn3w.9.3, bhn-bn3w.9.4 and bhn-bn3w.9.29, from design-v8.8-m6 §M6.1 and the exploration proposal. They build on the read API of M6.1a (`docs/phases/m6-1a-serve-read-api.md`).

## What they do

- **Compare** (`preview/api_diff.py`). `GET /api/diff/<A>-<B>` is `serve/diff`. It holds `version.diff`'s entity diff and one geometry row for each part of either saved tree. A part whose STEP data hash equal is `unchanged` by `hash`, from `model.diff`'s fast path. Any other part goes to the kernel's exact partition through `model.diff`'s `partition`, under its budget. A part reads `unknown` when the budget is 0 (`diff.budget_exceeded`), when its build has no STEP (`diff.no_geometry`), or when no kernel answered (`diff.provider_failed`). A complete body of two kept builds is cached at `.benchhand/cache/serve/diff/<buildA>-<buildB>.json`. The entity diff is read at the commits the sides pinned (`diff_tags`), never at the version names again. A cached file is given again only while its sides and budget are the request's and its rows account for each part of the two pinned manifests once, with its presence and none unknown. Its stored `complete` isn't trusted. Any other file is replaced. `benchhand serve` runs the partition on its provider host's kernel.
- **Events** (`preview/events.py`). `GET /api/events` is Server-Sent Events of `serve/events`. The poller reads the project once a second. It reads the version tags, the build and build-failed refs, the release tags, the open's stage and the `model/build` jobs of the journal. It holds at most 8 clients (503 `serve.too_many_clients`), sends a 15 s heartbeat and keeps a 256-event ring for `Last-Event-ID`, else `resync`. A job first seen in a later status gets each step it skipped, so a fast build still sends `build.queued`. The host now answers each request in a thread of its own. A stream whose client closed frees its place within 0.25 s.
- **Serve from MCP** (`preview/running.py`, `tools/serve_tools.py`, `server/alongside.py`). `serve.start`, `serve.status` and `serve.stop` are read tools in `contracts/serve/tools.tsp`. `benchhand mcp --serve` starts the bound project's serve before the first request, or when the session binds. A serve is a thread of the MCP server on `127.0.0.1` and a free port. Each project has one. Shutdown stops it, and the process ending ends it.
- **Explorations** (`preview/api_explorations.py`). `GET /api/explorations` and `GET /api/explorations/<EX>` are `serve/explorations` and `serve/exploration`, read from a saved version's tree. Totals come from `concept_total`. A round's fates show only when its decision reads as `accepted` or `rejected` through `read_status`, and `chosen` only under `accepted`. `first_version` is the oldest saved version that holds the file. A sketch links to the bounded file route.

## Acceptance

| Acceptance | Test | Fails on origin/main |
|---|---|---|
| LMP-0004 changed with its parameter and volume delta, every other part unchanged by hash | `preview/test_serve_compare.py::test_the_compare_names_lmp_0004_changed_with_its_parameter_and_volume_and_every_other_part_unchanged_by_hash` | yes |
| Budget 0: LMP-0004 `unknown` with `diff.budget_exceeded` | `test_with_the_budget_lowered_to_0_lmp_0004_reads_unknown_budget_exceeded_never_unchanged` | yes |
| No STEP for a part: `unknown` with `diff.no_geometry` | `test_a_build_with_no_step_for_a_part_gives_unknown_no_geometry_for_it` | yes |
| Deleting the cache changes nothing else, and the next request computes the same body | `test_deleting_the_cache_changes_nothing_else_and_the_next_request_computes_the_same_body` | yes |
| A cached body missing a part, or with a shared part `added`, is recomputed | `test_a_cached_body_that_leaves_out_the_changed_part_is_recomputed_never_given`, `test_a_cached_body_that_names_a_shared_part_added_is_recomputed` | yes |
| The entity diff is of the commits the sides pinned when B's tag moves between the reads | `test_the_entity_diff_is_of_the_commits_the_sides_pinned_even_when_b_s_tag_moves_between_the_reads` | yes |
| A save and a build through the MCP server in another process reach a client within 5 s | `packages/benchhand/tests/api/test_serve_events.py` (heavy tier) and `preview/test_serve_events.py::test_a_save_and_its_build_reach_a_connected_client_as_events_of_the_contract` | delivery only: the 5 s latency is unverified, waived by bhn-5zvbq, whose test waits for the event and reads no clock (r1 P2, bhn-asfud) |
| A ninth client gets 503 | `test_a_client_past_the_8_is_refused_with_503_and_one_more_is_taken_once_one_closes` | yes |
| A `Last-Event-ID` older than the ring gets `resync` | `test_a_reconnect_with_a_last_event_id_older_than_the_ring_gets_resync_and_one_it_holds_resumes` | yes |
| `jobs.sqlite`, `-wal` and `-shm` unchanged by serve | `test_the_journal_is_read_with_its_file_wal_and_shm_unchanged_and_its_job_moves_are_events` | yes |
| Ctrl-C ends every stream and exits 0 | `packages/benchhand/tests/test_cli_serve.py::test_ctrl_c_ends_every_event_stream_and_serve_exits_0` | yes |
| `serve.start` gives a URL that answers, a second gives the same URL and starts no process, `serve.status`, `serve.stop`, 127.0.0.1 only | `packages/benchhand/tests/api/test_serve_tools.py::test_serve_start_gives_a_url_that_answers_once_and_serve_stop_ends_it` | yes |
| `benchhand mcp --serve` serves, and stops when the client goes without `serve.stop`, with no process left | `test_mcp_with_serve_serves_the_project_and_stops_it_when_the_client_goes_without_serve_stop` | yes |
| From installed wheels | `tests/test_acceptance_serve_mcp.py` (`wheel`, not run here) | not run |
| The tool contracts' drift check is clean | `task contracts` regenerated, `tests/test_contracts.py` | not applicable |
| Explorations: totals, incomplete, fates from the approval, a rejected choice never `chosen`, `first_version`, sketches, a linked sketch with no URL | `preview/test_serve_explorations.py` (8 tests) | yes |

## Verified against a copy of the real record

A copy of `tests/fixtures/lamp-fdm` with EX-001's first round was opened and saved as 0.1.0 through the dev venv's `benchhand mcp`. A second `benchhand mcp --serve` served it, and a second `serve.start` gave the same URL with `started` false. With `/api/events` open, a save of 0.1.1 that changed only LMP-0004's `cap_wall` reached the stream in 0.78 s as `version.saved`. `/api/explorations`, `/api/explorations/EX-001` and `/api/diff/0.1.0-0.1.1` each gave 200 and 0 violations of their schemas. The compare named `LMP-0004/cap_wall` 3 to 3.25. Each part read `unknown` with `diff.no_geometry` and `complete` was false, since no kernel built either version. The totals were 70, 55 and null, and the round showed no fate. After `serve.stop` the URL refused connections. A `serve.start` and then the end of the client's input exited 0, and its URL refused connections too.

## Decisions the design left open

- **The budget.** The compare uses `model.diff`'s budget, `kernel.diff_time_budget_s` capped by the 30 s call less the cleanup reserve and `kernel.diff_reply_headroom_s`, from the limits `serve` runs with. `kernel.diff_time_budget_s` can't be 0, so the 0 budget of the acceptance is a headroom of 30.
- **The cache** holds only a complete body. An incomplete one, such as one with a failed provider, is computed again.
- **`<A>-<B>`** splits at the one `-` whose two sides are saved versions, 404 for none and 400 for more than one.
- **The journal.** SQLite's `mode=ro` writes a WAL database's `-shm` and creates `-wal` and `-shm`, tested on Linux. So the poller copies the file and its `-wal` and reads the copy. A copy whose files changed while it was taken is dropped for that poll.
- **Serve from MCP runs in-process**, a thread of the MCP server, so no serve process exists to orphan.
- **Explorations contract.** The proposal's §3 wasn't reachable from this host. The two contracts follow the bead's words: totals, incomplete, `fate_shown` from the decision's approval, `first_version` and sketches through the file route. A round's `fate_shown` is false when it names no decision, and a concept's `fate` is then null.

## Known gaps

- **The client-profile setting** of `--serve` was missing here. The follow-ups below add it.
- **f08** covers write tools only, and the three serve tools are read tools, so they have no f08 seed.
- `tests/test_acceptance_serve_mcp.py` and the f01 and f06 fuzz cells beyond the serve seeds weren't run here, as the lane runs no wheel or fuzz suite. The serve seeds of f01 and the f06 family checks were run.
- The real kernels weren't used: the compare's partition ran on the tests' link, and the real-record copy had no build.
- macOS is untested.

## Follow-ups

- **Event ids carry the host's run** (bhn-a4rv2). An id is `<run>-<n>`, where the run is a random token each host draws when it starts. A `Last-Event-ID` of another run gets `resync`, even when its `n` is one the new run holds.
- **One bad journal row doesn't stop the feed** (bhn-a4rv2). A row whose `arguments` isn't an object is skipped. An event that doesn't fit `serve/events` is dropped alone, and the rest of its poll is kept. The poller survives any failed poll.
- **At most 32 connections at once** (bhn-a4rv2). The host answers at most 32 connections, event streams included, each in a thread. It answers one more with a bare 503 before it reads anything, and starts no thread for it.
- **Serve from MCP holds nothing up** (bhn-bwoeb). The host is made outside the registry's lock, so a slow read of one project holds only that project's start and stop. `mcp --serve` starts it on a thread of its own and logs whatever that start raises, so the transport starts at once. A `serve.status` asked meanwhile waits for that start. The serve starts once for each project the session binds, so a `serve.stop` stays stopped. Its compare runs with the bound project's provider roots.
- **A stop drains** (bhn-bwoeb). `PreviewHost.stop` waits up to 35 s for the requests in flight, then shuts down the connections still open. So no compare outlives `serve.stop`.
- **f07 covers the serve tools** (bhn-bwoeb). The `serve` family is in F7's matrix, 7 cells, with F6's outcomes.
- **The client-profile setting** (bhn-bwoeb). `benchhand install --serve` registers `benchhand mcp --serve`, through `harness/install` 0.3.0's `serve`. `doctor` passes a registration that ends with `--serve`.
- **A compare miss stages only what the kernel gets** (bhn-5p0q7). The STEP files are read and hashed in memory, at most 256 MiB for one request, both sides together. A part past that is `unknown` with `diff.budget_exceeded`. A miss whose partition doesn't run writes nothing in the project. One that runs stages only the pairs it sends, below `.benchhand/work/kernel/`, because the kernel provider reads its inputs beneath the project root.
- **Exploration history is keyed to the EX id and the round** (bhn-9wl3n). A first version is the oldest version that holds `EX-nnn`, or its `EX-nnn/NN` round, under any slug, so a renamed slug keeps the history. The walk reads only the folder listings of the 512 versions nearest before this one. Past them, a first version is the oldest version the walk reached.
- **The explorations routes check bounds before reading** (bhn-9wl3n). Before it reads a file, a route refuses with `serve.read_failed` a tree with more than 1000 exploration folders, or an exploration with more than 99 round files. The list reads each `exploration.toml` and counts the rounds by name. Only the detail reads rounds, and only those of its own exploration.
