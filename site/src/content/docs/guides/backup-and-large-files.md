---
title: Backups and large files
description: What a backup of a benchhand project must hold, how to make and restore one, and where large build outputs live.
sidebar:
  order: 7
---

A benchhand project keeps some of its state outside the files git tracks.
A backup must hold that state too, or a restored project fails `benchhand verify`.

## Where a project's state lives

| What | Where | In git? |
| --- | --- | --- |
| Saved versions, kept builds, approvals and release tags | the repo's `refs/benchhand/*` and `refs/tags/*` | yes, but a plain `git push` sends no `refs/benchhand/*` ref |
| Large build outputs | `<git dir>/benchhand/<project id>/large/<sha256>` | no |
| The part cache and live-job pins | `<git dir>/benchhand/<project id>/part-cache/` and `pins/` | no |
| Files a write moved aside | `.benchhand/recovered/` in the project folder | no |
| The record of a write that hasn't finished | `.benchhand/tmp/write-*/plan.json` | no |
| Release zips | `exports/` in the project folder | no |
| Caches | `.benchhand/cache/` and `.benchhand/jobs.sqlite` | no |

`<git dir>` is the repo's common git dir, usually `.git` at the repo's root.
Every worktree of the repo shares it.

The caches can be lost: benchhand rebuilds them.
Keep everything else.
A pending `plan.json` matters most: benchhand reads it to finish or undo an interrupted write.

## Large files

A build output of 50 MB or more is a large file.
Benchhand stores it once, as `large/<sha256>` in the project's folder of the git dir.
The build keeps a small pointer in git, with the file's sha256 and size.

- Every worktree of the repo uses the same large files.
  A build made in one worktree can be released from another, and removing that worktree loses nothing.
- A push sends the pointers and leaves the large files in the git dir.
  A clone has the pointers and not the bytes.
- Benchhand deletes a large file only when no ref of the repo names it (a kept build or a pending release) and no running job holds it, and the file is more than a day old.
  The part cache keeps its own copies, so emptying it never deletes a large file.
- `benchhand gc` is the command that deletes them, when you run it (see below).
- A missing large file is reported, never filled in again.
  `benchhand verify` fails the build's `build` check, and `release.compose` refuses with `release.missing_output`, naming the zip entry.

## Free space with `benchhand gc`

Large files and kept build folders only grow until you run `benchhand gc` in the project folder, or anywhere with `--project DIR`.
It is the only command that deletes a large file.

```sh
benchhand gc
```

It takes the project lock, reads every root, and then removes:

- each large file that no ref of the repo names and no running job holds, and that is more than a day old;
- the pins of jobs whose process has ended;
- the state of worktrees that `git worktree remove` or `git worktree prune` deleted, which it names as `worktree.gone_cleared`;
- the part cache's entries past the newest 5 of each part, and its damaged ones.

It prints the count of each, for example `removed 2 large files and 0 stale pins`.
With `--json` it prints the envelope, whose payload holds the same counts.
Run it twice and the second run removes nothing.

`benchhand gc` leaves a running job's folder, `.benchhand/recovered/` and a pending release as they are.
If it can't read a ref, a pin or the `large/` folder, it stops with `gc.root_unreadable` and deletes nothing.
If another benchhand step holds the project lock for more than 10 seconds, it stops with `storage.busy` and deletes nothing.
Run it again once that step ends.
It doesn't run `git gc`.

## Make a backup

1. Close benchhand: stop every agent session that runs `benchhand mcp`, and wait for any build to finish.
2. Copy the whole repo folder, its `.git` included, with a tool that keeps symbolic links as links.

The copy holds the large files, because they're in the git dir.
It also holds `exports/` and `.benchhand/recovered/`, because they're in the project folder.

A copy taken just after a crash is still a good backup.
It holds the record of the write that was cut short, so you can finish or undo that write once you restore the copy.

### With a backup remote

`git push --mirror` to a backup remote sends every ref, `refs/benchhand/*` included.
It leaves out the large files, the release zips and the recovered files.
Copy the project's `large/` folder, `exports/` and `.benchhand/recovered/` separately.
A restore that lacks the large files fails `benchhand verify`.

## Restore a backup

1. Copy the backup into an empty folder.
   Any path works: benchhand records the project's place relative to the repo's root.
2. In the project folder, run:

   ```sh
   benchhand verify
   ```

   Each check of the latest version must pass, and the release's zip must be present.
3. If benchhand reports `write.interrupted`, finish it with `benchhand replay --resume`, or undo it with `benchhand replay --abort`.
   Either way, a file the write moved aside stays in `.benchhand/recovered/`.

`benchhand recovered list` names each file in `.benchhand/recovered/`, with its path and size.
Only `benchhand recovered clear` deletes them, when you run it.
