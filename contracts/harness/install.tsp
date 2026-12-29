// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The arguments and the payload of harness.install, which `benchhand install --harness X` runs (spec 009, FR-003;
// spec 41, FR-003; bead bhn-dvcjf.9). It is an admin tool: no MCP tool registers benchhand with a host, so an
// agent working through the server can't rewrite the host's own configuration.

import "@typespec/json-schema";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/harness/install/")
@extension(
  "x-history",
  #[
    #{
      version: "0.4.0",
      note: """
        Adds `pi` to `Harness`: `benchhand install --harness pi` merges the `benchhand` server into Pi's `mcpServers`, in `<project>/.pi/mcp.json` for the project scope or `~/.pi/agent/mcp.json` (`$PI_CODING_AGENT_DIR/mcp.json` when that is set) for the user scope (bead `bhn-omsvj`). Pi gets no bootstrap skill, so `InstallResult.skill` is absent for it, as for `claude-desktop`. Pi reads a project's `mcp.json` only after the user grants project trust, so a project install's result carries a `needs_user` next action that says so. An older client that never sends `pi` is unaffected, and a client that validates `harness` against the old list refuses the new value. Migration note: none, because the new value is additive.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        Adds `InstallInput.serve`, false by default: true registers `benchhand mcp --serve`, so the host's server starts the bound project's `benchhand serve` beside it (design-v8.8-m6 §M6.1, serve from MCP; bead `bhn-bwoeb`). `Registration.args` then ends with `--serve`, after `--project DIR` for a project registration. An older client that sends no `serve` gets the registration it got before. Migration note: none, because the field is optional and additive.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        Adds `InstallResult.skill`, present for `claude-code` only: the bootstrap skill `benchhand install` writes beside the registration, at `<project>/.claude/skills/benchhand/SKILL.md` or, with the user scope, in the user's `skills` folder of Claude Code's configuration directory. Its `file` names the path and its `change` says what the write does or would do. An older client that ignores the field still reads every other field as before. Migration note: none, because the field is optional and additive.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `harness/install.schema.json` (version `0.1.0`) is provisional and new. Its root, `InstallInput`, holds the arguments of `harness.install`, the admin tool that `benchhand install --harness X [--user|--project DIR]` runs (spec 009, FR-003; spec 41, FR-003; bead `bhn-dvcjf.9`), and its payload is `InstallResult`. 0.3.0 registers `claude-code` and `claude-desktop`; 0.4.0 adds `pi`. The tool merges one `benchhand` server entry into the host's own JSON configuration, keeps every other server and key, and writes through a temporary file and a rename. It refuses a configuration that is a link, or that it can't parse or keep exactly, and writes nothing; a `benchhand` entry that chose a remote transport is made a command, and `removed_keys` names what was removed. A second run changes nothing, and `dry_run` reports the change without writing it. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Harness.Install;

const harnessInstallTool: Tool.Descriptor.ToolDescriptor = #{
  name: "harness.install",
  title: "Register benchhand with an agent host",
  description: "Adds the benchhand server to the host's own MCP configuration, so the host starts `benchhand mcp` with the installed program's absolute path, and with --project when the registration is for one project. Merges into the existing file: it keeps every other server and key, makes a remote benchhand entry a command, writes through a temporary file and a rename, and refuses a file that is a link or that it can't parse or keep exactly. A second run changes nothing. With dry_run it reports the change and writes nothing.",
  access: "admin",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 6,
  cli_command: "benchhand install",
  annotations: #{
    read_only: false,
    destructive: false,
    idempotent: true,
    open_world: false,
  },
};

/** Provisional: the arguments of harness.install, which benchhand install runs (spec 009, FR-003; spec 41, FR-003). scope is where the registration is for: user is the host's own user-level configuration, and project is the project the command names, whose folder the registration starts the server in with --project. A host whose only configuration is the user's, such as claude-desktop, writes that file for both, and the project scope adds --project to what it starts */
@summary("benchhand install arguments, provisional")
@id("https://benchhand.dev/contracts/harness/install.schema.json")
@extension("x-version", "0.4.0")
@extension("x-status", "provisional")
@extension("x-tool", harnessInstallTool)
@extension("x-tool-payload", InstallResult)
model InstallInput {
  harness: Harness;

  /** Where the registration is for. project needs the project folder the command names */
  scope?: Scope = Scope.user;

  /** Report the change and write nothing */
  dry_run?: boolean = false;

  /** Register benchhand mcp --serve, so the server starts the bound project's serve beside it on 127.0.0.1 */
  serve?: boolean = false;
}

/** The result of harness.install: where the registration is, what changed and what the host will start. dry_run says nothing was written, and change what the write does or would do */
model InstallResult {
  harness: Harness;

  /** The host's configuration file, with ~ for the home folder (FR-065) */
  @minLength(1)
  config_file: string;

  change: Change;

  /** True when the change was only reported, and the file is as it was */
  dry_run: boolean;

  /** The benchhand entry the file holds after the write, or would hold after it */
  registration: Registration;

  /** The benchhand entry the file held before, when change is updated and its command and args were a non-empty text and a list of texts */
  previous?: Registration;

  /** The keys install removed from the benchhand entry it replaced, in this order of type, url, headers, headersHelper and oauth: an entry that chose a remote transport is made a command the host starts, and every other key of it stays. Absent when none was removed */
  @minItems(1)
  removed_keys?: string[];

  /** The bootstrap skill written beside the registration. Absent for claude-desktop, which gets no skill */
  skill?: InstalledSkill;
}

/** The bootstrap skill of a claude-code install (spec 008, FR-030): the file, with ~ for the home folder (FR-065), and what the write does or would do. The text comes from the bootstrap message, so it points the agent at flow.guide and holds no process steps. A run replaces only this file, and leaves every other skill alone */
model InstalledSkill {
  @minLength(1)
  file: string;

  change: Change;
}

/** What a host starts for the benchhand server: the program, which is the installed benchhand's absolute path, and its arguments, which are mcp and, for a project registration, --project and the project folder, then --serve when the install asked for it */
model Registration {
  @minLength(1)
  command: string;

  args: string[];
}

/** The agent hosts that benchhand install registers with in 0.4.0 */
union Harness {
  "claude-code",
  "claude-desktop",
  "pi",
}

/** user: the host's user-level configuration. project: one project's registration */
enum Scope {
  user,
  project,
}

/** created: the file or the entry was absent and is added. updated: the entry was there and is replaced. unchanged: the entry already holds what the install writes, so nothing is written */
union Change {
  "created",
  "updated",
  "unchanged",
}

@@example(InstallInput, #{ harness: "claude-code", scope: Scope.project });
@@example(InstallInput, #{ harness: "claude-desktop", dry_run: true });
@@example(InstallInput, #{ harness: "pi", scope: Scope.project });
@@example(
  InstallResult,
  #{
    harness: "claude-code",
    config_file: "~/projects/lamp/.mcp.json",
    change: "created",
    dry_run: false,
    registration: #{
      command: "/home/user/.local/share/uv/tools/benchhand/bin/benchhand",
      args: #["mcp", "--project", "/home/user/projects/lamp"],
    },
  }
);
@@example(
  InstallResult,
  #{
    harness: "claude-code",
    config_file: "~/.claude.json",
    change: "updated",
    dry_run: true,
    registration: #{
      command: "/home/user/.local/share/uv/tools/benchhand/bin/benchhand",
      args: #["mcp"],
    },
    removed_keys: #["type", "url", "headers"],
  }
);
@@example(
  InstallResult,
  #{
    harness: "pi",
    config_file: "~/projects/lamp/.pi/mcp.json",
    change: "created",
    dry_run: false,
    registration: #{
      command: "/home/user/.local/share/uv/tools/benchhand/bin/benchhand",
      args: #["mcp", "--project", "/home/user/projects/lamp"],
    },
  }
);
