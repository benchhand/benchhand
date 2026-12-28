<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.1a: the `serve` read API over the v8 record

Bead bhn-bn3w.9.1, from design-v8.8-m6 §M6.1. The contracts of every route were already on main (bead bhn-bn3w.9.31: `contracts/serve/`, generated to Python and to `ui/shared/contracts/serve/`), so this bead adds no contract. It builds the route bodies on the preview host of `benchhand serve` (bead bhn-dvcjf.10).

## What it does

- **The routes** (`benchhand_core/preview/api.py`), all `GET`, all JSON:

  | Route | Body |
  |---|---|
  | `/api/project` | `serve/project`: a read-only open (`inspect_project`) and the identity of `benchhand.toml` `[project]` |
  | `/api/versions` | `serve/versions`: `version.list`'s saved versions, each with the first line of its message and its kept build's check counts |
  | `/api/parts/index`, `/api/parts/<PN>` | `serve/parts-index`, `serve/part`: the `part.toml` files and entity documents of a saved version's tree |
  | `/api/checks/<V>` | `serve/checks`: the kept build's `checks.json` |
  | `/api/flow` | `serve/flow`: the flow in force, the current stage and the conditions out of it, as `flow.guide` evaluates them |
  | `/api/decisions`, `/api/interfaces` | `serve/decisions`, `serve/interfaces`: from the version's tree |
  | `/api/requirements` | `serve/requirements`: each requirement, its pairs' results and its `requirements_met` outcome |
  | `/api/bom` | `serve/bom`: the rows of the kept build's report, checked against its `report/bom.csv` |
  | `/api/files/<V>` and `/api/files/<V>/<path>` | `serve/files`, and the bounded file route that gives one regular file's bytes |
  | `/api/model/<V>` | the kept build's `viewer/product.glb` as `model/gltf-binary` |

  No concepts and no glossary (O30). A route that can't answer gives `serve/error`:

  - 400 for a malformed path or argument;
  - 404 for a route, version, part, file or build that isn't there (`serve.not_built` for a version with no whole attached build);
  - 405 for any method other than `GET` and `HEAD`;
  - 500 (`serve.read_failed`) for a record or build file that doesn't load or doesn't fit its contract.

  A request whose `Host` or `Origin` header names another site than `127.0.0.1` or `localhost` on the bound port is 400 `serve.other_site` on every path, so a page of another site reads nothing. The six codes are in `codes/serve.py`.
