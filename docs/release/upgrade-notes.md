# Upgrade notes

Read these before you install a build over an earlier one. Each note names the change that needs it, and the newest note comes first.

## Review verdicts name their version, and a newer version stops topology runs (0.3.0)

A reviewer's verdict may hold `review`, the saved version it reviewed, the `version_commit` that version's tag names, and `mechanical` or `manufacturing` (`project/decision` 0.5.0, through `record.write_decision`'s `review`, which refuses a version this project didn't save or another commit with `decision.review_unsaved`; `GET /api/decisions` shows it, `serve/decisions` 0.3.0). The critique's move to reconcile now warns until a verdict of each reviewer names the newest version and its commit, so a verdict written before the upgrade, which has no `review`, meets neither condition: write it again with `review` once the reviewer has reviewed the newest version. An earlier build refuses a decision that holds `review`, as its contract is closed.

A `model.build` or `analysis.topopt` of the newest mainline version now cancels this server's running topology runs of older versions, as a build already cancelled older builds. `model.build`'s default `supersede` says so (`model/build` 0.8.0); pass `supersede: false` to keep an older run. A build or run whose start was undetermined and that a later journal access launched is now superseded like any other. A cancelled run publishes no field, and its payload names the newer job in `superseded_by` (`analysis/topopt` 0.2.0), so a reader of a topology payload checks for `superseded_by` before it reads `field`.

## Versions keep docs/, and a release checks review findings (0.3.0)

A save now captures `docs/**`, so the first save after the upgrade of a project that holds a `docs/` folder adds it as a change of plain files. A release then ships those files in its zip, as it ships every source file: keep one out with a `[source] no_redistribute` glob, such as `no_redistribute = ["docs/private/**"]`. A restore of a version saved before the upgrade keeps the `docs/` files in the folder, since that version never held them; `remove_newly_managed` removes them when the user asks. A save also names, in `save.documents_left_out`, each file that looks like a document and that no capture glob takes. Move it under `docs/`, or add a `[source] extra` glob for it.

A decision may hold `findings` and `dispositions` (`project/decision` 0.4.0). `release.approve` refuses a version whose decisions record a finding with no disposition that the user accepted, or with two that differ, with `release.findings_open`. `release.prepare` still returns the gate view, with that code as a warning. A disposition counts only once the user accepts the decision that holds it with `record.approve_decision`. A version whose decisions record neither list is released as before. An earlier build refuses a decision that holds either list, as its contract is closed.

## Approvals record where the approver's name came from (0.3.0)

`release.approve` and `record.approve_decision` may leave out `by`. The tool then records the user's `[user] name` or git's `user.name`, and every approval, whatever named it, now stores `by_source` (`call`, `config` or `git`) beside `by`. `release.approve` with no `by` must echo the approver `release.prepare` returned as `approver`, and is refused with `release.approver_unconfirmed`, writing nothing, when the echo is missing or the name in force has changed since. The contracts that carry the field are `project/decision` 0.3.0 and `store/approval` 0.2.0, and through them `store/release-manifest` and `store/release-tag`.

A reader of this version accepts every record an earlier version wrote. An earlier version doesn't ignore `by_source`: its contracts are closed objects. **Don't go back to an earlier build over a project that holds an approval this version wrote**, or expect these three results there:

- **A decision approved by this version reads as `proposed`.** Its `[approval]` breaks the older contract, so the decision gives `decision.approval_missing` and counts as neither accepted nor rejected. Approve it again with the older build.
- **A pending release can't be composed.** `release.compose` gives `release.record_unreadable`, because the older build can't read `approval.json` or `manifest.json`. Withdraw it with `release.withdraw` and approve it again with the older build.
- **A release tag this version wrote is reported damaged.** `version.verify` gives `release.tag_damaged`, because the tag message repeats the approval. The tag, zip and record stay as they are, and this version reads them again after you upgrade. Nothing recomposes a release tag, so the older build can't clear the report.

Approvals written before this version are unaffected in both directions.

## The feature flags are flags.json, and PyYAML isn't installed (0.3.0)

The shipped feature flags moved from `flags.yaml` to `flags.json` in the installed `benchhand` package, in flagd's JSON format, with the same flags and defaults: `kernel-tools` on, `jobs-start` off (M5.7 slice (g)). No shipped package depends on PyYAML or imports it any more.

