<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.2a: the companion as `serve`'s front page

Bead bhn-bn3w.9.5, from design-v8.8-m6 §M6.2. The page itself came to main in M6.2a0 (bead bhn-bn3w.9.32, PR #1231), typed and running on fixtures in the prototype's shapes. This bead moves it onto the real read API of `serve`, packages it into the wheel, and mounts it at `/`.

## What it does

- **The page reads the contracts and nothing else.** `ui/companion/src/adapter/contract.ts` re-exports the types generated from `contracts/serve/` (ADR-0017), and no record shape is written by hand in the page. `adapter/api.ts` reads `/api/project`, `versions`, `flow`, `parts/index?version=<V>`, `checks/<V>`, `files/<V>`, `diff/<A>-<B>`, the model URL `/api/model/<V>` and the stream `/api/events`, each on the page's own origin with no redirect and a byte cap. `adapter/parse.ts` checks each body with the generated Ajv validator of its contract before the page reads a field (bundled by the build from `ui/shared/.validators/`, `task contract-validators`). A view the page needs (`PartChange`, `Changes`) is a function of these types in `record.ts`.
- **Colour is credit.** `status.ts` maps a result to a look: only `pass` takes the pass look, `unknown`, `warn`, `not_applicable` and a version with no kept build each have their own word and shape, and a version passes only when its kept build's counts hold a pass and nothing short of one.
- **The live stream** is Server-Sent Events. The band says Live only while it is open. `build.attached` moves the view with Follow latest on and offers it with it off. A message the page can't read counts as `resync`.
- **Mounting** (`benchhand_core/preview/companion.py`, `host.py`). `/` and `/index.html` are the page. The files it loads are the regular files of `benchhand_core/companion/`, listed on each request, so a link, a hidden name, a folder, `..` or any name the folder doesn't hold is 404. Each file carries a content security policy that allows its own origin only. The builds index moved to `/builds`.
- **Packaging.** `task companion` builds into `benchhand_core/companion/`, which the wheel ships. The bundle is committed like `viewer.js`, so a wheel needs no Node, and `task companion-check` (in `task check` and in CI) fails when it differs from a fresh build. The build is reproducible. three.js is `ui/viewer`'s copy: the package declares none, and esbuild and `tsc` both resolve it there.
- **Licences.** The bundle's banner carries the three.js and fflate notices. `REUSE.toml` annotates the generated folder: the script (MIT AND MPL-2.0), the fonts (OFL-1.1, with their `LICENSE-IBM-Plex-*` files copied unmodified) and the icons (ISC).
- **`task check`** runs the typecheck, Biome, vitest, Playwright (one smoke test and the regressions below) and `companion-check`.
- **Docs.** `docs/cli.md` (Serve) and spec 009 FR-003 name the page, the mount and the move of the index.

## What the page no longer shows

The contracts carry no data for these, so the page drops them rather than invent any. Each is M6.2b's or M6.2c's to bring back on the contracts' data.

| Dropped | Why | Goes to |
|---|---|---|
| The five phases in the band, the phase pages (Brief, Design, Develop and verify), the stale-commitment marks and the blocker popover | `serve/flow` has stages, transitions and conditions, with no phases and no gates | M6.2c |
| Concept cards, the score table, the lightbox | v8 has no concept cards (O30) | none |
| A part's parameters in Parts, parameter deltas in Changes and on the labels, volume, area and bounding-box metrics | `serve/part` is the part's whole document, and the compare gives volumes only | M6.2b |
| Findings grouped by assembly path, and the evidence link of a check | `serve/checks` has check results with a subject and a message | M6.2b |
| Reference geometry (customer equipment ghosted) | the roles of a GLB's parts are M6.3a's | M6.2b |
| Open a PDF in a tab | the file route gives a tree's files as bytes, with no format | M6.2b |
| The recorded replay (`?live=replay`) | the page follows the real stream | none |

## Acceptance

| Acceptance | Test |
|---|---|
| `/` is the page, its files are served exactly, each carries the policy that allows its own origin only | `test_companion.py`: `test_the_front_page_is_the_companion_and_its_files_are_served_exactly`, `test_every_file_of_the_page_carries_the_policy_that_allows_its_own_origin_only` |
| A path outside the page's files, the builds' roles and the API is 404: 23 cases of `..`, encodings, backslash, NUL, hidden names, folders, links, case | `test_a_path_outside_the_page_s_files_the_builds_and_the_api_is_404`, `test_a_link_a_hidden_name_and_a_file_under_a_link_are_not_served` |
| The builds index is at `/builds`, and the viewers and the API stay | `test_the_builds_index_moved_to_builds_and_the_other_pages_stay`, `test_serve_prints_its_url_serves_the_companion_and_the_builds_index_and_exits_0_on_ctrl_c` |
| The fixtures are bodies of the contracts, with counts that are the tally of their rows | `test_companion_fixtures.py` |
| Every request of the page is on 127.0.0.1, with no console error and a model painted | `smoke.spec.ts` |
| A redirect to another site is refused for a body, a model and a file, and the other site is never asked | `origin.spec.ts` |
| Only a pass takes the pass look, in the timeline and in Checks | `status.spec.ts`, `status.test.ts` |
| Live, follow, offered and resync | `live.spec.ts` |
| Two builds are the same bytes, the notices travel with the bundle, the package has no three.js of its own | `build.spec.ts`, `task companion-check` |
| From installed wheels, `serve.start` gives a URL whose `/` is the companion with its policy, whose `/app.js` is served, whose `/builds` is the index and whose `/%2e%2e/%2e%2e/etc/passwd` is 404 | `tests/test_acceptance_serve_mcp.py` (the `wheel` tests, `task test-wheel`: 152 passed, 10 skipped, 1 expected failure) |
| A planted type error fails the typecheck, which `task check` runs | run by hand, below |

## Verified from an installed wheel

The wheels of this branch were built with `uv build --all-packages --wheel` and installed into a clean venv. A copy of `tests/fixtures/lamp-fdm` was saved as 0.1.0, 0.2.0 and 0.3.0 and each version built and attached (the core tests' in-process kernel). The installed `benchhand serve --project <copy> --open` printed `http://127.0.0.1:<port>/` and handed it to the browser. Chromium (Playwright) opened it:

- the page loaded: project "Lamp arm", stage Ground, three versions, Live, the model on a canvas, and the Checks, Parts and Files tabs read from the real routes (23 files, 6 parts, 26 passed, 2 failed, 2 warning, 12 not verified, 9 not applicable on 0.3.0);
- the request log held 36 requests, all to host `127.0.0.1`, with no console error and no response of 400 or more;
- `/../../etc/passwd`, `/%2e%2e/%2e%2e/etc/passwd`, `/app.js%00` and `/.git/config` were each 404, and `/builds` was 200 with the index.
- `rg -n 'three@' ui/companion` finds nothing, `reuse lint` passes, and a type error planted in `status.ts` failed `task typecheck-ui` (exit 201), then was removed.

## Known gaps

- The dropped features above.
- The model's parts are found by the `<PN> <title>` of a node's name, as before. The kernel's `extras.benchhand` marks (`pn`, `role`) are M6.3a's, which `ui/viewer` already reads.
- The in-process test kernel's GLB is one triangle, so the model in the wheel check is not a lamp. The fixtures' GLBs are boxes.
- The file route gives no media type, so Download is the only action on a file.
- Only a Linux host and Chromium were tried. The packaged folder is plain files, so macOS differs only in the browser.
