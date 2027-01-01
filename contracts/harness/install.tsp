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
      version: "0.6.0",
      note: """
        Adds `InstallInput.project` (bead `bhn-ueddc`): the folder a project registration is for, an absolute path to an existing folder, which the command resolves from `--project DIR` or the working directory. `scope: project` now needs it. A project registration is for any existing folder, not only one that holds a `benchhand.toml`: an empty folder, or a repository root whose projects lie in subfolders, takes the host's project file too. A folder that holds a `benchhand.toml` is registered as before, with `--project DIR` in `Registration.args`; any other folder is registered as `mcp` alone (then `--serve` when asked), and the server binds to the project the agent opens. A path that doesn't exist or isn't a folder is refused (`harness.no_project`), with nothing written. An older client that sends no `project` with `scope: project` is refused the same way. A project registration also owns the launch settings of the `benchhand` entry it writes: `command` and `args` are replaced as before, and a `cwd` that isn't the registered folder's absolute path is removed, so the host can't start the server in another project (the server binds a project at launch); the removal is named in `removed_keys` and its value in `InstallResult.removed_cwd`. Adds `InstallResult.removed_cwd`. Migration note: a client that registers a project sends the new field; every other call is unchanged.
        """,
    },
    #{
      version: "0.5.0",
      note: """
        Adds `codex`, `opencode` and `kiro` to `Harness` (bead `bhn-spbi9`): `benchhand install --harness codex` merges `[mcp_servers.benchhand]` into `<project>/.codex/config.toml` or `$CODEX_HOME/config.toml` (`~/.codex/config.toml`), with `startup_timeout_sec` and `tool_timeout_sec` of at least 120 s; `opencode` merges `mcp.servers.benchhand` into `<project>/opencode.json` or `~/.config/opencode/opencode.json`; `kiro` merges `mcpServers.benchhand` into `<project>/.kiro/settings/mcp.json` or `~/.kiro/settings/mcp.json`. Each of the three also writes the bootstrap skill, in `.agents/skills`, `.opencode/skills` or `.kiro/skills`, and one agent profile for each role the flow names, in `.codex/agents/*.toml`, `.opencode/agents/*.md` or `.kiro/agents/*.json`. Adds `InstallResult.agents`, present for those three only: the profiles' `file` and `change`, as `InstallResult.skill` reports the skill. `InstallResult.skill` is now present for them as well as for `claude-code`. A Codex project install's result carries a `needs_user` next action, since Codex reads a project's `.codex/config.toml` only when the project is trusted. Adds `InstallInput.force`, false by default: an agent profile that differs from what an earlier install wrote, such as one the user edited, is refused (`harness.profile_edited`) with nothing written, and `force` replaces it, keeps its old bytes in the agents folder's `.benchhand/recovered/` and says so (`harness.profile_replaced`). A profile's old bytes are kept whenever it is replaced. An older client that never sends the new values is unaffected, and a client that validates `harness` against the old list refuses them. Migration note: none, because the new values and the new field are additive.
        """,
    },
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
        `harness/install.schema.json` (version `0.1.0`) is provisional and new. Its root, `InstallInput`, holds the arguments of `harness.install`, the admin tool that `benchhand install --harness X [--user|--project DIR]` runs (spec 009, FR-003; spec 41, FR-003; bead `bhn-dvcjf.9`), and its payload is `InstallResult`. 0.3.0 registers `claude-code` and `claude-desktop`; 0.4.0 adds `pi`; 0.5.0 adds `codex`, `opencode` and `kiro`. The tool merges one `benchhand` server entry into the host's own JSON configuration, keeps every other server and key, and writes through a temporary file and a rename. It refuses a configuration that is a link, or that it can't parse or keep exactly, and writes nothing; a `benchhand` entry that chose a remote transport is made a command, and `removed_keys` names what was removed. A second run changes nothing, and `dry_run` reports the change without writing it. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Harness.Install;

