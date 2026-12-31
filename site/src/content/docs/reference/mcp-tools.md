---
title: MCP tools
description: How the benchhand MCP server exposes its tools, where each tool's contract is published, and the result envelope every tool returns.
---

The workflow runs through the benchhand MCP server.
Your agent host starts it with `benchhand mcp` and talks to it over stdio.
The server offers tools only: it has no MCP resources, prompts or Apps.

## The tools

The server's `tools/list` is the list of tools.
Each entry gives the tool's name, its description, its annotations, such as whether it only reads, and its `inputSchema` and `outputSchema`.
The server validates every input and every result against those schemas.
A call that breaks one gets a typed error with the schema path, never a silent coercion.

Each tool's arguments and payload are published [contracts](/reference/contracts/), generated from the same source as the server's schemas.
The [contract reference](/reference/contracts/) has one page per contract, such as the [`version.save` result](/reference/contracts/version/save/) or the [`project.open` arguments](/reference/contracts/server/project-open/).

A tool's name is its namespace and its verb, such as `record.edit` or `model.build`.
A tool's description says what it does and what it needs first, and `flow.guide` says when to use it.
The server's instructions tell the agent to call `flow.guide` before it starts and whenever it is unsure, to follow the guide's next action, and to ask you at gates as instructed.

To call a tool from the shell, through the same chain as an MCP call, use `benchhand debug call <tool> [json]`.

## The result envelope

Every tool returns one [result envelope](/reference/contracts/envelope/envelope/) as its `structuredContent`.
Its `status` is the outcome of the call, not a judgement of the design.

| `status` | Meaning | Also set |
|---|---|---|
| `ok` | The call did the requested work. | nothing |
| `refused` | The call can't run as asked, for example `project.open` on a folder that holds no project. | `reason`, and at least one entry in `next_actions` |
| `pending` | The work runs as a job. | `job`, the [job handle](/reference/contracts/jobs/job/) |
| `error` | The tool failed. | at least one entry in `findings` |

The other parts of the envelope:

- `payload` is the tool's own result, narrowed by the tool's output schema.
- `verdict`, on a check's result, is `pass`, `fail`, `unknown` when coverage is missing, or `not_assessed`.
- `findings` lists [findings](/reference/contracts/common/finding/), each with a code from [Finding codes](/reference/codes/).
- `next_actions` lists the calls that make sense next, most useful first.
  Each one names a tool and the arguments the server can fill in, and sets `needs_user` when the call has to wait for you.
- `artifacts` lists the files the call wrote or names, each by its absolute path.
- `guidance` tells the agent what the result means and how to go on.
- `warm` says whether every provider the call used was already running. When it is false, `warm_reason` names the first cold provider, or says `no provider ran`.

## Long calls

A tool whose work takes long, such as `model.build`, returns `pending` with a job handle.
The agent follows the job with `jobs.status`, reads its outcome with `jobs.result` once it has ended, and stops it with `jobs.cancel`.
The [job contracts](/reference/contracts/jobs/job/) give the handle's fields.

## Check statuses

A check result in a payload, such as each save check that `version.save` returns, has its own `status`: `pass`, `fail`, `warn`, `unknown` or `not_applicable`.
`unknown` means the check had no evidence, such as `fdm.fits_build_volume` for a project with no machine for its process.
`not_applicable` means the check doesn't apply to that subject, and it carries the reason.
Neither one is a pass.