- **Nothing is written, no lock is taken.** Each answer opens the repository again and reads git: the version's tag, manifest and tree, and the attached build `builds/<V>` held to its receipt. The live folder is read only by `/api/project` (`benchhand.toml`) and `/api/flow` (the flow files and the open's stage), as `flow.guide` reads them.
- **`version.list` is shared.** Its core is `project/version_list.py`'s `list_versions`, which the tool and `/api/versions` share, so both list the same versions. The tool's behaviour is unchanged; its cap test patches the cap where it lives now.
- **The requirement outcome is `requirements_met`'s.** `credited` only for its `pass`, `not_credited` for its `fail`, `unknown` for any other result, for a requirement it doesn't judge (`should` and `may`, as `requirement.not_evaluated`) and for a version with no kept build (`serve.not_built`, which comes first). The outcome is joined to its row by the requirement's id, and the evaluation's subject is that id. The author's `status = "met"` gives no credit. The release gate's check-list rule applies too: when the version's saved `flow.toml` `[release]` list leaves `requirements_met` out, a result that doesn't fail is `unknown` with `check.excluded` and no measured credit. The route and `release/checks.py` share that rule's one read-only function, `as_listed`, so `serve` and the release never disagree on it. The pairs' results are the evidence shown: the worst result of each (check, subject) of the build milestone, `null` when there is none.
- **The BOM is checked twice.** Its rows are `report/report.json`'s `bom`, read alone and held to the report contract's row, so a report from before `steps` (#1424) still gives its BOM. `report/bom.csv` must be exactly what the renderer's own `report.bom_csv` renders from them, or the route is `serve.read_failed`, never a BOM of one of the two files.

## Acceptance

The tests are in `packages/benchhand-core/tests/preview/test_serve_api.py`. They run the real host on a free loopback port against a saved lamp-fdm with three saved versions, each built by the real `build_version` on the in-process kernel of `kernel/test_attach.py` and attached by the real `attach` (0.2.0's `requirements.toml` names pairs that the build measures). Each test fails on `origin/main` (ac87dced8), where `/api/...` is the host's 404 text. The doctored-tree test fails there at import.

| Acceptance | Test |
|---|---|
| Every route's body validates against its contract (the published schema through `benchhand_contracts.violations`, and the generated model, which gives the same document back) | `test_each_route_s_body_validates_against_its_contract` (11 routes) |
| The GLB is the exact bytes of the build's `viewer/product.glb`; every error body is `serve/error` with its code | `test_the_model_route_gives_the_kept_build_s_glb_and_every_error_is_serve_error` (8 error cases) |
| `POST` is 405 naming `GET, HEAD`; `HEAD` answers as `GET` with no body; a method with no handler (`TRACE`, `PROPFIND`, `CONNECT`) is the same 405, never the standard library's 501 page | `test_a_method_other_than_get_is_405_and_head_is_get_without_a_body`, `test_a_method_http_server_has_no_handler_for_is_still_serve_error_s_405` |
| A version with no kept build has a null `build`, every build route is 404 `serve.not_built`, the requirements have a null `build_commit`, null results and `serve.not_built` for each outcome | `test_a_saved_version_with_no_kept_build_is_not_built_and_credits_nothing` |
| Nothing under the project or `.git` changes: the mode and sha256 of every file of the repository, before and after every route, the file download included | `test_serving_every_route_writes_nothing_in_the_project_or_the_repository` |
| With the project lock and the store lock held by another process, every route, the file download included, still answers 200 with the body it gave before, byte for byte | `test_every_route_still_answers_while_another_process_holds_the_project_lock` |
| The file-route cases of `reference/skills/cad-viewer/tests/test_gallery.py:238-320` as ports: `..` plain and encoded, an absolute path, a hidden folder, a backslash, a NUL, a link on disk that leads out, a path that isn't a file | `test_the_file_route_refuses_traversal_hidden_folders_and_links_the_tree_never_held` (17 cases) |
| The same, for another site, and a git link, hidden entry or drive-letter name in a tree. The ports of `test_gallery.py:330-331`: a valid file request with a foreign `Origin`, or a foreign `Host`, is 400 `serve.other_site` with none of the file's bytes. An absolute-URI target is 400. A link, hidden entry or top-level `C:notes.md` of a doctored tree is neither listed nor served, and the listing validates against the published schema. A tree file is its exact bytes | `test_a_request_aimed_at_another_site_is_refused_and_a_tree_file_is_served_exactly`, `test_a_link_or_a_hidden_entry_in_a_version_s_tree_is_neither_listed_nor_served` |
| The listing checks its caps while it walks: the entry budget before a folder's entries are looked at, the file cap at the first file over it | `test_the_listing_stops_at_its_caps_while_it_walks` |
| A report without `steps`, as a build before #1424 wrote it, still gives its BOM | `test_the_bom_of_a_report_from_before_steps_is_still_read` |
| A requirement the saved `[release]` list leaves out is `unknown` with `check.excluded` in `/api/requirements`, as in the release gate, before and after an approval that waives it | `tests/release/test_release_evidence.py::test_a_requirement_the_release_list_leaves_out_is_waived_never_credited_as_measured` |
| Requirement credit: credited, not credited and unknown each from `requirements_met`, the author's `met` gives none, each evaluation names its own row's id | `test_each_requirement_is_credited_only_by_requirements_met_and_joined_by_its_id`, `test_a_version_the_build_never_measured_credits_no_requirement` |
| The versions' counts are the tally of each build's own check rows | `test_the_versions_route_counts_each_kept_build_s_results_and_nothing_more` |
| The rest: default and named version, a part's entities, the BOM and checks, the flow, the project, the build ref | five tests of the same file |

The module ran 3 times with the random order and every run passed. The lock test asserts the 200 of every route, so it can't pass on a host that answers 404 on both sides.

## Verified against a copy of the real record, from installed wheels

The wheels of this branch were built with `uv build --all-packages --wheel` and installed into a clean venv. A copy of `tests/fixtures/lamp-fdm` was saved as 0.1.0, 0.2.0 and 0.3.0 and each version built and attached (the core tests' in-process kernel, as in `docs/phases/m5-10-serve.md`). The installed `benchhand serve --project <copy>` printed its URL, and over HTTP:

- all 13 JSON requests (the 11 routes, with checks for each of the 3 versions) were 200, and each body had 0 violations of its published schema, checked with the installed `benchhand_contracts`. `/api/model/0.3.0` was `model/gltf-binary`. The versions' counts were 9 pass, 2 warn, 19 unknown and 7 not applicable for 0.1.0, and 3, 0, 27, 7 for 0.2.0 and 0.3.0.
- With another process holding the project lock and the store lock, the same sweep took 0.2 s and every body was byte for byte the one from before.
- `/api/files/0.3.0/../../benchhand.toml`, `/api/files/0.3.0/.git/config` and `/api/files/0.3.0/.benchhand/version/manifest.json` were each 404.
- SIGINT ended it with exit 0. The mode and sha256 of every file under the copy, `.git` included, were the same before and after (the lock files the holder process creates were the only difference on a first run, before they existed; with them in place the difference is empty).
- The contract drift check (`task contracts-drift`) is clean: this bead changes no `.tsp` file.

## Decisions the design left open

The design document the bead cites (`agent-scratch/v4/design-v8.8-m6.md`) isn't in this checkout, so these follow the contracts and the bead:

- **Which version a route reads.** A route with no `<V>` in its path reads `?version=<V>`, the newest saved version when it is absent. `?version=` with a version in the path, a second `version` and any other argument are 400.
- **The kept build is the attached build.** `build_commit` is the commit `<P>/builds/<V>` names, so a version whose newest build waits in a job directory is `serve.not_built` on the build routes. The index page of `serve` still shows job directories.
- **The bounded file route** is `/api/files/<V>/<path>`, which the `serve/files` contract names without giving its path. It gives a regular file of the version's tree by its path, one segment at a time. A segment names nothing when it is empty, `.` or `..`, starts with `.`, or holds `/`, `\`, a NUL or a control character. So every hidden folder (`.git`, `.benchhand`) is out. A link and a submodule are neither listed nor served. A file over 64 MiB is listed and not served. The tree is read from git, so a link on disk is never followed.
- **The flow's `build` fact** is the newest version's kept build's `checks.json`, read from the attached build, not the job journal that `flow.guide` credits from. A condition that reads a build that isn't attached is unknown.
- **`serve.not_found`, `serve.bad_request`, `serve.method_not_allowed`, `serve.other_site`** are new codes beside the contract's `serve.not_built` and `serve.read_failed`. `requirement.not_evaluated` is registered with the other `requirement.*` codes.
- **Another site is 400, not 403.** The prototype gallery answered a foreign `Origin` or `Host` with 403. `serve/error`'s statuses are 400, 404, 405, 500 and 503, so `serve` answers 400 with `serve.other_site` and leaves the contract as it is. A missing `Host` or `Origin` is taken, since a browser always sends `Host` and a same-origin `GET` may send no `Origin`; one given twice is refused.

## Known gaps

- **Release waivers aren't read.** A waived unknown shows as `unknown`, never as credit. `ServeRequirementWaived` needs the stored approval's waivers of a released version, which this route doesn't read yet.
- **`/api/diff/<A>-<B>` and `/api/events`** have contracts and aren't in this bead.
- **`requirements_met` judges `must` requirements only**, so a `should` or `may` requirement is always `unknown` here, with `requirement.not_evaluated`.
- **Cost.** `/api/versions` opens each version and its build again, so it grows with the number of versions (10,000 at most). The host answers one request at a time.
- **`packages/benchhand-core/tests/test_codes.py::test_no_code_position_of_the_package_holds_a_computed_value`** fails on main and here alike: 13 computed code positions in `flow/`, `kernel/`, `project/` and `report/`, none of them in this change.
- This host's real-kernel builds (CadQuery, FreeCAD) weren't used: the in-process kernel built the record copy, and `serve` reads an attached build the same way whichever kernel made it.
- macOS is untested here.