const harnessInstallTool: Tool.Descriptor.ToolDescriptor = #{
  name: "harness.install",
  title: "Register benchhand with an agent host",
  description: "Adds the benchhand server to the host's own MCP configuration, so the host starts `benchhand mcp` with the installed program's absolute path, and with --project when the registration is for a folder that holds a benchhand.toml. A project registration is for any existing folder. Merges into the existing file: it keeps every other server and key, makes a remote benchhand entry a command, writes through a temporary file and a rename, and refuses a file that is a link or that it can't parse or keep exactly. A second run changes nothing. With dry_run it reports the change and writes nothing.",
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

/** Provisional: the arguments of harness.install, which benchhand install runs (spec 009, FR-003; spec 41, FR-003). scope is where the registration is for: user is the host's own user-level configuration, and project is the folder the command names, any existing one, whose host file the registration is written in; it starts the server with --project when the folder holds a benchhand.toml, and with no folder otherwise. A host whose only configuration is the user's, such as claude-desktop, writes that file for both, and the project scope adds --project to what it starts */
@summary("benchhand install arguments, provisional")
@id("https://benchhand.dev/contracts/harness/install.schema.json")
@extension("x-version", "0.6.0")
@extension("x-status", "provisional")
@extension("x-tool", harnessInstallTool)
@extension("x-tool-payload", InstallResult)
model InstallInput {
  harness: Harness;

  /** Where the registration is for. project needs the folder in project */
  scope?: Scope = Scope.user;

  /** The folder a project registration is for: an absolute path to an existing folder, which need not hold a benchhand.toml. Ignored for the user scope */
  @minLength(1)
  @maxLength(4096)
  project?: string;

  /** Report the change and write nothing */
  dry_run?: boolean = false;

  /** Register benchhand mcp --serve, so the server starts the bound project's serve beside it on 127.0.0.1 */
  serve?: boolean = false;

  /** Replace an agent profile that differs from what an earlier install wrote, such as one the user edited; its old bytes are kept in the agents folder's .benchhand/recovered. Without it such a profile is a refusal and nothing is written */
  force?: boolean = false;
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

  /** The keys install removed from the benchhand entry it replaced: an entry that chose a remote transport is made a command the host starts, and every other key of it stays. For claude-code, claude-desktop and pi they are, in this order, type, url, headers, headersHelper and oauth; for kiro, url, headers, oauth and oauthScopes; for opencode, url, headers and oauth; for codex, url, auth, bearer_token_env_var, http_headers, env_http_headers, http_headers_helper, oauth_resource, oauth and scopes, and startup_timeout_ms, which is folded into startup_timeout_sec. A project registration also removes cwd, last, from the hosts that have one (not opencode), unless it is the registered folder's absolute path. Absent when none was removed */
  @minItems(1)
  removed_keys?: string[];

  /** The value of the cwd that install removed, when it was a text: the folder the host would have started the server in, which isn't the registered one. Absent when no cwd was removed, or its value wasn't a text of at most 4096 characters */
  @minLength(1)
  @maxLength(4096)
  removed_cwd?: string;

  /** The bootstrap skill written beside the registration. Absent for claude-desktop and pi, which get no skill */
  skill?: InstalledSkill;

  /** The agent profiles written beside the registration, one for each role the flow names. Absent for the hosts that get none: claude-code, claude-desktop and pi */
  @minItems(1)
  agents?: InstalledAgent[];
}

/** The bootstrap skill of an install for a host that gets one (spec 008, FR-030): the file, with ~ for the home folder (FR-065), and what the write does or would do. The text comes from the bootstrap message, so it points the agent at flow.guide and holds no process steps. A run replaces only this file, and leaves every other skill alone */
model InstalledSkill {
  @minLength(1)
  file: string;

  change: Change;
}

/** One agent profile of a codex, opencode or kiro install: the file, with ~ for the home folder (FR-065), and what the write does or would do. The profile holds the role's name and description and points the agent at flow.guide for that role. A run replaces only the profiles it names, and leaves every other agent alone */
model InstalledAgent {
  @minLength(1)
  file: string;

  change: Change;
}

