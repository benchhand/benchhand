---
title: Approvals
description: What needs your approval, how each approval is recorded, and what happens when an approved item changes.
sidebar:
  order: 4
---

Two things in a benchhand project need your approval: a decision, and a release.
The agent asks you for each one and records your answer with your own words.
Only your own answer counts as approval: silence, a preview, a passing check, a successful build or an agent's verdict is none.

## A decision

A decision is one Markdown file, `decisions/DR-nnn-<slug>.md`, with TOML front matter.
[The project layout](/concepts/record/layout/#decisions) describes the file, and the [decision contract](/reference/contracts/project/decision/) lists its fields.

1. The agent writes the decision with `record.write_decision`, always as `proposed`. A call that sets another status is refused with `decision.approval_missing`.
2. It shows you the decision and asks you to accept or reject it.
3. With your answer, it calls `record.approve_decision` with the status, who gave the answer, the channel, and your words. It passes the sha256 of the decision it showed you: a decision edited since then is refused with `decision.stale`, so you read it again.

The approval is written into the decision's front matter as an `[approval]` table, with the time in UTC and where the name came from, `by_source`.
The channel is `chat` for an answer you gave in the conversation.

A decision changed after its approval reads as `proposed` again.
So does one whose status differs from the status you approved.
The agent then asks you again.

A decision can name what it `affects`, such as part numbers, requirement ids or `flow` for a move back, and the decisions it `supersedes`.
A later decision supersedes an earlier one, and the earlier file stays.

## Who approved

You don't have to give your name each time. When a call names nobody, the approval takes the name from `name` in the `[user]` table of your own `benchhand.toml`, else from git's `user.name` for the project, and records which one in `by_source` (`config` or `git`). A name the call gives is recorded as `call` and wins over both.
`release.prepare` shows this name as `approver` beside the gate view, so the agent confirms it with you instead of asking.
With no name in either place the approval is refused, and the message names both places to set one.
Only your own file sets `[user]`: a `[user]` table in a project's `benchhand.toml` is ignored with a warning.

## A move back

`flow.loop_back` moves the project back to an earlier stage at any time, with a reason.
It records the move as a proposed decision with `affects = ["flow"]`, and you approve it like any other decision.
It writes the decision and the new stage in `benchhand.toml`, one file after the other.
A call stopped between the two can leave the proposed decision in place while the stage still reads the old one.
The next open reports that as `write.interrupted`, and `write.replay` with resume or abort settles both files: resume finishes the move, and abort removes the decision and keeps the old stage.

## A release

The release approval binds one version, its kept build and the exact release gate view you read.

- `release.approve` takes `view_sha256`, the digest of the view `release.prepare` returned. A view that changed since then is refused with `release.stale`.
- It takes who gave the approval, the channel and your words, and a reason for each result you waive.
- Each waiver names one (check, subject) pair from the `waivable` list of the view: a pair that reads `warn` or `unknown`, or one that a check expected and has no result for. A pair in the `failed` list can't be waived, and an unwaived waivable pair blocks the approval.

The approval is stored with the release until `release.compose` issues it, and then it is part of the release tag's message.
[Versions and the freeze](/concepts/record/versions-and-freeze/#the-release) describes the release calls.

## When an approved item changes

A version is never changed after its save.
A change to the design after you approved a release is a new version, with its own save, its own build and its own release approval.
A part whose inputs haven't changed can reuse its earlier build from the part cache when the cache holds a valid entry for it, so often only the changed parts build again.
