<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M5.10: `benchhand serve`, a loopback preview host

Bead bhn-dvcjf.10, from the owner's decision of 2026-12-24: 0.3.0 ships `serve`. Design-v8.7 has no preview host. Spec 38's full host isn't in v8, and the viewer and the report are offline files in each build tree (§10, M4.1 and M4.2). So `serve` takes its small form: `benchhand serve [--project DIR] [--open] [--port N]`. The command is in `docs/cli.md` (Serve), and spec 009 FR-003 carries the amendment.

## What it does

- **The launcher** (`packages/benchhand/src/benchhand/cli/serve.py`) parses its options and hands over, as FR-003 asks. It binds a project by the server's rule, a folder whose `benchhand.toml` is a regular file inside it (`edge.SERVER_RULE_COMMANDS`), and gives `cli.project_required` elsewhere. It prints the URL, opens it with `--open`, and exits 0 on Ctrl-C.
- **The host** (`benchhand_core/preview/host.py`) is the standard library's `http.server`. The MCP server's HTTP transport uses uvicorn, which `serve` has no need of. The host binds `127.0.0.1` only, on `--port N` or a free port, and answers one request at a time. It waits at most 10 s for a request. It reads the project with `inspect_project`, which writes nothing. A project that doesn't open is refused with the open's finding, and with the `project.open` call that goes on when the open names one. A port it can't bind gives `cli.port_unavailable`. Both exit 1.
- **The kept builds** (`benchhand_core/preview/kept.py`). Each saved version is a tag this project's save wrote, newest first. Its kept build is the attached `builds/<V>`, when `attached_build` finds it whole. When the version has no build ref, it is the newest job directory of the version whose receipt passes `held_build` and whose one `outputs_present` passes. `held_build` runs `copy_built_part`'s rules with no kept payload. A build ref that isn't whole shows no build, with the finding that says why: no job directory stands in for it.
- **The files.** `/v/<version>/<role>` serves an output by the role its receipt lists, exactly, after percent-decoding. Nothing else is served. The bytes are read again on each request, through two new readers held to the receipt row's sha256 and size. `attach.attached_output` reads the blob in the build commit, or the `<C>/large/` file its pointer names. `build_evidence.read_held_output` reads the job directory's file with no link followed, while the receipt is still the one judged. Any other path is 404 with a line that says why.
- **Nothing is written.** No store lock is taken, no file is written, and the repository is opened again for each answer.

## Acceptance

The core tests are in `packages/benchhand-core/tests/preview/test_preview_host.py` and run the real host against the saved lamp-fdm, built by the real `build_version` on the core tests' in-process kernel. The CLI tests are in `packages/benchhand/tests/test_cli_serve.py` and run the production entry as a process. Each test fails on main, where neither `benchhand_core.preview` nor the `serve` command exists. Each new test ran 3 times, and every run passed.

