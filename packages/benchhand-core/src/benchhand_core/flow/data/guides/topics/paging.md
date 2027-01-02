<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Paging

Goal: Read a reply that came back in part, and keep long work readable.

## A reply in part

- A reply larger than the result bound comes back in part. It carries a `truncated` handle and a `result.retrieve` next action.
- Call `result.retrieve` with that handle to read the next part, in the result's order, and go on while a part comes back with a handle of its own. A handle lasts at most until the server session ends, and the server's bounded store can drop it sooner; then `result.retrieve` refuses with `envelope.handle_expired`, and you repeat the call that gave the handle. Never read the package source or the store's files instead.
- Read only what the task needs: a `record.read` of one file, or `flow.guide` with `compact` once you have read a stage's steps, keeps a reply under the bound.

## Long work

A build or an analysis runs as a job. Its reply is `pending` with the job's handle: follow it until it ends with `benchhand jobs watch <job_id> &` in the background where you have a shell, never a sleep or a timer, acting on its last line, `job.ended`, not on the launch; or with `jobs.status`. Then read its result with `jobs.result`. Its result may come back in part too.
