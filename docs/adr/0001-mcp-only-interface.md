# ADR-0001: MCP is the only workflow interface; `benchhand` is a thin CLI

Status: accepted; amended 2026-11-27 (read-only subcommands). A further amendment waits on owner decision O4, which is open (2026-12-22). Source: [the approved plan](../design-plan.md).

## Context

The prototype ran 15 skills as `uv run --script` commands that agents typed from prose. Gates, paths and environments depended on the agent copying commands correctly.

## Decision

The workflow runs only through the benchhand MCP server. The `benchhand` CLI launches and administers it: `mcp`, `serve`, `install`, `doctor`, `setup`, `policy` and `debug call`. `debug call` goes through the same code path as an MCP call. Providers may add subcommands, mounted as `benchhand <provider> <cmd>`.

## Consequences

Every harness gets the same behaviour. Scripts and CI drive the system through `debug call` or an MCP client, not through private entry points.

## Amendment, 2026-11-27

The owner decided D-28 of the CAD-libraries study ([decision record](../design/cad-libraries-2026-11-27.md)). The CLI also gets read-only subcommands over the same core as the MCP tools, such as `benchhand docset` and `benchhand inspect`.

- They only read. Every write stays on an MCP tool or `debug call`, so the workflow and its gates still run only through the server.
- A host whose model can't see MCP tools can still inspect a project.
- The list of read-only subcommands is chosen in the CLI spec. Each one is generated from its tool's contract, so the two surfaces can't drift.

## Pending amendment, 2026-12-22 (not approved)

Design v8.3 (section 17) proposes this amendment, and the owner approved the section on 2026-12-22 (O1 (a)). It applies only if the owner answers O4 (b), thin CLI adapters for `machine new`, `machine edit` and `restore`. O4 is open, so the decision above still stands unchanged.

- The proposed text, as constitution I would carry it: "The CLI MAY expose a mutating command only as a thin adapter over the MCP tool body, with the same checks and results."
- Save and release would stay MCP-only under either answer.
- Under O4 (a), the CLI stays as the 2026-11-27 amendment has it, plus the admin commands `benchhand gc` and `benchhand recovered clear` and the read-only `verify`, `diff`, `versions`, `machine list`, `machine show` and `recovered list` ([ADR-0032](0032-git-store-and-project-format.md)).