/** What a host starts for the benchhand server: the program, which is the installed benchhand's absolute path, and its arguments, which are mcp and, for a project registration of a folder that holds a benchhand.toml, --project and that folder, then --serve when the install asked for it */
model Registration {
  @minLength(1)
  command: string;

  args: string[];
}

/** The agent hosts that benchhand install registers with in 0.6.0 */
union Harness {
  "claude-code",
  "claude-desktop",
  "pi",
  "codex",
  "opencode",
  "kiro",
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

@@example(
  InstallInput,
  #{
    harness: "claude-code",
    scope: Scope.project,
    project: "/home/user/projects/lamp",
  }
);
@@example(InstallInput, #{ harness: "claude-desktop", dry_run: true });
@@example(
  InstallInput,
  #{ harness: "pi", scope: Scope.project, project: "/home/user/projects/lamp" }
);
@@example(
  InstallInput,
  #{
    harness: "codex",
    scope: Scope.project,
    project: "/home/user/projects/lamp",
    dry_run: true,
  }
);
@@example(InstallInput, #{ harness: "opencode", scope: Scope.user });
@@example(
  InstallInput,
  #{ harness: "kiro", scope: Scope.project, project: "/home/user/projects" }
);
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
    harness: "codex",
    config_file: "~/projects/workshop/.codex/config.toml",
    change: "updated",
    dry_run: false,
    registration: #{
      command: "/home/user/.local/share/uv/tools/benchhand/bin/benchhand",
      args: #["mcp"],
    },
    previous: #{
      command: "/home/user/.local/share/uv/tools/benchhand/bin/benchhand",
      args: #["mcp", "--project", "/home/user/projects/lamp"],
    },
    removed_keys: #["cwd"],
    removed_cwd: "/home/user/projects/lamp",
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
@@example(
  InstallResult,
  #{
    harness: "codex",
    config_file: "~/projects/lamp/.codex/config.toml",
    change: "created",
    dry_run: false,
    registration: #{
      command: "/home/user/.local/share/uv/tools/benchhand/bin/benchhand",
      args: #["mcp", "--project", "/home/user/projects/lamp"],
    },
    skill: #{
      file: "~/projects/lamp/.agents/skills/benchhand/SKILL.md",
      change: "created",
    },
    agents: #[
      #{
        file: "~/projects/lamp/.codex/agents/cad-part-designer.toml",
        change: "created",
      },
      #{
        file: "~/projects/lamp/.codex/agents/cad-analyst.toml",
        change: "created",
      }
    ],
  }
);
@@example(
  InstallResult,
  #{
    harness: "opencode",
    config_file: "~/.config/opencode/opencode.json",
    change: "updated",
    dry_run: false,
    registration: #{
      command: "/home/user/.local/share/uv/tools/benchhand/bin/benchhand",
      args: #["mcp"],
    },
    previous: #{ command: "/old/bin/benchhand", args: #["mcp"] },
    removed_keys: #["url", "headers"],
    skill: #{
      file: "~/.config/opencode/skills/benchhand/SKILL.md",
      change: "unchanged",
    },
    agents: #[
      #{ file: "~/.config/opencode/agents/cad-clerk.md", change: "unchanged" }
    ],
  }
);
@@example(
  InstallResult,
  #{
    harness: "kiro",
    config_file: "~/projects/lamp/.kiro/settings/mcp.json",
    change: "created",
    dry_run: true,
    registration: #{
      command: "/home/user/.local/share/uv/tools/benchhand/bin/benchhand",
      args: #["mcp", "--project", "/home/user/projects/lamp"],
    },
    skill: #{
      file: "~/projects/lamp/.kiro/skills/benchhand/SKILL.md",
      change: "created",
    },
    agents: #[
      #{
        file: "~/projects/lamp/.kiro/agents/cad-dfm-reviewer.json",
        change: "created",
      }
    ],
  }
);
