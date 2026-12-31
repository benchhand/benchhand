---
title: A first project
description: Start a benchhand project, see how the server guides the agent, and look at the files it keeps.
sidebar:
  order: 2
---

A benchhand project is a folder that holds a `benchhand.toml` with a project id in its `[project]` table.
The folder's git repository stores the project's versions.
You describe what you want to your agent, and the benchhand server gives the agent the steps of each stage.

## Start a project

Open your agent host in the folder for the project, and ask the agent to start a design, for example:

> Start a benchhand project for a wall bracket that holds a 2 kg shelf.

`benchhand mcp --project DIR` starts the server on a folder that already holds a `benchhand.toml`, and refuses a folder without one.
Without `--project`, the server starts with no project bound and binds one as soon as it finds one:

- When the agent host gives the server client roots, the one root folder that holds a `benchhand.toml` binds. When several do, the one that is the server's working directory binds, and when none of them is, none binds.
- When no root holds a project, or the host gives no roots, the working directory binds if it holds a `benchhand.toml`.
- Otherwise the session stays unbound until the agent binds a folder with `project.open`.

A folder for a new project holds no `benchhand.toml` yet, so the session stays unbound.
The agent calls `project.open` with the absolute path of the folder.
For a folder that holds no project, the call is refused with `project.not_found`.
Its `next_actions` then offers `project.open` with `init` set to true, marked `needs_user`, so the agent asks you before it creates the project.

When the folder lies inside a git repository whose root is above it, the call is refused with `git.enclosing_repo`, which names that root, and nothing is written.
Its `next_actions` offers `project.open` again with `adopt_repository` set to true, marked `needs_user`, so the agent asks you whether the project's versions go in that repository.
To skip that question, start in an empty folder that no git repository holds, as this walkthrough assumes.

A create does this:

- It creates a git repository in the folder when no repository holds it.
- It writes `benchhand.toml`, with a new project id in `[project]`.
- It writes `flow.toml`, with the checks that each save, build and release runs, when the folder has none.

## Ask the server for guidance

The server's MCP instructions, and the bootstrap skill that `benchhand install` wrote, say the same thing:

> This project uses benchhand. Call `flow.guide` before starting and whenever unsure; follow its next action; ask the user at gates as instructed.

`flow.guide` takes an optional `role`, `unit` and `stage`.
For the project's current stage, it returns:

- The stage and its goal.
- The steps for that stage and role.
- The tools that matter now, each with a short note on when to use it.
- The open gates, and what each one needs.
- The next action.

With a `stage` other than the current one, it returns reference guidance instead: the goal, the steps and the tools, marked `reference`, with no open gates and no next action.

With no project bound, a call without `stage` returns the guide to opening a project, and its next action is `project.open`.
A call with a `stage` returns that stage's reference guidance.

Every benchhand tool returns the same [result envelope](/reference/mcp-tools/#the-result-envelope), and each envelope lists `next_actions`: the calls that make sense next, most useful first.
An entry with `needs_user` set waits for you.
The tool descriptions say what a tool does and what it needs first, and the guide says when to use it.

When the agent hands work to a subagent, such as a part designer or a reviewer, the subagent calls `flow.guide` with its own role and gets that role's steps.

## Answer the first questions

The shipped flow has thirteen stages, and the first three are GROUND, INTENT and SPECIFY.
In them the agent asks you what the product is for, who uses it and where, and what it must do.
It writes the answers into the project's files.

A move to the next stage is `flow.advance`.
A condition of the move that isn't met gives the warning `flow.condition_unmet` and never blocks it.
What needs your word is a decision: the agent writes it as `proposed` with `record.write_decision`, and only your approval, which `record.approve_decision` records with your words and the channel you gave them in, makes it `accepted`.
The one step that blocks is the approval of a release.
[The design process](/concepts/process/overview/) lists every stage.

## Look at the project's files

The project is plain TOML and Markdown files in its folder:

| File | What it holds |
|---|---|
| [`benchhand.toml`](/reference/contracts/config/benchhand/) | The project's id, title and units; and in `[flow]`, `stage`, the stage the project is at. |
| [`flow.toml`](/reference/contracts/project/flow/) | The checks of each save, build and release. |
| `spec.md` | The brief. |
| [`requirements.toml`](/reference/contracts/project/requirements/) | The requirements, one table per `REQ-nnn` id. |
| [`decisions/DR-nnn-<slug>.md`](/reference/contracts/project/decision/) | One decision per file: TOML front matter between `+++` lines, then Markdown. |

`flow.advance` and `flow.loop_back` write `[flow] stage`, so the agent doesn't edit it by hand.
[The project layout](/concepts/record/layout/) describes every file of a project.

To browse the project's builds without an agent, run:

```sh
benchhand serve --project .
```

It serves the viewers and the reports of the kept builds on 127.0.0.1.

Next: [A first part](/getting-started/first-part/).
