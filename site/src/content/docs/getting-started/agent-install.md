---
title: Install with an agent
description: One prompt that has your agent install benchhand, register it with its host, check the machine and start a project.
sidebar:
  order: 1.5
---

<!--
The release variables {{version}}, {{version_pep440}}, {{tag}}, {{repo}} and {{docs}} are filled in when the site is built
(site/src/remark-release-vars.mjs), from .release-please-manifest.json and release.toml.
On GitHub this file shows them as written.
-->

This page holds one prompt.
Paste it into a fresh session of your agent host, and the agent installs benchhand {{version}}, registers it with the host, checks the machine and starts a project.
It asks you before it downloads anything, creates a project or approves a release.
[Install](/getting-started/install/) explains the same steps for a person doing them by hand.

## Before you paste it

- You need [uv](https://docs.astral.sh/uv/), and a host that can run shell commands and ask you questions.
- `benchhand install` writes the registration for three hosts:

  | Host | `--harness` | Where the registration goes |
  |---|---|---|
  | Claude Code CLI | `claude-code` | `~/.claude.json` |
  | Claude Desktop | `claude-desktop` | `claude_desktop_config.json` in Claude's folder |
  | Pi | `pi` | `~/.pi/agent/mcp.json` |

- Codex CLI and app, OpenCode and Kiro CLI are listed on [Install](/getting-started/install/), but `benchhand install` doesn't write their registration yet.
  The prompt stops there and says so.
  [Agent hosts](/concepts/clients/hosts/) has the notes for each host.
- The prompt registers benchhand for your user, so the server starts without a project and the agent binds one with the `project.open` tool.
  Claude Desktop has no other kind of registration.
  A registration for one folder (`--project DIR`) takes any existing folder, with or without a `benchhand.toml`.
- The server is new to the host after the install, so the host has to restart or reload before the agent can call its tools.
  The prompt asks you to do that, and you paste it again afterwards.
  Every step is safe to run twice, and the agent skips what is done.

## The prompt

````text
You are installing benchhand {{version}}, an MCP server that guides an AI coding agent through a hardware design flow, and then starting a design project with it. Work through the steps in order. Run each command yourself and show me what it printed. Every step is safe to run again, so if this session restarted, carry on from the first step that isn't done. Where a step says ASK, stop and wait for my answer. Never approve a decision or a release, and never answer a question that is mine to answer.

1. Check uv: run `uv --version`. If uv is missing, ASK me before you install it (https://docs.astral.sh/uv/).

2. Work out which host you are, and use this value as HOST: `claude-code` (Claude Code CLI), `claude-desktop` (Claude Desktop), `pi` (Pi), `codex` (Codex), `opencode` (OpenCode) or `kiro` (Kiro). For any other host, stop and tell me that `benchhand install` doesn't write a registration for it yet, and that {{docs}}concepts/clients/hosts/ has the notes for adding one by hand.

3. Install benchhand: run `uv tool install benchhand@{{version}}`.
   - If it fails with "no version of benchhand", PyPI doesn't carry this version yet. Use the FALLBACK block below: set its two variables in your shell, in your shell's own syntax, keep them set for every later benchhand command, and run the install again.
   - Run `benchhand version`. It prints {{version_pep440}}, which is {{version}} as uv writes it. If the shell can't find `benchhand`, run `uv tool update-shell`, and use the path that `uv tool dir --bin` prints until I restart the shell.

   FALLBACK, only when PyPI doesn't carry the version:
   UV_FIND_LINKS=https://github.com/{{repo}}/releases/expanded_assets/{{tag}}
   UV_PRERELEASE=allow

4. Register benchhand with your host: run `benchhand install --harness HOST --user`. Show me the file it names.
   - If you used the FALLBACK block, add the same two variables to the `env` object of the `benchhand` entry in that file. Edit it with a JSON parser, change only that entry and keep every other key and server as it is. Running `benchhand install --harness HOST --user` again keeps that `env`.

5. Run `benchhand doctor`. Tell me what it reports. The check named for your host must pass. Fix what it says is fixable with a benchhand command, and ASK me before you do anything else about a failed check.

6. ASK me to restart or reload the host so that it starts the benchhand server (Pi: `/reload`; Claude Code and Claude Desktop: restart). Then wait. If you already have the benchhand tools `project.open` and `flow.guide` in this session, skip this step. If the host can't start it, run `benchhand prime` in the project's folder: it prints the agent map and the stage's guide that `flow.guide` serves.

7. ASK me for the project folder, as an absolute path. A new empty folder is fine. Call the `project.open` tool with `folder` set to it. Some hosts prefix tool names; use the one for benchhand. If it says the folder holds no project, ASK me whether to create one, then call it again with `init` set to true. If it asks me to adopt a Git repository, ASK me.

8. Run `benchhand setup --project FOLDER`. It prints a plan and stops with `setup.consent_missing`, which is expected: it changes nothing without my consent. Show me the plan, ASK me, and only run `benchhand setup --project FOLDER --yes` once I agree. It may download FreeCAD.

9. Run `benchhand doctor --project FOLDER` and tell me the result.

10. Call the `flow.guide` tool and follow its `next_actions`. It tells you how each stage goes. Some of its 0.3.0 stage guides and tool notes still describe an older flow, such as a gate-policy entry, a frozen version with a revision letter, `checks.run` or `release.package`: where a guide's text disagrees with what a tool returns, follow the tool's result and its `next_actions`, and tell me. Wherever a next action says it needs me, ASK me and wait. Never approve a decision or a release without my words. Change a project file that exists with the benchhand tools, such as `record.edit`, rather than by hand. Create a new file, such as a new part's `part.toml`, with your own editor, since `record.edit` changes only a file that exists.

When step 10 is reached, tell me that benchhand is installed and which stage the project is at, and ask what I want to design.
````

## The fallback block

PyPI may not carry this version. In that case uv can read the packages from the GitHub release instead.
Two variables do that:

```sh
# FALLBACK: only while PyPI doesn't carry {{version}}
export UV_FIND_LINKS=https://github.com/{{repo}}/releases/expanded_assets/{{tag}}
export UV_PRERELEASE=allow
```

They go in two places, because two programs use them:

- the shell that runs `uv tool install` and `benchhand`, which is how the prompt installs the package;
- the `env` object of the `benchhand` entry in the host's MCP file, which is what the host starts the server with, so the server's own `uv` calls find the same packages.
  For Pi that is `~/.pi/agent/mcp.json`:

  ```json
  {
    "mcpServers": {
      "benchhand": {
        "command": "/home/you/.local/share/uv/tools/benchhand/bin/benchhand",
        "args": ["mcp"],
        "env": {
          "UV_FIND_LINKS": "https://github.com/{{repo}}/releases/expanded_assets/{{tag}}",
          "UV_PRERELEASE": "allow"
        }
      }
    }
  }
  ```

## What the prompt runs

| Step | Command or tool | What it does |
|---|---|---|
| 3 | `uv tool install benchhand@{{version}}` | Puts the `benchhand` program in uv's tool folder. The registration holds the absolute path of that program, so the host doesn't depend on its `PATH`. |
| 4 | `benchhand install --harness HOST --user` | Merges one `benchhand` server into the host's own MCP file, and keeps every other server and key. |
| 5, 9 | `benchhand doctor` | Checks uv, the provider environments, FreeCAD and the host registration, and says how to fix each failed check. |
| 7 | `project.open` | Binds the session to the folder. With `init` it creates the project. |
| 8 | `benchhand setup --project FOLDER` | Shows the setup plan and stops without consent. With `--yes` it carries the plan out, FreeCAD download included. |
| 10 | `flow.guide` | Returns the current stage, its steps and the next actions. |

Next: [A first project](/getting-started/first-project/).
