---
title: Versions and the freeze
description: How a version is saved, built and verified, what the design freeze is, and how a release is approved and issued.
sidebar:
  order: 3
---

A version is a commit of the project's source files under a git tag.
A build of a version is kept beside it in git, and a release is a zip of one kept build with a tag of its own.
[The project layout](/concepts/record/layout/) lists where each of them is kept.

## Save a version

`version.save` captures the project folder as a named version, such as `0.1.0`, and tags it `v0.1.0`.
The tag's prefix is `[git] tag_prefix` in `benchhand.toml`, `v` by default.
Without a `version`, the save takes the suggested one: the latest saved version, bumped by the largest change since it.
A version the agent names must be a valid semver above the latest one.
The [`version.save` result](/reference/contracts/version/save/) gives the tag, the commit and the bump with its reasons.

The save also runs the save checks that `[save]` in [`flow.toml`](/reference/contracts/project/flow/) lists, such as `schema` and `references`.
They record their findings and never block the save.
A save of a project that hasn't changed since the latest saved version is refused with `save.no_change`, and no version is made.

The agent passes a new ULID as `op_id` for each save.
A retry with the same `op_id` after a lost reply returns the first reply and makes no second version.

## Build a version

`model.build` builds a saved version, never the working tree.
It runs as a job in `.benchhand/tmp/job-<ulid>/`, and the job's `checks.json` holds one result for each check the build expects.

A build of every part is then attached to its version.
The finished job's `attach.outcome` says what happened:

- `attached`: this build is now the version's kept build, `refs/benchhand/<project-id>/builds/<version-commit>`.
- `kept`: the version had a valid build already, so this one was discarded.
- `failed`: the build was recorded under `build-failed/`, which leaves `builds/` free for a retry.

A build of some parts, a cancelled build and an attach that stopped carry no `attach`.
[A first part through to STEP](/getting-started/first-part/#build-it) shows the job's files.

## Compare, restore, delete and verify

- `version.list` lists the saved versions, oldest first.
- `version.diff` compares two versions, or a version and `@working`, the files as they are now, entity by entity. `model.diff` compares their geometry part by part.
- `version.restore` puts the project's files back as a version holds them. It first keeps a copy of each file it changes, so nothing in the folder is lost.
- `version.delete` deletes a version's tag and its kept build, and keeps a tombstone so no later save takes the name. A released version can't be deleted.
- `version.verify` checks a version against what its save and build recorded: its manifest against its tree, its machine snapshots, its kept build, and, once it is released, its release tag and zip.

`benchhand versions`, `benchhand diff` and `benchhand verify` do the same from the shell.

## The design freeze

`design_freeze` is a stage of the flow, not a record.
In it the agent shows you the reconciled design, its checks and its open findings, and asks whether it is ready for release.
Only after you agree does it call `flow.advance` to move to `release`.

Nothing is written as a freeze.
What binds the released configuration is the release approval below: it names one version and its kept build, and the release is composed from exactly those.
A change after that is a new version, which needs its own build and its own release approval.

## The release

A release takes three calls, and only the second one needs you.
Each runs at any stage of the flow.

1. **`release.prepare`** reads a version and its kept build and returns the release gate view. It writes nothing. The view lists each release check that `[release]` in `flow.toml` names, with the results it covers: `save_checks`, `build_checks`, `outputs_present`, `requirements_met` for each `must` requirement, `drift_accepted` and `machine_resolved`. It sorts every result that isn't a pass into `waivable`, each one that reads `warn` or `unknown`, and `failed`, each one that fails. It lists every file of the zip with its sha256, and gives `view_sha256`, the digest of the whole view.
2. **`release.approve`** records your approval of that view: who gave it, the channel, your words, and a reason for each waiver. Each waiver names one waivable result. A result that fails can't be waived, and a waivable result with no waiver blocks the approval with `release.blocked`. A view that changed since you read it is refused with `release.stale`. The approval is stored under `refs/benchhand/<project-id>/release-pending/<version>`.
3. **`release.compose`** writes the handover zip to `exports/<project>-<prefix><semver>-<sha8>.zip` and creates the tag `release/<prefix><semver>`, whose message holds the approval and the zip's sha256. It reads every file from the kept build and the version's tree and checks it against the approved view. The tag is signed when git has a `user.signingkey`, and otherwise it carries the warning `release.unsigned`.

`release.withdraw` clears an approval that hasn't been composed yet.

The zip holds:

- the product's STEP AP242 file, and each made part's STEP file;
- the print files, as 3MF and STL;
- the bill of materials, the viewer page and the report;
- the source files of the version and the environment lock;
- `manifest.json`, with the sha256 of every other file.
`version.verify` on a released version checks the release tag, the zip against the tag's sha256, and each file in the zip against the manifest.

The contracts of [`release.prepare`](/reference/contracts/release/prepare/), [`release.approve`](/reference/contracts/release/approve/) and [`release.compose`](/reference/contracts/release/compose/) list every field and finding.
