# Release candidates

A release candidate is a build of the tree that a stable release will ship. benchhand cuts one at each review gate of the [design plan](../design-plan.md#steps-phased). The owner installs the candidate, tries its components on a copy of a real record and signs it off before the next candidate's work merges. A stable release promotes a candidate that passed. The checks a candidate must pass are in [the readiness gate](readiness-gate.md).

A candidate builds, tests and attests the workspace packages and the four providers built from a folder of their own (`benchhand-flatmat`, `benchhand-solver-calculix`, `benchhand-topopt-scikit` and `benchhand-dynamics-mujoco`), and publishes them as a GitHub prerelease. It carries the wheels, the sdists and a `SHA256SUMS` file for them, plus the schema archive and a `SCHEMAS-SHA256SUMS` file for it. From rc.10 on, the same run then uploads the wheels and sdists it built to PyPI (see [PyPI](#pypi)); rc.1 to rc.9 are on no index. A stable release promotes a passed candidate's tree: it is published as a GitHub release and then its wheels and sdists go to PyPI (see [Stable releases](#stable-releases)). One workflow, [release.yml](../../.github/workflows/release.yml), does both, so each PyPI project has one trusted publisher. GHCR and the other channels come later (see [Later steps](#later-steps)).

## Tags and versions

| Tag | Example | Python version | What the workflow publishes |
|---|---|---|---|
| `rc/vX.Y.Z-rc.N` | `rc/v0.3.0-rc.1` | `X.Y.ZrcN`, here `0.3.0rc1` | A GitHub prerelease, then, from rc.10 on, the wheels and sdists it built on PyPI, from `release.yml` |
| `vX.Y.Z` | `v0.3.0` | `X.Y.Z` | A GitHub release, then the wheels and sdists on PyPI, from `release.yml` (see [Stable releases](#stable-releases)) |

N starts at 1 and has no leading zero. The tag is the only source of the package version. The committed `packages/*/pyproject.toml` files keep `version = "0.0.0"`. The release workflow stamps the tag's version into its own checkout (`python -m release_gate stamp`), so no commit carries a release version. The stamp also pins each dependency on another workspace package to that version, so the `benchhand` wheel of `0.3.0rc1` installs only with the `benchhand-core` wheel of `0.3.0rc1`. `benchhand-flatmat` is the exception: the sheet-flatmat provider's wheel keeps the version in `providers/sheet-flatmat/pyproject.toml`, which the stamp leaves as it is, so an older provider can meet a newer host.

release-please makes the candidate tags ([ADR-0027](../adr/0027-release-please.md)). `release-please-config.json` has one root package in candidate mode: release type `simple`, `versioning: prerelease`, `prerelease-type: rc`, component `rc` and `tag-separator: "/"`, so each tag it cuts is `rc/vX.Y.Z-rc.N`. `.release-please-manifest.json` holds the last candidate, for example `0.3.0-rc.1`. Each merge of a release PR adds 1 to N, for a `feat`, a `fix` or a breaking change alike (`bump-minor-pre-major`). The config has no `extra-files`, so the release PR changes only `CHANGELOG.md` and the manifest, and the pyproject files stay at `0.0.0`. To pick a version, put a `Release-As: X.Y.Z-rc.N` footer in the message of the commit that lands on `main`. With squash merges that is the pull request's squash message, so the footer must survive into it.

`tools/release/release-gate.toml` names the version that the candidates lead to (`[release] version`). The gate fails a tag of any other version. The manifest's base version must equal it. `tests/test_release_please_config.py` checks that, and the tag shape, too.

### Package versions and contract versions

The two are separate, and neither one sets the other.

- A package version belongs to a release: every wheel built from one tag carries the same version.
- A contract version belongs to one published schema file: its `x-version`, which follows the rules in [contract versioning](../contract/versioning.md). A release ships the contract files as they stand at its commit, and each one keeps its own version. A release can leave a contract's version unchanged, or raise it by a major step.
- They meet at the breaking-change check. `contracts_gen breaking` compares each contract with its copy at the nearest `v*` tag (`RELEASE_TAG_PATTERN`). A candidate tag starts with `rc/`, so it is never that baseline. Before the first stable tag the check has no baseline and skips. After it, a narrowed contract needs a major bump of that contract file. The versioning page says that before the first release "nothing is published, so a narrowing keeps its version", and the first stable tag ends that period.
- On the stable tag's commit, the nearest tag is the stable tag itself, so the check has nothing to compare there. The candidate with the same tree ran it against the previous stable tag, and the provenance rule requires that candidate to have passed.

## The candidates of 0.3.0

Each candidate is one review gate. The phase summary is the file that the gate needs in the tree before the tag, and the acceptance item is the pytest marker that the gate runs.

| Candidate | Gate | Phase summary | Acceptance |
|---|---|---|---|
| rc.1 | Phases 0 and 1, approved on 2026-11-27, as built by this pipeline | `docs/phases/phase-0-1.md` | `rc1`: the installed wheels report their version, migrate the reference lamp-arm record and validate it, and `benchhand record migrate` exits 1 with `feature.disabled` while its flag is off. *Amended 2026-12-21 (bhn-g4zs0): `record migrate` and its flag are removed from the CLI, so that last clause is historical: the tag `rc1` tested it, and its case in `tests/test_acceptance_rc1.py` is skipped with the decision. `migrate()` stays importable, and the API case still runs it.* |
| rc.2 | Phase 2a: the record core of specs 003, 005, 006 and 007, with the security cut so far | `docs/phases/phase-2a.md` | `rc2`: the installed wheels validate a `design/` copy of the reference lamp-arm record with no finding, assess its evidence, commit and roll back a record transaction, and take the project lock and create the state database |
| rc.3 | Phase 2b: the tool chain of spec 011, the result envelope of spec 008 and the Phase 2 jobs of spec 004 | `docs/phases/phase-2b.md` | `rc3`: the installed wheels run a tool call through the middleware chain to a valid envelope and one audit line, report a job `interrupted` with its re-run call after a SIGKILL of its service, and serve a short job's kept result |
| rc.4 | Phase 2c: the record core of specs 003, 005, 006 and 007, carried over from rc.2, with the seal service and the object store | `docs/phases/phase-2c.md` | `rc4`: the installed wheels read and validate a `design/` copy of the reference lamp-arm record, report a broken joint and a broken assembly step, run the profile tools through the chain, stage and seal a build through the seal service, and pass `version.verify` on the sealed version |
| rc.5 | M1 of design-v8.7 §14, open one project: the v8 project files, project open and init, and `benchhand mcp` with the read tools | `docs/phases/phase-1.md` | `rc5`: from installed wheels, a scripted stdio client starts `benchhand mcp`, gets the bootstrap instructions and lists the M1 `mcp` view with the bundled schemas. It opens a copy of `lamp-fdm` through `project.open` and its `init` action, gets `env.doctor` as `flow.guide`'s next action and reads a part through `record.read`. End of input ends the server with exit 0. Its owner scenario, `gate-m1`, is the M1 gate on the owner's private `gate-test` record, which the lead runs from the installed wheels | *rc.5 was not tagged on its own. rc.6, which the owner signed off on 2026-12-24, is the first candidate cut after rc.4, so its tree carries M1 too: the `rc5` acceptance runs in its gate, and `m1_gate` passed on the lead's `gate-test` in M2.R's verification (`docs/phases/phase-2.md`).*
| rc.6 | M2 of design-v8.7 §14, save twice and diff: the git store, named saves, the machines, the save checks, restore over write plans, decisions, and the version and write tools over `benchhand mcp` | `docs/phases/phase-2.md` | `rc6`: from installed wheels, `benchhand mcp` on a copy of `lamp-fdm` creates the printer through the guided `machine.new` and saves 0.1.0. It changes a parameter and a machine field and saves 0.1.1. It lists and diffs the two, and 0.1.1 against `@working` after an unsaved edit. It writes a proposed decision and restores 0.1.0. It approves a decision and retitles another that `spec.md` links to. A restore killed with SIGKILL is finished by `write.replay` with `resume`, and a copy of it by `abort`. Its owner scenario, `gate-m2`, runs the same flow on the owner's private `gate-test` record, from the installed wheels *Its tag `rc/v0.3.0-rc.6` was cut on 2026-12-24, but its release run failed on two release-only checks (#1196), so nothing was published; M2 is re-cut as rc.7.* |
| rc.7 | M2 again: rc.6's tree with the two release-only fixes of #1196 (the owner's choice, 2026-12-24). M3 moved to rc.8, M4 to rc.9, M5 to rc.10 and the eval round to rc.11 | `docs/phases/phase-2.md` | `rc6`, as for rc.6, with the owner scenario `gate-m2` *Its tag `rc/v0.3.0-rc.7` was cut on 2026-12-24, but its release run failed twice on one test's time limit under coverage (#1212), so nothing was published; M2 is re-cut as rc.8.* |
| rc.8 | M2 again: rc.7's tree with #1212's split of the contract-agreement test (the owner's choice, 2026-12-24). M3 moved to rc.9, M4 to rc.10, M5 to rc.11 and the eval round to rc.12 | `docs/phases/phase-2.md` | `rc6`, as for rc.6 and rc.7, with the owner scenario `gate-m2` |
| rc.9 | M3 of design-v8.7 §14, build a saved version: the job directory, the build job and the `jobs.*` tools, the expected set and `checks.json`, the part cache, the process plugins with the print-file readback, the joint sweep and the static analysis, over `benchhand mcp`. M4 is rc.10, M5 rc.11, M6 rc.12 and the eval round rc.13 | `docs/phases/phase-3.md` | `rc9`: from the release tooling's wheels, installed outside the checkout, `benchhand mcp` on a copy of `lamp-fdm-fea` creates the printer, saves 0.1.0 and builds it with `model.build` as a job. The job directory holds the receipt, `checks.json` and every planned output, with each made part's print files read back, each joint swept and the base plate's load case analysed, or the documented `unknown` where this host lacks lib3mf, gmsh or ccx. After a change to `spec.md` alone, 0.1.1's build reuses the parts from the part cache; after LMP-0004's `shade_wall` goes from 2.4 to 3.0 mm, 0.1.2's build rebuilds LMP-0004, and also LMP-0001 on a host without gmsh and ccx, whose load case has no part key there. Wherever lib3mf is installed, LMP-0004's print readback is `unknown` with `readback.not_compared` at the fixture's 2.4 mm wall, where its rim torus's mesh lies past the reach (`bhn-iradr`), and passes at 3.0 mm, where the bound holds every face of it, its shade's B-spline and revolution faces too (`bhn-l0vrv`). `flow.guide` follows each build. The smoke turns `kernel-tools` on in the installed copy of `flags.yaml`, since the shipped one leaves `model.build` off (`bhn-ir1q2`). Its owner scenario, `gate-m3`, runs the same flow on the owner's private `gate-test` record, from the same wheels. That record's parts are STEP imports (`bhn-jathi`) with no load case (`fea.no_load_case`) |

`release-gate.toml` lists rc.1 to rc.13, each with its cut bead (rc.1 `bhn-ol7o`, rc.2 `bhn-gqey`, rc.3 `bhn-wguv`, rc.4 `bhn-bn3w.2`, rc.5 `bhn-0lyy`, rc.6 `bhn-nc2h`, rc.7 `bhn-bn3w.7`, rc.8 `bhn-bn3w.8`, rc.9 `bhn-2hx1`, rc.10 `bhn-bn3w.10`, rc.11 `bhn-bn3w.11`, rc.12 `bhn-bn3w.12`, rc.13 `bhn-bn3w.3`), all under the epic `bhn-bn3w`. rc.10 is M4, rc.11 M5, rc.12 M6 and rc.13 the first eval and fuzz round of spec 017. From rc.10 on, the phase summary and the acceptance command are empty, which means not set yet. The gate fails every tag that covers such a candidate: its own tag, each later candidate's and `v0.3.0`. A run without a tag lists what each one lacks. The lead sets both, and adds the acceptance command to the gate, with that candidate's first work. Each later candidate is one review gate of the design plan, and a phase may hold more than one.

## Prerequisites

The repository needs these settings before the first candidate tag. They are repository settings, so the owner makes them.

- **A tag ruleset nobody can bypass, on the release tags.** Publication requires it. The repository's ruleset is `release-tags` (id 28763779): target tags, enforcement Active, include `refs/tags/rc/v*` and `refs/tags/v*`, no exclusions, no bypass actors, and the rules Restrict updates and Restrict deletions. A release workflow checks where the tag points and then publishes, in two API calls. Only a ruleset that nobody can get around keeps the tag on the validated commit between them. So `release.yml` runs the gate's ruleset check against the live API right before it publishes a release of either kind, and it publishes nothing unless the check exits 0. The check accepts only that known-safe shape, and an exclusion fails it, as does a bypass actor in a bypass list the API returns (see [the tag ruleset](readiness-gate.md#the-tag-ruleset)). CI does not verify bypass actors; the repository admin keeps the `release-tags` ruleset's bypass list empty (owner decision 2026-12-04). The API returns that list only to a token that can administer the ruleset, and the workflow's `GITHUB_TOKEN` can't, so the check reports it as not checked rather than empty. The ruleset step needs only the Metadata read permission, which every `GITHUB_TOKEN` has, and no secret. `task release-gate` runs the same check: exit 1 when no tag ruleset has the shape, exit 2 when it can't read the rulesets.
- **Pages deployments from `v*` tags.** The `github-pages` environment must allow them ([release-docs.yml](../../.github/workflows/release-docs.yml)): a published `v*` release's `release` event deploys from its tag. That workflow deploys from a stable tag only.
- **The release app's credentials.** [release-please.yml](../../.github/workflows/release-please.yml) mints a GitHub App token from the variable `RELEASE_APP_CLIENT_ID` and the secret `RELEASE_APP_PRIVATE_KEY`. Both are set at the organization level, with a third variable, `RELEASE_APP_BOT_LOGIN`, which holds the app's bot login, `<app-slug>[bot]` (the slug is on the app's settings page). `release.yml`'s `release-rc` job adopts a draft only when that login made it, and fails when the variable is unset. The app needs Contents and Pull requests read and write. With `GITHUB_TOKEN`, CI would not run on the release PR, and the tag would not start `release.yml`. The `release-tags` ruleset restricts only updates and deletions, so the app can create the tag.
- **Conventional Commit titles that govern the history.** release-please reads only Conventional Commits on `main`. `pr-title.yml` fails a title that isn't one, but a failed check blocks a merge only when it is required, and the title becomes the squash subject only when the repository says so. The ruleset can't require `pr-title / check`: the title check doesn't run on a merge queue entry, so a queue that required it would wait for it forever. `delivery_land` (`requireGreenChecks`) requires it on the head it enqueues instead. The owner sets the other two things: allow squash merges only, and set the squash commit title to the pull request title (`PR_TITLE`). Put a hold on a label.
- **Immutable releases**, required. They are on for `benchhand/benchhand` (set 2026-12-23). With them, nobody can change a published release's assets after the PyPI job compared them with the files it uploads. The workflow doesn't read the repository's setting, because that call needs admin access and the job's token has none. It checks the published release instead: the readback after publication and the PyPI job's check each require the release's `immutable` to be `true`. GitHub may set it a moment after publishing, so each check reads the release up to five times, two seconds apart, before it fails. A repository without the setting stops there, before anything goes to PyPI. Every asset goes onto the unpublished release, and nothing adds or replaces an asset after it is published, so the workflows work with the setting on.

## What a candidate needs

Before release-please tags `rc/vX.Y.Z-rc.N`, `task release-gate -- rc/vX.Y.Z-rc.N` must exit 0 on the release PR's head. In order:

1. Every bead labelled `release:X.Y.Z` and `rc.N` is closed, except the candidate's cut bead, "Cut X.Y.Z-rc.N".
2. The phase summary of the candidate is merged: `docs/phases/phase-N.md`, as the design plan's Steps describe.
3. The candidate's acceptance tests exist, carry its marker, and pass. pytest exits 5 when a marker selects no test, and the gate counts that exit as a failure.
4. The owner scenario of each candidate that names one (`owner_scenario`) passes, on the owner's record. The record is private, so the lead names it in the environment the scenario reads, such as `BENCHHAND_GATE_TEST` for rc.5 and rc.6.
5. The owner signed off every earlier candidate. rc.1 needs no sign-off.
6. The tag ruleset of [Prerequisites](#prerequisites) has the known-safe shape.

## Cut a candidate

Nobody pushes a candidate tag by hand. On each push to `main`, release-please (`.github/workflows/release-please.yml`) keeps one release PR open on the branch `release-please--branches--main--components--rc`. It is titled `chore: release X.Y.Z-rc.N`, and it adds that candidate's changelog to `CHANGELOG.md` and its version to the manifest. Merging the PR cuts the candidate. Merge it at the candidate's review gate, so don't merge it early. The owner granted agents tagging and releasing on 2026-12-06, so the lead may merge it.

1. At the gate, the lead checks out the release PR's head and runs the gate on it. That commit's parent must be the tip of `main`:

   ```sh
   task release-gate -- rc/v0.3.0-rc.2
   ```

2. The release PR is squash-merged.
3. release-please tags the merge commit `rc/v0.3.0-rc.2` and creates an unpublished prerelease on that commit, with the changelog as its body.

A candidate is cut only by merging the release PR. A tag pushed by hand has no release-please release, so the workflow below fails its `release` job with `no release-please draft for <tag>; cut candidates by merging the release PR`, and it creates no release. The owner granted agents tagging and releasing on 2026-12-06, so the lead may merge the release PR. The owner's sign-off still gates the next candidate.

The release workflows run no tests. Pull request CI and the merge queue test every commit of `main`, and `task release-gate` is the lead's local milestone gate before a cut, not a workflow step. The tag run checks that the commit passed the merge queue, builds, installs the wheels and publishes.

The tag starts `.github/workflows/release.yml`, the one workflow of both tag kinds. For a candidate:

1. `validate` first checks out the event's commit and, for a pushed tag, requires that commit to be on `main`, which it checks against the exact ref `refs/remotes/origin/main`, so a tag named `origin/main` can't stand in for it. release-please tags the merge commit on `main`, so no other branch is accepted. It uses git only, so no checked-out code runs before the commit is known to be on `main`. It then parses the tag, derives the Python version and outputs the tag's kind, here `rc`. Every later job runs only for its kind, so a kind that is neither `rc` nor `stable` runs nothing after `validate`. It then runs `python -m release_gate check-config <tag>`, on a dispatch run too: the gate's two items that run no command, which need the tag to name a configured candidate with its phase summary and acceptance command. For a pushed tag it next asks the API that the tag points at the push event's commit, `github.sha`. Last, for a pushed tag, it checks that a successful `merge_group` run of `ci.yml` exists for the commit. `ci.yml` has no `push` trigger, and the commits of `main` are the merge queue's merge-group commits, so that run is the evidence that CI ran on the commit. The check finds a successful workflow run. It doesn't prove how the commit landed. If the queue's `ci` run ended red while `check` passed through a retried shard, re-run that run's failed jobs before tagging. A dispatch run has no ancestry or merge-queue check and publishes nothing. `github.sha` is the commit the tag pointed at when it was pushed, and it stays fixed for the run. Every checkout in the run takes that default commit. None takes a commit handed on as an input or a job output, which CodeQL counts as untrusted. Each job of `release.yml` checks that `HEAD` is `GITHUB_SHA` after its checkout. `validate` still outputs that commit as `sha` for the release job's API calls.
2. `build` stamps the version and builds every wheel and sdist with `uv build --all-packages`. It then builds each PyPI project that is a uv project of its own, such as a provider outside the workspace, from its folder and at its own version (see [PyPI](#pypi)). Four of them are the built-in providers `benchhand-flatmat` (sheet-flatmat), `benchhand-solver-calculix`, `benchhand-topopt-scikit` and `benchhand-dynamics-mujoco`: each lives outside the workspace and keeps a version of its own (its folder's `pyproject.toml`). The stamp pins each one's wheel, and the two benchhand wheels it needs, by their sha256 in that provider's built-in lock. `check-dist` then fails unless the directory holds one wheel and one sdist of each workspace package, each at the tag's version, each pinning the other workspace packages to that version, and one of each project built from its own folder, at its own version. It also fails unless the built `benchhand-core` wheel's manifest and lock of each of the four pin the built wheels. When a provider's project is on the tree, a manifest or lock missing from the source or from that wheel fails it too, and names the file. `check-pypi` then fails a file of a project that isn't one of benchhand's PyPI projects, so a new package is caught at its first candidate, before a stable release needs it. It also packs the published schemas into `benchhand-schemas-vX.Y.Z.tar.gz` (here `vX.Y.ZrcN` for a candidate), laid out as the site serves them, with a `SCHEMAS-SHA256SUMS` file. The merge queue's `ci` run has checked that they are the generated ones.
3. `smoke` installs the built wheels of the workspace packages with the command from [Install a candidate](#install-a-candidate) and checks that `benchhand version` prints the tag's version. A provider built from a folder of its own runs in an environment the provider host builds for it, so it isn't installed here. It runs no test.
4. `release-rc` runs for a candidate tag only. It attests the build provenance of every wheel, sdist and the schema archive (`actions/attest`) and writes `SHA256SUMS` for the wheels and sdists. It asks the API where the tag points (`python -m release_gate check-tag-target`) and stops unless that is still the validated commit. Then it looks up the releases of the tag, the only lookup by tag. release-please creates the tag first and the release after it, so when the tag has no release yet the job looks again, four times over about 30 seconds. If a list request fails, the job stops. If no release appears, it fails with `no release-please draft for <tag>; cut candidates by merging the release PR`, and it never creates a release. It adopts exactly one release of the tag, and only an unpublished one whose `target_commitish` is the validated commit and whose author is the release app's bot login (`RELEASE_APP_BOT_LOGIN`). Then it puts the install notes, between `<!-- benchhand:install-notes -->` and `<!-- /benchhand:install-notes -->`, in that release's changelog body (`PATCH`), replacing a block a failed earlier run left, so a rerun never doubles them. Two releases of the tag, or one that is published, on another commit or by another author, fail the job. It keeps the release's id. Every later step works on that id and never looks the release up by its tag again, so another release of the same tag can't take its place. It uploads every asset to that id and runs the ruleset check (`python -m release_gate check-rulesets`). Then it asks the API again where the tag points. It reads the release by its id, which must still be the unpublished release of this tag, on the validated commit, with exactly the built assets. No name may be extra or missing. Each asset's `digest`, the sha256 GitHub computed at upload, must equal the sha256 of the file this job uploaded. An asset without a digest fails. Only then does it publish that id (`PATCH /repos/{owner}/{repo}/releases/{id}`, `draft=false`, `prerelease=true`), so a prerelease flag flipped in between can't publish a full release. It then reads the release by its id once more: it must be published, a prerelease, of this tag, with the same asset digests. On any difference the job fails and deletes nothing.
5. `pypi` runs as for a stable release (step 5 of [Cut a stable release](#cut-a-stable-release)), in the same `pypi` environment, after `release-rc` published the prerelease. Two things differ. The release it checks must be a prerelease, immutable and with exactly the built wheels and sdists. Its inventory check is the build's, `check-pypi` without `--complete`: each file must be a wheel or an sdist of a benchhand PyPI project at its expected version, but not every project need be there. While `benchhand-celcheck` is build-only no tag builds it, and `--complete` would name it as missing, so a candidate uploads the projects it built and `pypi-confirm` checks exactly those. The environment waits for the owner's approval before the job starts. Once it is approved, the workspace packages go to PyPI as prereleases (`0.3.0rcN`), and the providers and other projects of their own as full releases at their own versions (see [PyPI](#pypi)). A candidate whose `pypi` job didn't succeed can't be promoted to a stable release (see [Cut a stable release](#cut-a-stable-release)).

### The order of the assets

Every asset goes on once, before publication, and nothing replaces one afterwards:

1. `build` writes `SCHEMAS-SHA256SUMS` beside the schema archive. `release-rc` writes `SHA256SUMS` for the wheels and sdists. The two manifests have different names, so neither overwrites the other.
2. `release-rc` adopts release-please's unpublished release and uploads each of them to its id.
3. The candidate is then published by a `PATCH` of that id with `draft=false` and `prerelease=true`, after its asset digests match the uploaded files.
4. `release-docs.yml` runs on a published `v*` release only, so not on a candidate. It checks that the release carries the schema archive and that it matches `SCHEMAS-SHA256SUMS`. It has `contents: read` and uploads nothing.

With immutable releases on, a published release takes no new asset, so this order is the only one that works. A second upload with `--clobber` would fail there, and without them it would replace a checksum file that users verify against.

A candidate's release notes are release-please's changelog since the previous candidate, followed by the install pointer. The changelog lists the `feat`, `fix`, `perf` and `refactor` commits. It hides `docs`, `chore`, `test`, `ci`, `build` and `style`, and it skips any other type. The phase summary remains the record of what the candidate holds.

## Install a candidate

Before you install a candidate over an earlier build, read the [upgrade notes](upgrade-notes.md).

Pip and uv skip prereleases unless asked, so a candidate's workspace packages (`0.3.0rcN`) are always opt-in. The providers and other projects of their own are not: they keep their own versions, so once the owner approves a candidate's PyPI upload (rc.10 on) they are on PyPI as full releases, and a plain install picks them up (see [PyPI](#pypi)). rc.1 to rc.9 are on no index. These steps install any candidate from its GitHub prerelease. Download the wheels, verify one, and install every workspace wheel by path:

```sh
gh release download rc/v0.3.0-rc.1 -R benchhand/benchhand -p '*.whl' -D bh-rc1
gh attestation verify bh-rc1/benchhand-0.3.0rc1-py3-none-any.whl -R benchhand/benchhand
cd bh-rc1
uv tool install --python 3.12 ./benchhand-0.3.0rc1-py3-none-any.whl \
  --with ./benchhand_core-0.3.0rc1-py3-none-any.whl \
  --with ./benchhand_contracts-0.3.0rc1-py3-none-any.whl \
  --with ./benchhand_provider-0.3.0rc1-py3-none-any.whl
benchhand version
```

These commands are for a candidate published after the repository swap. GitHub built and attested rc.1 to rc.4 in `benchhand/benchhand-next`, so their provenance names that repository, and the redirect from the old name doesn't change it. Verify such a wheel against the repository that signed it: `gh attestation verify bh-rc1/benchhand-0.3.0rc1-py3-none-any.whl -R benchhand/benchhand-next` (or `--signer-repo benchhand/benchhand-next`). The download takes the repository's current name, as above. As of 2026-12-21 this follows from how attestations work. Nobody has smoke-tested it on a real pre-swap wheel.

To run it once without installing, use `uvx --python 3.12 --from ./benchhand-0.3.0rc1-py3-none-any.whl` with the same `--with` options, followed by `benchhand version`.

The `benchhand_flatmat`, `benchhand_solver_calculix` and `benchhand_topopt_scikit` wheels aren't installed with the others. Each is a provider that runs in an environment of its own, which the host builds from its lock. That lock pins it, `benchhand-contracts` and `benchhand-provider` by the sha256 of each candidate wheel. For rc.1 to rc.9 no index has them, so point the host at the download folder before the first call that starts the provider. From rc.10 on the same pinned wheels are on PyPI once the candidate's upload is approved, but an install without the folder is untested, so set it for every candidate:

```sh
export BENCHHAND_WHEELHOUSE="$PWD"   # bh-rc1, the folder of the downloaded wheels
```

The environment build passes `BENCHHAND_WHEELHOUSE` to `uv pip sync --require-hashes` as `--find-links`, so each pinned wheel comes from there and every other pin from the index. A relative path is taken from the working folder. Each wheel must have the sha256 its pin names, so the folder can't change what is installed. For rc.1 to rc.9, without the variable, the build of each of these environments fails with `No solution found` for `benchhand-contracts`.

The kernel providers, kernel-cadquery and kernel-build123d, ship in the `benchhand_kernel` wheel, each manifest with its lock, and the wheel registers both under the `benchhand.providers` entry point. Install it with the others, with the SDK its part models import (`--with ./benchhand_kernel-0.3.0rc1-py3-none-any.whl --with ./benchhand_sdk-0.3.0rc1-py3-none-any.whl`), and the host discovers both. Download the release's `SHA256SUMS` into the same folder too (`gh release download rc/v0.3.0-rc.1 -R benchhand/benchhand -p SHA256SUMS -D bh-rc1`), and set `BENCHHAND_WHEELHOUSE` to that folder as above.

A lock inside the `benchhand_kernel` wheel can't hold that wheel's own sha256. So it pins `benchhand-contracts`, `benchhand-kernel`, `benchhand-provider` and `benchhand-sdk` at the release version with the empty file's sha256. For the two manifests the installed `benchhand_kernel` ships, and no copy of them, the host gives each of those pins the sha256 of the wheel of that name and version in `BENCHHAND_WHEELHOUSE`. It does so only once `SHA256SUMS` there lists the same sha256 for that wheel. Without the folder, the `SHA256SUMS` or a matching wheel, the provider doesn't start, and the build failure names what is missing (lead rulings of 2026-12-23 and 2026-12-24, bhn-qhi2r).

Pass every workspace wheel by path. With only the `benchhand` wheel, uv looks for `benchhand-core==0.3.0rc1` on PyPI, where no package has that name. A package published there under that name would be installed in its place. A path requirement outranks an index, so the `--with` options rule that out. No `--prerelease allow` is needed either: the versions are pinned exactly.

rc.1 has no record command beyond `record migrate`, which stays off. Builds after rc.1 remove it (2026-12-21, bhn-g4zs0), so they have no `record` command; rc.1 itself still ships it. The Phase 0 and 1 gate ran `validate()` and `assess()` through the Python API, and rc.1's acceptance (`tests/test_acceptance_rc1.py`) runs `migrate()` and `validate()` the same way. To validate a copy of a record, run the same call in the tool's environment. It prints the findings, one per problem:

```sh
uvx --python 3.12 --from ./benchhand-0.3.0rc1-py3-none-any.whl --with ./benchhand_core-0.3.0rc1-py3-none-any.whl \
  --with ./benchhand_contracts-0.3.0rc1-py3-none-any.whl --with ./benchhand_provider-0.3.0rc1-py3-none-any.whl \
  python -c 'import sys; from pathlib import Path; from benchhand_core.record.validate import validate; print(validate(Path(sys.argv[1])))' ~/copy-of-project
```

## Cutover

As of 2026-12-21, the repository renames run after the rc.4 release run finishes, and the rename PR lands straight after them. Between the renames and that PR, nobody cuts a release and no CI runs on an old ref. Old `main` and the pre-swap candidate refs still pin the prototype lookup to `benchhand/benchhand`, which is the rewrite after the swap. Rerunning a pre-swap tag does not use the corrected pin. Open PRs merge `main` after the rename PR lands.

## Sign off a candidate

The sign-off is the design plan's review gate. The candidate's cut bead stays open until the owner has done the following:

1. Read the phase summary that the candidate shipped.
2. Installed the candidate's wheels as above and run them against a copy of a real record (a copy of `benchhand-test-project`), with the commands the summary lists.
3. Approved the candidate. The lead then records the approval in `tools/release/release-evidence.toml`, which git ignores, and closes the cut bead with the same link:

```toml
[[sign-off]]
candidate = "rc/v0.3.0-rc.1"
approver = "sjors"
date = 2026-12-10
evidence = ["https://github.com/benchhand/benchhand/pull/190#issuecomment-1"]
```

The next candidate's gate reads the file, so rc.N+1 can't be cut before rc.N is signed off. The file stays out of the tree: a committed sign-off would change the tree that a stable tag must share with its candidate. For rc.1 to rc.12, work for the next candidate may wait on a branch, but it doesn't merge before the sign-off (design plan, Steps).

From rc.13 on, the eval and fuzz rounds of spec 017 turn each candidate's findings into the next one's fixes (FR-044). Reviewed fixes merge to `main` while candidate N's sign-off is pending. The sign-off still gates the next tag and the stable promotion: rc.N+1 isn't cut, and no stable tag is made, until the owner has signed off rc.N. The gate already reads the sign-off before each cut, so nothing in it changes.

## Check without publishing

Run `release.yml` from the Actions tab (`workflow_dispatch`). Pick the ref, and give a tag name that sets the version, a candidate's or a stable one: it need not exist. The run validates, builds, checks and installs the wheels, and publishes nothing. It runs no tests. The provenance rule accepts push runs only, so a dispatch run never proves a candidate.

## Stable releases

A stable release promotes a candidate that passed. It ships that candidate's tree at the version `X.Y.Z`, and no workflow change, fix or other commit comes in between. release-please stays in candidate mode ([ADR-0027](../adr/0027-release-please.md)): it makes no release PR and no draft for a stable tag.

### Cut a stable release

1. The owner signs off the last candidate, `rc/vX.Y.Z-rc.N`.
2. On that candidate's commit, `task release-gate -- vX.Y.Z` must exit 0. It checks a stable tag in full: every `release:X.Y.Z` bead is closed except those in `allowed_open`, no `stub` bead of the release is open, and the owner signed off every candidate.
3. The lead or the owner tags that commit and pushes the tag with their own credential: `git tag vX.Y.Z <commit>`, then `git push origin vX.Y.Z`. A push made with a workflow's `GITHUB_TOKEN` starts no workflow. The `release-tags` ruleset restricts only updates and deletions, so the tag can be created, and from then on it can't be moved.

The tag starts [release.yml](../../.github/workflows/release.yml):

1. `validate` is the job a candidate runs: it checks that the commit is on `main`, that the tag's release configuration is complete, that the tag points at it and that a successful merge-queue run of `ci.yml` exists for it, and outputs the kind `stable`.
2. `build` and `smoke` are the jobs a candidate runs, at `X.Y.Z`. Like the candidate's run, this run tests nothing: CI and the merge queue test every commit, and the provenance rule below requires a candidate with this tree whose run passed.
3. `provenance` runs beside them, for a stable tag only (`release-provenance.yml`, backed by `python -m release_gate check-stable`). It requires all of these:
   - The stable tag still points at the commit being checked.
   - A tag `rc/vX.Y.Z-rc.N` of the same version exists, and its tree equals the stable tag's tree. A squash merge keeps a tree.
   - A push run for that candidate tag, at that commit, finished with success, of `release.yml` (rc.10 on) or of `release-candidate.yml`, which built rc.1 to rc.9 and is gone. Runs of other workflows, other events, other refs or other commits don't count, and neither does a `release.yml` run on a stable tag. The rule lists the repository's runs at the commit and keeps those two files' runs, so this checker still finds the deleted file's runs: before the cutover the repository-level list showed rc.9's run 52369705900. That covers a stable tag whose tree carries this checker, rc.10 or later, which is what 0.3.0's stable tag is expected to promote. A stable tag on an older candidate's tree runs that tree's own workflow and checker, which ask the file-scoped endpoint `actions/workflows/release-candidate.yml/runs`. Whether that endpoint still answers once the file is gone from `main` is not verified. If it doesn't, that promotion is refused, never wrongly allowed.
   - A `release.yml` run proves its candidate only when its `pypi` job succeeded too, as the latest attempt's jobs report it (`actions/runs/{id}/jobs?filter=latest`). The other jobs can all pass while `pypi` is skipped, waits for the owner's approval, or was rejected. So a candidate whose PyPI deployment is pending, rejected or timed out can't be promoted: cut a new candidate instead. A `release-candidate.yml` run had no `pypi` job, and its own success is the proof.

   Verify after cutover: once this workflow change is on `main`, ask `gh api "repos/benchhand/benchhand/actions/workflows/release-candidate.yml/runs?head_sha=<rc.9's commit>&event=push&status=completed"` whether it still lists run 52369705900, and record the answer here. It decides whether a stable tag on rc.9's tree could be promoted.
4. `release` needs `provenance` and `smoke`. Before it writes anything, it checks the exact inventory (`python -m release_gate check-pypi --complete`): every project in [PyPI](#pypi), each with one sdist and at least one wheel at its version, and no other file. A project the build lacks stops the release here, before the unpublished release exists, with a message that names the project and, when the tree has no package of it, says why. Then it writes `SHA256SUMS`, as a candidate's does, and lists the releases of the tag:
   - No release: the run makes one. It attests the files, lists the releases of the tag once more, creates the unpublished release on the validated commit and keeps the id the API returns. It uploads every asset to that id, runs the ruleset check, asks the API where the tag points, and checks each asset's digest against the file it uploaded. Only then does it publish that id as a full release and the latest one (`draft=false`, `prerelease=false`, `make_latest=true`), and it reads the release back by its id once more: it must be that full release, immutable, with the same assets.
   - One published release that an earlier attempt of the run published, when the response to its publication was lost: a rerun takes its id back without writing to it, so `pypi` runs. It does so only when the release is immutable, a full release, on the validated commit (the tag still points there), and carries exactly this run's assets with their sha256 digests. Anything else fails the job and leaves the release for the owner to inspect.
   - An unpublished release, or more than one release: the job fails before it writes anything, and it adopts none.
5. `pypi` needs `validate` and both release jobs. It starts only when the release job of the tag's kind succeeded and the other was skipped (`release` here, `release-rc` for a candidate), and only in `benchhand/benchhand`. It runs in the `pypi` environment and uploads through trusted publishing (`pypa/gh-action-pypi-publish`, with `id-token: write` and no token). It downloads the build's wheels and sdists and first checks two things. The files must be the exact inventory, as the release job checked. They must also be exactly the published release's wheels and sdists, each with the sha256 digest GitHub holds for it, and the release must be immutable. Before the first upload, it asks PyPI's JSON API what it holds of each project's version (`python -m release_gate pypi-plan`). A file PyPI has with the same sha256 stays out of the upload. A file it has with another sha256, or a file of that version that this build lacks, stops the job before anything goes up, and so does an answer it can't read. Only the files PyPI lacks go to the uploader. Last, `python -m release_gate pypi-confirm` asks again: PyPI must hold exactly the release's wheels and sdists, byte for byte. It asks up to six times, ten seconds apart, while a file isn't listed yet, and fails at once on a file with another sha256. An answer that lists a file name twice is one it can't read.

   One `pypi` job runs at a time. The whole job is in the concurrency group `pypi-publish`, which every tag of both kinds shares, and a running job is never cancelled. A project of its own keeps its version from one tag to the next. Without the group, two tags' jobs could both plan the same missing file, and the later one could upload its unique files before it failed on that one. With it, the plan runs right before the upload and sees every file an earlier job uploaded and confirmed. GitHub keeps one waiting job per group, so a third tag that arrives while one job runs and another waits cancels the waiting one. That job uploads nothing, so rerun it.

A dispatch run of `release.yml` takes a tag name of either kind. It builds that version from the ref you pick and installs its wheels and publishes nothing: `provenance`, `release-rc`, `release` and `pypi` don't run.

If a run fails after `release` created the unpublished release and before it published it, that release stays unpublished. An unpublished release is not yet immutable, so delete it by hand, then rerun the workflow. If the publication went through but the job failed after it, rerun the failed jobs: the lookup takes that release back when it is exactly this run's, as above. If `pypi` fails part way, rerun that job: it uploads only the files PyPI still lacks, and a file PyPI holds with other bytes stops it before any upload.

`release-docs.yml` runs the provenance rule on a published `v*` release before it deploys the site, so a release that no candidate proves doesn't get the site. A release published with a workflow's `GITHUB_TOKEN` starts no workflow, though, so the `release` event of a release that `release.yml` publishes doesn't start `release-docs.yml`. The tag push does start it, but that run doesn't deploy the site. Deploying the site for a stable release isn't wired up yet.

### PyPI

These are benchhand's 12 PyPI projects. Each needs the trusted publisher for the repository `benchhand/benchhand`, the workflow `release.yml` and the environment `pypi`. The owner checks that on pypi.org: verify that each existing project's publisher names `release.yml` and `pypi`, and reserve `benchhand-dynamics-mujoco` or add a pending publisher for it. A public 404 for that project says nothing about whether a pending publisher exists. That one publisher serves both tag kinds, because candidates and stable tags both upload from `release.yml`'s `pypi` job. The `pypi` environment has a required reviewer and accepts deployments from the tags `v*` and `rc/v*` only. `PROJECTS` in [tools/release/release_gate/pypi.py](../../tools/release/release_gate/pypi.py) is the one list of them, with the folder each is built from. The build, `check-pypi` and `python -m release_gate pypi-inventory` all read it.

| Project | Folder | Built as |
|---|---|---|
| `benchhand` | `packages/benchhand` | A workspace member, at the release version |
| `benchhand-core` | `packages/benchhand-core` | A workspace member, at the release version |
| `benchhand-contracts` | `packages/benchhand-contracts` | A workspace member, at the release version |
| `benchhand-sdk` | `packages/benchhand-sdk` | A workspace member, at the release version |
| `benchhand-provider` | `packages/benchhand-provider` | A workspace member, at the release version |
| `benchhand-kernel` | `providers/kernel` | A workspace member, at the release version |
| `benchhand-freecad` | `providers/freecad` | A workspace member, at the release version |
| `benchhand-celcheck` | `tools/celcheck` | A uv project of its own, at its own version; build-only until Phase 7, so no release builds it |
| `benchhand-flatmat` | `providers/sheet-flatmat` | A uv project of its own, at its own version |
| `benchhand-solver-calculix` | `providers/solver-calculix` | A uv project of its own, at its own version |
| `benchhand-topopt-scikit` | `providers/topopt-scikit` | A uv project of its own, at its own version |
| `benchhand-dynamics-mujoco` | `providers/dynamics-mujoco` | A uv project of its own, at its own version; its publisher is still to be confirmed (above) |

A folder outside the workspace has a package of its project when its `pyproject.toml` names that project and gives a static version. A `pyproject.toml` that also sets `[tool.benchhand.release] build-only` is build-only: `pypi-inventory` gives it kind `build-only`, not `own`, so neither tag build builds it, `check-pypi` refuses a file of it, and the stable release's inventory check still names it as missing. A candidate's `pypi` job checks its files without `--complete`, so it uploads the projects it built, without celcheck. Keep the workflow's file name and the environment's name, because PyPI matches both. A file of any other project fails `check-pypi`, so nothing is uploaded at all rather than all but that file.

A project of its own keeps its version from one release to the next until its folder bumps it. A candidate uploads it too, at that version, which PyPI lists as a full release, not a prerelease: the first candidate whose upload the owner approves puts that version on PyPI. An unchanged one builds the same bytes, so the PyPI check skips it. A change to its code without a version bump gives other bytes under a name PyPI already holds, which stops the upload before any file goes up.

### Known gaps

- Four projects have no package on `main` yet, so a stable release fails the inventory check until they land. That failure is intended for 0.3.0:
  - `benchhand-flatmat`: `providers/sheet-flatmat/pyproject.toml` still names `benchhand-sheet-flatmat`. The rename to `benchhand-flatmat` lands with #1080.
  - `benchhand-solver-calculix`: `providers/solver-calculix` lands with #1073.
  - `benchhand-topopt-scikit`: `providers/topopt-scikit` lands with #1043.
  - `benchhand-celcheck`: `tools/celcheck/pyproject.toml` builds the wheel for the building host's platform with a hatch hook, and CI's `celcheck-wheel` job checks what the wheel and the sdist ship, then installs and runs the wheel (`task celcheck-wheel`). The project is build-only until Phase 7 adds the release's wheel matrix, one wheel per supported target, and its upload.
- GitHub has no conditional publish. The release job reads the draft's assets and then publishes it, in two requests. Someone with write access who edits the draft's assets in between gets a published, immutable release without them. The readback after publication then fails the job, so nothing goes to PyPI, and a rerun refuses that release. Nothing in the workflow enforces a single writer: the maintainers agree that nobody but `release.yml`'s `release` job writes to a stable draft.
- A filename PyPI once held and then deleted can't be uploaded again, and the JSON API doesn't list it. The plan sends it, and the uploader fails on it.
- The build's artifacts are kept for 30 days. A rerun after that has no files to compare, so it fails.

## Later steps

These come with Phase 7. Each needs the `release` job, so the gate and the provenance rule cover it:

- The `benchhand-celcheck` wheel matrix and its publication (see [Known gaps](#known-gaps)).
- GHCR: the OCI image, scanned with `trivy image` before the push.
- The host packages of section 10 of the design plan.

## Maintainer setup

The settings are in [Prerequisites](#prerequisites).