- **An upgrade resets both flags to their shipped defaults.** The flags file lives inside the installed package, so any wheel upgrade replaces it, as it always did. An earlier edit to `flags.yaml` doesn't carry over, and nothing converts it: `kernel-tools` is on again and `jobs-start` is off again, whatever you set before. Set each flag again after the upgrade if you want it otherwise.
- **To set a flag after the upgrade,** open `<venv>/lib/python3.*/site-packages/benchhand/flags.json` (or the `benchhand/flags.json` in your checkout's `packages/benchhand/src`) and change that flag's `defaultVariant` to `"on"` to turn it on or `"off"` to turn it off. `kernel-tools` is `"on"` by default; `"off"` hides the `model.*` tools. `jobs-start` is `"off"` by default; `"on"` lists `jobs.start`. Restart `benchhand mcp` to pick it up. The next wheel upgrade resets the file again.
- **PyYAML isn't installed with benchhand.** A script that ran in benchhand's environment and imported `yaml` needs PyYAML installed beside it.

## The prototype layout's storage is gone (0.3.0)

0.3.0 opens only a v8 project, a folder with `benchhand.toml`, whose git repository is its version store. Every command refuses a folder that holds `design/` or `.benchhand/sealed/` with `project.old_layout`, and writes nothing there. The code that read that layout went in M5.7 slice (f): the record store and its journal, the sealed bundles, the object store, staging and the state database.

- **Nothing reads the old machine files.** 0.3.0 neither reads nor deletes `.benchhand/state.sqlite`, `.benchhand/sealed/`, `.benchhand/objects/`, `.benchhand/staging/` or `.benchhand/record-txn/`. Keep a copy of a prototype project for as long as you need it, and run it with the release that wrote it.
- **No upgrade path.** No importer ships: start the design again in a new folder ([J03](../../journeys/J03-prototype-layout/journey.md)).
- **The notes below** about the record transaction, the project lock `.benchhand/lock` and legacy flow state apply only to a release before 0.3.0. Their codes `record.busy` and `record.transaction_unrecoverable` are gone.

## The result-handle cache (0.3.0)

The handle cache is now `.benchhand/cache/handles.sqlite`, inside the project. It is a disposable cache: delete it and nothing but a replay hint is lost.

- **`BENCHHAND_STATE_DIR` no longer moves it.** The variable relocates the logs of calls with no project only. Earlier builds kept the handle rows in the relocated state database, so with the variable set no handle database was written inside the project. Now one is.
- **Handles from before the upgrade read as `handle_unknown`.** The new cache doesn't read the handle rows of `.benchhand/state.sqlite` or of the relocated state database, and doesn't delete them. A call that gave `handle_expired` before can give `handle_unknown` now, and points to `flow.guide`. No saved record is touched.

## Legacy flow state (security cut S26)

The settler for legacy flow state is deleted. A build after `rc/v0.3.0-rc.3` doesn't read `.benchhand/flow/commits/`, doesn't settle anything, and refuses an interrupted settle's journal entry as `record.transaction_unrecoverable`.

**If a record has legacy `.benchhand/flow/commits/` state, or an earlier settle was interrupted, settle it under `rc/v0.3.0-rc.3` before you upgrade past rc.3.** Only rc.3 settles it. The settler landed with S13 (#263, `a7c0061b`), which is in rc.3 and not in rc.2, so running rc.2 doesn't help.

rc.3 has no CLI or MCP command that reaches the settler, so run its Python entry point on the record, from a directory holding the rc.3 wheels (see [Install a candidate](candidates.md#install-a-candidate)). In fish:

```fish
uvx --python 3.12 --from ./benchhand-0.3.0rc3-py3-none-any.whl --with ./benchhand_core-0.3.0rc3-py3-none-any.whl --with ./benchhand_contracts-0.3.0rc3-py3-none-any.whl --with ./benchhand_provider-0.3.0rc3-py3-none-any.whl python -c 'import sys; from pathlib import Path; from benchhand_core.flow.records import read_evaluation_record; print(read_evaluation_record(Path(sys.argv[1])))' ~/path/to/project
```

A rolled-back journal entry is undone first, and then the settle runs and retires the folder. Before you upgrade, check that neither `.benchhand/record-txn/journal` nor `.benchhand/flow/` is left in the project.

Superseded by security cut S26 (bead bhn-5wqf.26): history of the settler is in [ADR-0026](../adr/0026-threat-model.md), decision 6.4.

## The project lock (slice S5 of the security cut)

Every benchhand step that writes now holds one project lock, `.benchhand/lock` ([ADR-0026](../adr/0026-threat-model.md), decision 5). A record save and a flow write wait for it for up to 10 s. A save that can't get it in that time is refused with `record.busy`; other steps are refused with `storage.busy`. Readers take no lock.

Processes of an earlier release don't use this lock. They use `.benchhand/flow/.lock` and `.benchhand/record-txn/lock`. So one of them could write while a process of the new build writes too.

**Before the first run of a build that contains the project lock, stop every benchhand process of the earlier release.** That means each MCP server and CLI command that runs on any project. You can leave the old lock files in place. The new build doesn't read them.

**Finish or roll back any interrupted record transaction before upgrading to a build containing S9.** A journal over the fixed caps is refused as `record.transaction_unrecoverable`.

**Don't edit the record by hand between an interrupted save of the earlier release and the first save of a build that contains S11.** That first save restores the old journal, `.benchhand/record-txn/journal`, without checking for edits made since. The old format has no record of the new contents, so the check isn't possible. Journals that S11 builds write are checked: a file edited since the interruption gives `record.recovery_conflict`, and the save leaves every file as it is.
