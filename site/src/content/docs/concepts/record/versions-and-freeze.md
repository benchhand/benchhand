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

A build of every part doesn't make a kept build by itself.
The build is attached only when its `outputs_present` check passes, backed by its receipt and every output file it lists.
Read the finished job's `attach.outcome`, because only `attached` means this job attached a new build:

- `attached`: this build is now the version's kept build, `refs/benchhand/<project-id>/builds/<version-commit>`.
- `kept`: the version had a valid build already, so that earlier build stays in place and this one was discarded.
- `failed`: the build was recorded under `build-failed/`, which leaves `builds/` free for a retry. A missing output does this, and so does a `[release]` list in `flow.toml` that leaves `outputs_present` out.

A build of some parts, a cancelled build and an attach that stopped carry no `attach`.
[A first part through to STEP](/getting-started/first-part/#build-it) shows the job's files.

## Compare, restore, delete and verify

- `version.list` lists the saved versions, oldest first.
- `version.diff` compares the files of two versions, or of a version and `@working`, the files as they are now, entity by entity.
- `model.diff` compares the geometry of two versions part by part. Each side is a saved version with a whole attached build, such as `0.1.0`, never `@working`. A staged build or a legacy sealed label such as `v1` is refused.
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

1. **`release.prepare`** reads a version and its kept build and returns the release gate view. It writes nothing. The view always evaluates all six release checks: `save_checks`, `build_checks`, `outputs_present`, `requirements_met` for each `must` requirement, `drift_accepted` and `machine_resolved`. A check that `[release]` in `flow.toml` leaves out reads `unknown` with `check.excluded` unless it fails, so leaving a check out never hides a failure. The view lists in `waivable` each (check, subject) pair that reads `warn` or `unknown`, or that a check expected and has no result for (`missing`), and in `failed` each pair that fails. A pair that passes or reads `not_applicable` needs nothing. The view also lists the payload: each file the zip ships from the kept build and the version's source, with its sha256, and in `missing` each source file that `[source] no_redistribute` keeps out. It gives `view_sha256`, the digest of the whole view.
2. **`release.approve`** records your approval of that view: who gave it, the channel, your words, and a reason for each waiver. The agent takes the pairs from the returned `waivable` list and names each waiver by its (check, subject). A pair in `failed` can't be waived, and a waivable pair with no waiver blocks the approval with `release.blocked`. A view that changed since you read it is refused with `release.stale`. The approval is stored under `refs/benchhand/<project-id>/release-pending/<version>`.
3. **`release.compose`** writes the handover zip to `exports/<project>-<prefix><semver>-<sha8>.zip` and creates the tag `release/<prefix><semver>`, whose message holds the approval and the zip's sha256. It reads each payload file from the kept build and the version's tree and checks it against the approved view, then adds `manifest.json` and `okh.toml`. The tag is signed when git has a `user.signingkey`. Without git or a key, the tag is unsigned with the warning `release.unsigned`; a signing that fails is refused with `release.sign_failed`, and the approval stays pending for a rerun.

`release.withdraw` clears an approval that hasn't been composed yet.

The zip holds the approved payload and two files that compose adds:

- the product's STEP AP242 file, and a STEP file for each made part in the product tree;
- the outputs each made part's process declares, such as an FDM part's 3MF and STL print files and `print/hints.json`;
- the bill of materials, the viewer page, the report and the environment lock;
- the version's source files, except those `[source] no_redistribute` keeps out;
- `manifest.json`, the release manifest, which records the payload's entries with their sha256, the approval and its waivers;
- `okh.toml`, derived from that manifest and the `[project]` table of `benchhand.toml`.

`version.verify` on a released version checks the release tag, the zip against the tag's sha256, its `manifest.json` against the tag's approval, and its `okh.toml` against what the manifest derives. It checks each payload entry against the kept build and the version's tree, and that the zip holds exactly those entries and the two added files.
These checks need the issued zip in `exports/`: without it, `zip` and `entries` read `not_assessed`, which isn't a pass.

The contracts of [`release.prepare`](/reference/contracts/release/prepare/), [`release.approve`](/reference/contracts/release/approve/) and [`release.compose`](/reference/contracts/release/compose/) list every field and finding.