| Acceptance | Test |
|---|---|
| The index links each version's attached viewer and report. Each link, and `report/report.pdf`, serves the exact bytes of its role in the build commit, as `text/html` and never cached. `HEAD` answers with no body | `test_the_index_links_each_version_s_attached_viewer_and_report_and_serves_their_exact_bytes` |
| A path outside the kept build trees is 404. The cases: `..` plain and encoded, `receipt.json`, `checks.json`, `source/`, an absolute path, a NUL, bytes that aren't UTF-8, another version, the project's files and `.git` | `test_a_path_outside_the_kept_build_trees_is_refused_with_404` (14 cases) |
| A build is served only once its receipt exists: with the receipt moved aside the index shows no build and the viewer is 404; with it back the job directory's viewer is served byte for byte | `test_a_build_is_served_from_its_job_directory_only_once_its_receipt_exists` |
| A job directory's viewer replaced by a link to a copy of its bytes, or edited, after the receipt: 404, and no link is followed | `test_a_job_directory_file_replaced_after_its_receipt_is_refused` (2 cases) |
| A large output is served from `<C>/large/`. With that file removed it is 404, and nothing is written | `test_an_attached_large_output_is_served_from_the_large_files_and_refused_once_it_is_missing` |
| Serving an attached and a job-directory build leaves every file of the repository as it was, `.git` included | `test_serving_writes_nothing_in_the_project_or_the_repository` |
| With an attached build and a newer whole build in a job directory, the index and the viewer show the attached one | `test_a_second_build_s_job_directory_is_never_shown_once_the_version_is_attached` |
| `project.not_opened` with its `project.open` call, and `cli.port_unavailable` | `test_a_project_no_open_recorded_and_a_taken_port_are_refused_with_their_finding` |
| The URL is printed, the index served, and Ctrl-C exits 0 with no traceback | `test_cli_serve.py::test_serve_prints_its_url_serves_the_index_and_exits_0_on_ctrl_c` |
| `--port N` binds that port; `--open` opens the URL in `BROWSER` | `test_cli_serve.py::test_serve_listens_on_the_port_given_and_opens_the_browser_with_open` |
| A project no open recorded, a `benchhand.toml` with no id, a taken port and a folder with no `benchhand.toml` each print their finding, no URL, and exit 1 | `test_cli_serve.py::test_serve_refuses_with_the_finding_and_exits_1` (4 cases) |
| `serve` writes nothing, chains no call and exits 0 (FR-002's allowlist), with the other CLI-wide checks | `test_cli_wide.py`, the new `serve` row |

The expected lists that name every command were updated: `test_cli_help.py`, `test_cli_config.py`, `test_cli_exit_codes.py` (three sweep rows that stop before `serve` serves) and the root help capture `data/main-help-root.txt`.

## Verified against a copy of the real record

The wheels of this branch were built with `uv build --all-packages --wheel` and installed into a clean venv. A copy of `tests/fixtures/lamp-fdm` was saved as 0.1.0 by `project.save_support.world(lamp=True)`. It was built by `build_version` on the core tests' in-process kernel with a launch record, as run 3 of `docs/phases/m4-3-attach.md` did, and attached. Then `spec.md` was changed, 0.2.0 saved, and built into its job directory without attach. The scratch scripts are not in the tree. The installed `benchhand serve --project <copy>` printed `http://127.0.0.1:37585/`, and over HTTP:

- `GET /` gave 200, with 0.2.0 as "job directory 01MARK4FJC2SGTDTSF2Y5SPK8F, not attached" and 0.1.0 as "attached, build commit 39093495cf39", each linking its viewer and report.
- 0.1.0's `viewer/index.html` (658,009 bytes), `report/index.html` (9,349 bytes) and `report/report.pdf` (42,361 bytes) were each 200 and equal to `git show <build commit>:<role>`. 0.2.0's viewer and report were equal to the job directory's files.
- `/v/0.1.0/../../benchhand.toml`, its percent-encoded form, `/v/0.1.0/receipt.json`, `/v/0.2.0/source/benchhand.toml`, `/v/0.1.0//etc/passwd` and `/.git/config` were each 404, with the reason.
- With 0.2.0's `receipt.json` moved aside, its row read "no build with a receipt yet" and its viewer was 404. With the receipt back, the viewer was 200.
- SIGINT ended it with exit 0 and no traceback. Every file of the repository, `.git` included, had the same mode and sha256 as before the run, the receipt the run itself moved aside and back included.
- `--port 54709 --open` printed `http://127.0.0.1:54709/`, and the `BROWSER` stand-in received that URL. On a copy of the project in a fresh repository, which no open recorded, `serve` printed `error project.not_opened` and `refused: the preview host didn't start: the project doesn't open`, and exited 1.

## Review r1 (PR #1407)

GPT's review blocked on two P0s, four P1s and some P2s. The lead ruled on each, and this round fixes them:

- **No cache of attached builds (P0).** `KeptBuilds` cached a whole attached build by its build commit, so a large file removed after the first answer, or a second version's ref set to the first version's build commit, still showed and served it. The cache is gone: each answer runs `attached_build` again, which checks the parent, the receipt's version and each large file.
- **`outputs_present` held to the receipt (P0).** A job directory's build needed only one passing `outputs_present`, so a pass reporting `{"outputs": []}` was shown. `build_evidence.outputs_present_refusal` is now the one rule, below both attach and `held_build`: the pass must find `env/lock.txt`, and every output it found must be a receipt row by role, sha256 and size, each of its type.
- **The import path (P1).** `tools/version_reads.py` is now `kernel/version_reads.py`, so `kernel.common` no longer reaches `tools`. The import-linter exception is gone, and `tests/test_call_path_imports.py` passes.
- **Bounded reads of an attached build (P1).** Each tree entry is judged by its mode before any object is loaded. A file must be a regular blob, so a link, an executable or a submodule makes the build not whole. Each blob's type and size come from its object header before its bytes. A receipt row over 1 GiB is refused before any blob or large file is read. Containment of the project root itself is out of scope (ADR-0026, as ruled for #1371).
- **One scan of the job directories (P1).** `build_evidence.receipts_by_commit` reads the 64 newest receipts once for all versions. When there are more, a version with no build found says that only the newest were looked at, never that it has no build.
- **The CLI (P1).** A project `benchhand.toml` that gives no settings is left to the open (`edge.OPEN_JUDGES_PROJECT_SETTINGS`), so `serve` refuses it with the open's `settings.parse_error` and exit 1, not the edge's exit 2. A user's file is still the edge's refusal. `--open` starts the browser from a thread once the port listens, so a launcher that waits for its browser never holds the host, and Ctrl-C reaches the serving loop.
- **Answers (P2).** A large-files folder that is a link, or one that can't be opened, makes a finding, so the answer is 404 rather than a closed connection. Any other `OSError` in an answer is a 404 too. A request target that isn't a path is 400. A `.glb` is always `model/gltf-binary`.

| Regression | Test |
|---|---|
| A large file removed after the index was shown: no link, and the intact report is 404 | `test_an_attached_build_whose_large_file_goes_after_the_index_was_shown_is_no_longer_served` |
| Version B's ref set to A's build commit: B shows no build, its viewer is 404 | `test_a_build_ref_moved_to_another_version_s_build_shows_no_build_of_its_own_version` |
| A passing `outputs_present` with `{"outputs": []}` and a matching digest: no link, viewer 404 | `test_a_job_directory_whose_outputs_present_finds_no_output_is_never_shown` |
| 64 newer job directories of another commit: incomplete, not absent; with one gone, the build is shown | `test_more_newer_job_directories_than_the_scan_reads_say_discovery_is_incomplete_never_that_there_is_none` |
| A link entry in the build tree, and rows over 1 GiB | `test_an_attached_build_whose_tree_holds_a_link_or_a_row_over_the_cap_is_not_whole` |
| A linked large-files folder is 404, a non-path target is 400, a GLB is `model/gltf-binary` | `test_a_linked_large_folder_and_a_target_that_is_no_path_get_an_answer_and_a_glb_its_type` |
| A malformed project `benchhand.toml` gives exit 1 with the open's finding, and a user's gives exit 2 | `test_cli_serve.py::test_serve_refuses_a_project_benchhand_toml_that_isn_t_toml_with_the_open_s_finding_and_exits_1` |
| A browser that fetches the URL before it exits gets the index | `test_cli_serve.py::test_serve_opens_the_browser_only_while_it_serves_so_a_browser_that_waits_loads_the_index` |

Each of these fails on 8dd19655e. Staged-source hashing in keyed-part binding (`part_key`, `middleware.digest`) still reads to EOF: the review lists it under containment, and this round leaves it.

## Decisions the design left open

- **No jobs journal.** A second process that opens `jobs.sqlite` may write its `-wal` and `-shm` files, and `serve` writes nothing. So "the latest succeeded build" is judged by its evidence instead: a whole build by its receipt, with `outputs_present` passing, as attach requires. The index doesn't claim the job succeeded; it says "job directory …, not attached".
- **An attached ref that isn't whole wins.** It shows no build with its finding, and no job directory is shown in its place.
- **404 for every refusal**, including a file that changed since its receipt, with a line of text that says why.
- **One request at a time**, with a 10 s timeout on each read of a connection (not a deadline on the whole request), and each file read within 1 GiB (`OUTPUT_MAX_BYTES`).
- **The help line** reads "Serve the viewers and reports of the kept builds on 127.0.0.1."
- **No new contract.** The index is HTML and the refusals use the existing envelope, so nothing goes through `contracts/`. The one new finding code, `cli.port_unavailable`, is registered in `codes/cli.py`.

## Known gaps

- This is not spec 38's preview host. ADR-0004 and `docs/architecture/capabilities.md` (Preview host) describe a listener in the server process, with Host-header and DNS-rebinding checks and a random path token, that hosts every page the tools link. That host is spec 38's, and the capabilities row keeps its status. `serve` binds loopback only and serves read-only build files, as ADR-0026's threat model asks, with no Host-header check or path token.
- A job directory holding a build of some parts, whose `outputs_present` passes, is shown as the version's kept build when the version has no build ref. When its receipt lists no viewer or report, the index says `no viewer/index.html` or `no report/index.html` (untested for a build of some parts).
- The core tests' in-process kernel built the record copy. M4.3's run 2 attached a build of the real CadQuery provider, and `serve` reads an attached build the same way whichever kernel made it (untested here on the real kernel's build).
- No `--json`, and no listing of the other outputs on the index: the bead asks for the viewer and the report only. Each other output is still served by its role.
- The text output of a refusal doesn't print the envelope's next action. That is the CLI's printer for every command.
- macOS is untested here.
