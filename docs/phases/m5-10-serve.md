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

## Decisions the design left open

- **No jobs journal.** A second process that opens `jobs.sqlite` may write its `-wal` and `-shm` files, and `serve` writes nothing. So "the latest succeeded build" is judged by its evidence instead: a whole build by its receipt, with `outputs_present` passing, as attach requires. The index doesn't claim the job succeeded; it says "job directory …, not attached".
- **An attached ref that isn't whole wins.** It shows no build with its finding, and no job directory is shown in its place.
- **404 for every refusal**, including a file that changed since its receipt, with a line of text that says why.
- **One request at a time**, with a 10 s wait for each request, and each file read within 1 GiB (`OUTPUT_MAX_BYTES`).
- **The help line** reads "Serve the viewers and reports of the kept builds on 127.0.0.1."
- **No new contract.** The index is HTML and the refusals use the existing envelope, so nothing goes through `contracts/`. The one new finding code, `cli.port_unavailable`, is registered in `codes/cli.py`.

## Known gaps

- This is not spec 38's preview host. ADR-0004 and `docs/architecture/capabilities.md` (Preview host) describe a listener in the server process, with Host-header and DNS-rebinding checks and a random path token, that hosts every page the tools link. That host is spec 38's, and the capabilities row keeps its status. `serve` binds loopback only and serves read-only build files, as ADR-0026's threat model asks, with no Host-header check or path token.
- A job directory holding a build of some parts, whose `outputs_present` passes, is shown as the version's kept build when the version has no build ref. When its receipt lists no viewer or report, the index says `no viewer/index.html` or `no report/index.html` (untested for a build of some parts).
- The core tests' in-process kernel built the record copy. M4.3's run 2 attached a build of the real CadQuery provider, and `serve` reads an attached build the same way whichever kernel made it (untested here on the real kernel's build).
- No `--json`, and no listing of the other outputs on the index: the bead asks for the viewer and the report only. Each other output is still served by its role.
- The text output of a refusal doesn't print the envelope's next action. That is the CLI's printer for every command.
- macOS is untested here.
