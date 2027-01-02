<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# The benchhand command line

Decisions: [ADR-0001](adr/0001-mcp-only-interface.md), [ADR-0024](adr/0024-settings-tunable-limits.md) and [ADR-0026](adr/0026-threat-model.md). This page states what `benchhand` does at the command line: its commands, how it exits, what it prints and where, and the configuration file `benchhand.toml`. The source is [spec 009](../specs/009-cli-setup-doctor/spec.md). The code is in `packages/benchhand/src/benchhand/cli/`, and the exit mapping is `exit_codes.py` there. A test, `packages/benchhand/tests/test_cli_docs.py`, checks the exit table and the limit table of this page against the code.

## Commands

Every command takes `--limit NAME=VALUE` (see [Limits](#limits)). Each command that works on a project takes `--project DIR`, and otherwise uses the working directory. Outside a project it refuses with the finding `cli.project_required` and a fix that names `--project`, and exits 1. Each command that prints an envelope takes `--json`.

| Command | What it does | Access of its tool | Phase | State |
| --- | --- | --- | --- | --- |
| `mcp [--http] [--project DIR] [--serve]` | Starts the MCP server (spec 24). | none, a launcher | 3 | Built. |
| `serve [--project DIR] [--open] [--port N]` | Serves the viewer and the report of each saved version's kept build on `127.0.0.1`, read-only, until Ctrl-C. | none, a launcher | 5 | Built (bead bhn-dvcjf.10). [Serve](#serve). |
| `install --harness X [--user\|--project DIR] [--serve] [--force] [--dry-run]` | Registers benchhand with an agent host: merges one `benchhand` server into the host's own MCP configuration, which starts the installed program with `mcp`, and with `--project DIR` when the folder holds a `benchhand.toml`. A project registration is for any existing folder. | `admin` (`harness.install`) | 6 | Built for `claude-code`, `claude-desktop`, `pi`, `codex`, `opencode` and `kiro`. [Install](#install). |
| `doctor [--allow-unsupported] [--warm]` | Checks this machine, and gives the fix for each prerequisite that isn't met. Installs, downloads and starts nothing. With `--warm` it then starts building the provider environments (`env.warm`, `admin`) and waits for them, printing the first response time and the warm-up completion time apart. With `--json`, stdout is the doctor's envelope alone; the `env.warm` envelope and the times go to stderr. Every build or reuse of a `uv` provider environment writes a receipt to the environment store. Plain `doctor` reads that receipt without resolving, building, repairing or using the network, whether or not it finds uv: `pass` when the environment is built for the manifest's current inputs and still holds what a launch uses, with when it was recorded; `warn` when it was built for inputs that changed since; `fail` when none is built or the one recorded is one a launch can't use, with why; and `unknown` only when the store can't be read, with the reason. That is one required check: the report's verdict folds it with every other check. A `freecad` provider's environment is built when it starts and has no receipt, so plain `doctor` reads it `unknown`. It never reads `ready` from a receipt: an unlocked provider may resolve a newer wheel, which only `--warm` asks uv about. `--warm` resolves each provider's current environment key, reuses a finished environment for that key and reads it `ready`, and builds a new one when the key changed, for example when an unlocked provider resolved a newer wheel. The report `doctor --warm` prints first is the verdict from before the warm-up; each environment's final state follows it, on stdout, or on stderr with `--json`. Plain `doctor` runs outside a project; `--warm` refuses there before any call, because there is no provider to warm. A `freecad` provider's environment is built when the provider starts, so `--warm` builds none for it: it names the provider `not_run` with its reason and exits 1, and so does any environment that isn't `ready` or `prebuilt` when the warm-up ends. | `read` (`env.doctor`); `admin` (`env.warm`) | 3, 4 | Built. |
| `setup [--yes]` | Plans the steps that install what is missing, and runs them with consent. | `admin` (`env.setup`) | 3 | Built. |
| `init [FOLDER] [--allow-enclosing-repo] [--allow-new-identity]` | Creates a project in `FOLDER`, or the working directory, as an agent's `project.open` with `init` does, or opens the project the folder already holds. | `write` (`project.open`) | 3 | Built (bead bhn-hiwen). [Init](#init). |
| `rules compile` | Compiles each rule list under a folder into its bundle (spec 002). | `admin` (`rules.compile`) | 3 | Built. |
| `debug call TOOL [JSON]` | Calls a tool through the same chain as an MCP call, with surface `debug`. | none, a runner | 3 | Built, a job tool's wait included. |
| `config list`, `config get`, `config set` | Shows and writes the [limits](#limits) in `benchhand.toml`. | `admin` | 3 | Built. |
| `version` | Prints the installed benchhand version. | none | 3 | Built. |
| `providers [--all]` | Lists the providers the project selects, or with `--all` every provider found, each with its state (`missing` or `unknown`) and why, its subcommands, and whether `benchhand <provider> <command>` reaches them, with the reason when it doesn't. It starts no provider and runs no program, so it never says a provider is ready: `benchhand <provider> probe` starts one and checks it. | `admin` (`provider.list`) | 4 | Built (beads bhn-sdf1k, bhn-3ed7c). |
| `completion bash\|zsh\|fish` | Prints the shell completion script on standard output, for a package or a dotfiles repository. `--install-completion` and `--show-completion` act on the current shell only. | none | 4 | Built (bead bhn-z2pxg). |
| `<provider> <name> [--allow-unsupported]` | Each `[cli]` entry of a provider manifest, mounted under the provider's name. A provider named like a core command isn't mounted, and `providers` says so. Every built-in provider declares `probe`: what it needs, what was found for each need and whether it can run. `--allow-unsupported` lets the host run a provider that needs FreeCAD under a FreeCAD the supported list doesn't hold; every result under it is `unknown`, never `pass`. | by the entry | 4 | Built. |
| `inspect`, `measure`, `parts list`, `parts show`, `diff`, `view`, `docs`, `standards search`, `standards show`, `docset list`, `docset show`, `docset unknowns`, `docset preview` | One read-only subcommand for each read-only tool, generated from the tool's descriptor and contracts. Each appears when its tool is registered. On a project that `benchhand.toml` marks, every one of them but `diff` is refused with `cli.command_retired` and exit 1, before any tool runs; its fix and next action name the MCP tool an agent calls instead. | `read` | 3 | Each arrives with its tool. |
| `diff --from A --to B`, `versions`, `machine list`, `machine show [--process P]`, `verify [--version V] [--recompose true]` | On a project that `benchhand.toml` marks, bound as `benchhand mcp` binds one: the MCP tools `version.diff`, `version.list`, `machine.list`, `machine.show` and `version.verify`, with options generated from their contracts as above. A side of `diff` is a saved version, such as `0.1.0`, or `@working`. `verify` checks the latest saved version, or `--version V`, its kept build and its release, and lists the zips of `exports/` that no release tag names; `--recompose true` also composes the release's zip again and compares it with the issued one. `machine show` takes a machine's `id` only through `--input`, because `--id` would be named after the setting `project.id`. Outside a project each refuses with `cli.project_required`; on a project that `design/` marks, `diff` is the FR-049 command and the others aren't offered. A folder that holds both markers is taken by its `design/`, while `benchhand mcp` binds it by its `benchhand.toml`. Without `--json` the text ends with the tool's payload as indented JSON. The tools change no project file; each call appends its audit line, and `diff` of `@working` creates the store's lock file under git's common folder when it is missing. | `read` | 3 | Built (design-v8.7 §13); `verify` with M4.7. |

No command moves the flow or writes a gate decision, except `debug call`, which goes through the server's tools. Only `debug call` may write under the record folder. `setup` writes only the main line, `rules compile` only the bundle of each list it compiles, `config set` only a `benchhand.toml`, and `install` only the `benchhand` entry of a host's own MCP configuration file and, for Claude Code, Codex, OpenCode and Kiro, the bootstrap skill file, and for the last three one agent profile for each role.

`doctor`, `setup`, `init`, `install`, `providers`, `rules compile`, `debug call`, the `config` commands and the read-only subcommands offer `--json`.

An `admin` tool runs only from its command. The registry leaves it out of the `mcp` and `debug` surfaces, so the MCP server doesn't offer it and `debug call` refuses it.

### `install`

`benchhand install --harness HOST [--user | --project DIR] [--serve] [--dry-run]` registers benchhand with an agent host. It runs the admin tool `harness.install` ([contract](contract/generated/harness/install.md)) and prints its envelope.

| Host | `--harness` | File | Format source |
| --- | --- | --- | --- |
| Claude Code, in a project | `claude-code --project DIR` | `DIR/.mcp.json` | [Claude Code MCP docs](https://code.claude.com/docs/en/mcp), project scope |
| Claude Code, for the user | `claude-code --user` | `~/.claude.json`, or `$CLAUDE_CONFIG_DIR/.claude.json` when that is set | the same page, user scope; [the `.claude` directory](https://code.claude.com/docs/en/claude-directory) and [environment variables](https://code.claude.com/docs/en/env-vars) for `CLAUDE_CONFIG_DIR` |
| Pi, in a project | `pi --project DIR` | `DIR/.pi/mcp.json` | Pi's `docs/mcp.md`, "Configure servers" |
| Pi, for the user | `pi --user` | `~/.pi/agent/mcp.json`, or `$PI_CODING_AGENT_DIR/mcp.json` when that is set | the same page |
| Codex, in a project | `codex --project DIR` | `DIR/.codex/config.toml` | [Codex MCP docs](https://developers.openai.com/codex/mcp), "Connect Codex to an MCP server" and the [configuration reference](https://developers.openai.com/codex/config-reference) |
| Codex, for the user | `codex --user` | `~/.codex/config.toml`, or `$CODEX_HOME/config.toml` when that is set | the same pages |
| OpenCode, in a project | `opencode --project DIR` | `DIR/opencode.json` | [OpenCode MCP servers](https://opencode.ai/docs/mcp-servers) and [config](https://opencode.ai/docs/config) |
| OpenCode, for the user | `opencode --user` | `~/.config/opencode/opencode.json`, or `$XDG_CONFIG_HOME/opencode/opencode.json` when that is set to an absolute path | the same pages |
| Kiro, in a project | `kiro --project DIR` | `DIR/.kiro/settings/mcp.json` | [Kiro MCP configuration](https://kiro.dev/docs/mcp/configuration/) |
| Kiro, for the user | `kiro --user` | `~/.kiro/settings/mcp.json` | the same page |
| Claude Desktop | `claude-desktop` | `~/Library/Application Support/Claude/claude_desktop_config.json` on macOS, `%APPDATA%\Claude\claude_desktop_config.json` on Windows, `~/.config/Claude/claude_desktop_config.json` on Linux | [MCP: connect to local servers](https://modelcontextprotocol.io/docs/develop/connect-local-servers) |

- The entry is `{"command": "<absolute path of the installed benchhand>", "args": ["mcp"]}` under `mcpServers.benchhand`. A registration for a folder that holds a `benchhand.toml` has `"args": ["mcp", "--project", "DIR"]`; one for any other folder has `"args": ["mcp"]`, and the server binds to the project the agent opens. With `--serve` the args end with `--serve`, so the host's server starts the bound project's `serve` beside it, and `doctor` passes that registration as the install's own. `DIR` is the folder the command is told (`--project DIR`) or the working directory, and can be any existing one: an empty folder, or a repository root whose projects lie in subfolders, takes the host's project file too. A path that doesn't exist, or isn't a folder, is refused with `harness.no_project`, and no host file is written. The refusal is still audited in the user's state folder. The path is checked as written, before `..` is collapsed or a link followed, so `removed/../workshop` is refused when `removed` isn't a folder. A folder that `design/` marks is refused with `project.old_layout`. The tool takes the folder as its `project` argument. Claude Desktop has only the user's file, so `--project` there writes the same file, and adds the `--project` argument to the saved command only when the folder holds a `benchhand.toml`.
- Every host but Claude Desktop with neither `--user` nor `--project` registers the working directory, whatever it holds. Pi reads a project's `.pi/mcp.json` only after the user trusts the project, so a Pi project install's result carries a `needs_user` next action that says so (`/trust`, then `/reload`). Pi gets no bootstrap skill. Codex reads a project's `.codex/config.toml` only for a trusted project, so a Codex project install's result carries a `needs_user` next action too. Claude Desktop with neither writes the user's registration. Giving both is a usage error.
- For Claude Code, `install` also writes the bootstrap skill, one file: `.claude/skills/benchhand/SKILL.md` in the project for `--project`, or `skills/benchhand/SKILL.md` in `CLAUDE_CONFIG_DIR`, else `~/.claude`, for `--user`. Its text is the server's bootstrap message, which points the agent at `flow.guide`, and the result's `skill` names the file and its change. `--dry-run` reports it and writes nothing. A later install replaces only that file, and leaves the user's other skills alone. The write keeps what it displaces (ADR-0026): the replaced file, and any save an editor made through a file it held open, stay under `.benchhand/recovered/` in the skill's folder, and a retry settles a write a kill left without replacing a newer edit. Nothing in that folder is removed, so the folder holds those recovery files beside `SKILL.md`. Claude Desktop gets no skill.
- Codex, OpenCode and Kiro each have their own entry, from their documentation. Codex's is a TOML table `[mcp_servers.benchhand]` with `command`, `args`, and `startup_timeout_sec` and `tool_timeout_sec` of 120. A larger value of the user's stays. `startup_timeout_ms`, the startup timeout's alias, is folded into `startup_timeout_sec`. OpenCode's is `mcp.servers.benchhand` with `"type": "local"` and `command` as one array, the program then its arguments. It has no timeout, and its startup timeout is 30 s unless a setting changes it. Kiro's is `mcpServers.benchhand` with `command` and `args`. A remote `benchhand` entry loses its remote keys, which are `url`, `auth`, `bearer_token_env_var`, `http_headers`, `env_http_headers`, `http_headers_helper`, `oauth_resource`, `oauth` and `scopes` for Codex, `url`, `headers` and `oauth` for OpenCode, and `url`, `headers`, `oauth` and `oauthScopes` for Kiro. A Codex file is edited as TOML with its comments and order kept. OpenCode also reads an `opencode.jsonc` beside `opencode.json`, so a folder that has one is refused with `harness.config_unreadable`, and left to hand registration.
- For Codex, OpenCode and Kiro, `install` also writes the bootstrap skill (`.agents/skills/benchhand/SKILL.md` for Codex in the project, and `~/.agents/skills/` for the user; `.opencode/skills/` and `~/.config/opencode/skills/`; `.kiro/skills/` and `~/.kiro/skills/`) and one agent profile for each role the flow names: `.codex/agents/<role>.toml` (`$CODEX_HOME/agents/` for the user), `.opencode/agents/<role>.md` (`~/.config/opencode/agents/`) and `.kiro/agents/<role>.json` (`~/.kiro/agents/`). A profile holds the role's name and description and the instruction to call `flow.guide` for that role (ADR-0011). A read-only role gets Kiro's `read` tool only, or OpenCode's deny rules for edit and shell; Codex's custom agents inherit the parent's permissions and have no such setting. Each profile is one file, replaced through a temporary file and a rename after the same re-read as the registration, and the result's `agents` lists them. The skills and profiles of the project are refused if a folder on the way is a link that leaves the project.
- Profiles are written as the skill is: by the one-path write, which keeps the file it replaces under `.benchhand/recovered/` in the agents folder. `.benchhand/profiles.json` there records the sha256 of each profile `install` wrote. A profile that is absent, already right, or holds exactly the recorded bytes is written. One that differs, because you edited it or made it yourself, is refused with `harness.profile_edited` naming the file, and nothing is written, the registration included. `--force` replaces it, and `harness.profile_replaced` says where its old bytes are kept. Codex's merge sets only the values that differ, so a comment on a key it leaves, or inside an array it leaves, stays. The comment of a folded `startup_timeout_ms` moves to `startup_timeout_sec` when that key is absent. Otherwise it stays as a comment line where the alias was, naming it, beside the inline comment of `startup_timeout_sec`. The comment of a removed remote key goes with it. `harness.profile_replaced` is reported only for a file the write confirms it moved aside: a file that an editor put back to the new text before the write is not reported as replaced. The record is written before the profiles with the old and the new bytes of each, and after them with the new alone. So a kill between leaves unedited profiles replaceable and an edited one still refused.
- The command is the `benchhand` beside the Python that runs the install, so the host doesn't depend on its own `PATH`. Run `install` again after the environment moves or `uv` replaces it.
- It merges. Every other server, every other key and the entry's own other keys stay in their order, except the launch settings. A project registration owns `command`, `args` and `cwd` of the `benchhand` entry: it replaces the first two (the result's `previous` names the old ones) and removes a `cwd` that isn't the folder's absolute path, because the host would start the server in another project and `project.open` of the folder would then be refused. The result names the removed `cwd` in `removed_keys` and `removed_cwd`, and the text output says "removed cwd". A `cwd` that is the folder stays. OpenCode's entry has no `cwd`. A user registration leaves a `cwd` alone. Install can't start a host, so no test launches Codex without roots; the tests read the saved entry back. A `benchhand` entry that chose a remote transport loses its `type` (unless `stdio`), `url`, `headers`, `headersHelper` and `oauth`, so the host starts the command; the result lists them in `removed_keys`.
- It works the whole result out before it writes, then writes through a temporary file and a rename. Immediately before the rename it reads the file again, and refuses with `harness.config_changed` if another writer changed it during the run. That narrows the race to a short window; it is no lock, as POSIX has no compare-and-rename.
- A file that is a link, dangling or not, is refused with `harness.config_linked`: neither the link nor what it points to is written. Replace the link with the file to register there.
- A project registration whose host folder (`.pi`, `.codex`, `.kiro`) is a link that leaves the project is refused with `harness.config_outside_project`, and nothing is written. A link that stays inside the project is followed. The user's file is looked up as before.
- An entry with `enabled: false` keeps the flag: install never turns it on. `benchhand doctor` reports a disabled entry, in the user file or the project file, as `fail`: `enabled: false` for Pi and Codex (the fix for Pi points to its `/mcp`) and `disabled: true` for OpenCode and Kiro.
- A file that isn't UTF-8 JSON or a JSON object (a TOML table for Codex), whose `mcpServers` or `benchhand` isn't an object (`null` included), that holds a key twice in one object, `NaN`, `Infinity` or a number past a float (such as `1e400`), or that is over 32 MiB before or after the merge, is refused with a finding that names it, and nothing is written. Exit 1. The file is written as strict JSON.
- A second run changes nothing (`unchanged`). `--dry-run` shows what would change (`would create`, `would update`) and writes nothing.
- Neither host documents a startup-timeout setting: Claude Code's `MCP_TIMEOUT` is an environment variable of the whole host, and a server's `timeout` limits a tool call. So `install` writes none. Claude Desktop ends a call before 75 s ([client support](client-support.md)), which job handles cover (ADR-0018).
- `doctor` reports each registration that `install` wrote (`host.claude_desktop`, `host.claude_code`, `host.claude_code_project`, `host.pi`, `host.pi_project`, and `host.codex`, `host.opencode` and `host.kiro` each with a `_project` row), in the same files `install` writes. The project rows are for a folder that holds a `benchhand.toml`: a registration for a folder without one, which starts `benchhand mcp` alone, is in no project row. It is `pass` while the entry is a stdio entry whose command is this benchhand and whose args are `mcp`, or `mcp --project DIR` on a folder that holds a `benchhand.toml` (in a project's `.mcp.json`, that project). It is `fail` with the `install` command to run otherwise, and `unknown` for a file that is there but can't be read as one JSON object. With none, one `skip` check. The project's `.mcp.json` is among the inputs its stamp lists. For Codex it is `fail` while `startup_timeout_sec` or `tool_timeout_sec` is missing, not a finite number or under 120 s. `startup_timeout_ms` alone counts as the startup timeout. It is also `fail` for a project that the user's Codex `config.toml` marks `trust_level = "untrusted"`, because Codex reads no `.codex/config.toml` of such a project. A project passes only with `trust_level = "trusted"`. The row is `unknown` when that file can't be read, or holds no trust level for the project, since the doctor can't tell whether Codex has asked. For OpenCode it judges the configuration OpenCode merges, in its documented precedence, lowest first: the global folder, the `opencode.json(c)` of each folder from the filesystem root to the project, the `.opencode/opencode.json(c)` of those folders, then the system folder (`/etc/opencode`). `.jsonc` files are read too, but with the standard JSON parser only: doctor can't verify a JSONC file, so one with comments or trailing commas makes the row `unknown`, with a fix that says so. The `benchhand` entry that counts is the highest file's, whole, because a higher file replaces the object. So a user registration that a project or system file disables, or replaces by an entry that fails, is `fail`. The row names that file in the `effective_file` fact, with the reason. The row is `unknown` for a file that can't be read. It is also `unknown` when a `.json` and `.jsonc` of one folder hold different entries, or different `mcp.timeout.startup` values that the entry's timeout depends on, because the documentation names no order between them. Its startup timeout (`timeout.startup` of that entry, else the last file's `mcp.timeout.startup`, else 30 s) is `fail` when invalid (not a positive whole number of milliseconds, or `timeout` not an object) or under 30 s. The row is also `unknown`, with a fix that names the source, while `OPENCODE_CONFIG`, `OPENCODE_CONFIG_DIR` or `OPENCODE_CONFIG_CONTENT` is set, or a project switch (`OPENCODE_CONFIG_PROJECT_DISABLE`, `OPENCODE_DISABLE_PROJECT_CONFIG`) is on, or the macOS managed preferences plist or the Windows `HKLM\SOFTWARE\Policies\opencode` `Config` value exists: OpenCode reads them and doctor doesn't. Codex follows `CODEX_HOME`. The agent profiles and skills aren't checked. The Codex and ChatGPT desktop app shares Codex's file, so one registration serves both. Each host of [ADR-0009](adr/0009-first-class-hosts.md) has an `install`.

### `serve`

`benchhand serve [--project DIR] [--open] [--port N]` is a small preview host for one project's kept builds. Design-v8.7 has no preview host: the viewer and the report are offline files in each build tree (§10, M4.1 and M4.2). `serve` shows them over HTTP (owner decision, 2026-12-24).

- **Where it listens.** It binds `127.0.0.1` only, on port `N` with `--port N`, else on a free port that the system picks. It prints the URL of the companion page on stdout. `--open` also opens the URL in the default browser, once the port listens. A browser launcher that waits for its browser to exit doesn't hold the host. A port it can't bind gives the finding `cli.port_unavailable` and exit 1.
- **Which project.** Its project is a folder whose `benchhand.toml` is a regular file inside it, as `benchhand mcp --project` binds one. With no `benchhand.toml` it is refused with `cli.project_required`, exit 1. It reads the project as an earlier `project.open` recorded it, and writes nothing to do so. A project that doesn't open is refused with the open's finding, such as `project.not_opened`, and the `project.open` call that goes on from there, exit 1. So is a project `benchhand.toml` that can't be read or isn't valid TOML, with the open's `settings.parse_error` or `settings.unreadable`. A user's `benchhand.toml` like that is still refused before the command runs, exit 2.
- **The companion page.** `/` is the companion (design-v8.8-m6 §M6.2, bead bhn-bn3w.9.5): one page that shows the record, the model and the checks of the project's saved versions. It is `ui/companion`, built by `task companion` into the package data of `benchhand-core` (`benchhand_core/companion`), which the wheel ships, so installing benchhand needs no Node. `serve` gives `/` (also `/index.html`) and the files that page loads (`/app.js`, `/css/...`, `/vendor/...`) as the regular files of that folder, listed again on each request, and nothing else: a path with `..`, a backslash or a NUL, a hidden name, a link, a folder or any file the folder doesn't hold is 404. Each of these answers carries a `Content-Security-Policy` that allows the page's own origin only (`default-src 'none'`, `script-src`, `style-src`, `font-src`, `connect-src` and `img-src` of `'self'`, `blob:` and `data:` only for bytes the page already holds, no frames, no forms, no `<base>`), and the page's own `index.html` holds the same policy in a `meta` element. The page reads the record from the read API below and the live stream, on its own origin, and writes, saves, builds and approves nothing. Its three.js is the one `ui/viewer` carries, and its fonts keep their SIL Open Font License files. `task companion-check` fails when the committed folder differs from a fresh build.
- **The model.** The companion draws each part smooth, in the look of the material its record names, with dark edges, a silhouette outline and a ground shadow (bhn-jddrf). **Fast preview** draws a plainer model instead, for a slow computer: the choice lasts until the tab closes. **Shade by** colours the surfaces by **Status** (the worst check of each part), **Change** (added, changed, removed or unchanged against the compared version) or **Kind** (made, bought or a stand-in), with a legend that counts the parts in each; **Off** keeps the materials. It also lasts until the tab closes, and applies in both looks and in every compare mode. In every mode a part's status shows apart from its surface: its outline, or a see-through part's edges, in the status colour, and on the Checks tab a label naming the result, which stays while the labels are off. The selection glows over the part and never hides its status. When a hidden part fails a check, the hidden count says so.
- **The builds index.** `/builds` (it was `/` before the companion) lists each saved version, newest first, with its kept build. For each build it links `viewer/index.html` and `report/index.html` when the receipt lists them. The kept build is the attached `builds/<V>`, when `attached_build` finds it whole, its large files included. When there is no build ref, it is the newest job directory of the version that holds the whole build its receipt lists. Its `outputs_present` must pass and find `env/lock.txt` and only outputs its receipt lists, as attach requires. A version with neither says why. Each answer judges the build again, so a large file removed or a build ref moved shows at once. The receipts of the 64 newest job directories are read once for all the versions. When there are more, a version none of them holds a build of says that only the newest were looked at, not that it has no build. A job directory without a receipt, such as a running build's, is never shown, so a build appears only once its receipt exists. The jobs journal isn't read, because a second process that opens it may write its sidecar files. So the index doesn't show a job's status. The viewer and report links of this index, `/v/<version>/<role>` below, are unchanged.
- **The files.** `/v/<version>/<role>` serves one output of that build, at the role its receipt lists exactly. The bytes are read again on each request: the blob of the build commit, or its file under `<C>/large/`, or the job directory's file, opened with no link followed. Each is held to the receipt row's sha256 and size, and read within 1 GiB. Any other path is 404 with a line that says why. That includes `..`, an absolute path, a file beside the outputs such as `receipt.json`, and a file changed or replaced by a link since the receipt was written. A request target that isn't a path is 400. A `.glb` is always `model/gltf-binary`. Every answer is `Cache-Control: no-store`.
- **The read API.** `/api/...` answers JSON over the saved versions, their kept builds and the record, one body per route in `contracts/serve/` (design-v8.8-m6 §M6.1, bead bhn-bn3w.9.1): `project`, `versions`, `parts/index`, `parts/<PN>`, `checks/<V>`, `flow`, `decisions`, `requirements`, `interfaces`, `bom`, `files/<V>`, `files/<V>/<path>` (the bounded file route, one regular file's bytes from the version's tree) and `model/<V>` (the build's GLB). A route with no `<V>` reads `?version=<V>`, else the newest saved version; it takes no other argument. The kept build of these routes is the attached `builds/<V>` only. A route that can't answer gives `serve/error`'s body: 400 for a malformed path or argument, 404 for a route, version, part, file or build that isn't there (`serve.not_built` for a version with no whole attached build), 405 for a method other than `GET` and `HEAD`, and 500 (`serve.read_failed`) for a record that doesn't load. A requirement is credited only by `requirements_met` for the version and its build; the author's `status = "met"` gives none. A file route names a file by its path in the tree, one segment at a time, and never a hidden segment, link or submodule.
- **The explorations.** `/api/explorations` lists each `explorations/EX-nnn-<slug>/` of a saved version's tree, and `/api/explorations/<EX>` gives one with each of its rounds (bead bhn-bn3w.9.29). Both read the version's tree, and `?version=<V>` names the version as on the other routes. Each concept gets a total derived from its scores. A concept that lacks a criterion's score is `incomplete` and has no total. A round's `fate_shown` is true only when its decision reads as `accepted` or `rejected` with the user's approval. Otherwise each concept's `fate` is null. A concept reads `chosen` only under an `accepted` decision. Under a rejected one its `fate` is null, and `round` keeps the round file's own status. Each exploration and each round names `first_version`, the oldest saved version that holds its file. A sketch links to the bounded file route.
- **The compare.** `/api/diff/<A>-<B>` is `serve/diff`'s body (bead bhn-bn3w.9.2). It holds `version.diff`'s entity diff of the two saved versions and one geometry row for each part of either tree. A part whose STEP data hash equal is `unchanged` by `hash`. Any other part both kept builds have a STEP of goes to the kernel's exact partition, under `model.diff`'s budget. A part the budget didn't reach is `unknown` with `diff.budget_exceeded`. A part whose build has no STEP of it is `unknown` with `diff.no_geometry`. A part the kernel gave no answer for, or that `serve` has no kernel provider for, is `unknown` with `diff.provider_failed`. No part with a missing answer reads `unchanged`. The entity diff is read at the commits the two sides pinned, so a tag moved during the request can't mix two commits. A complete body of two kept builds is cached at `.benchhand/cache/serve/diff/<buildA>-<buildB>.json`. A cached body is given again only while each part of the two manifests has one row, with its presence, and none is `unknown`. Deleting it loses nothing else, and the next request computes the same body again.
- **The events.** `/api/events` is a Server-Sent Events stream of `serve/events` (bead bhn-bn3w.9.3). Once a second it reads the project's version tags, build refs and release tags, the open's flow stage and the jobs journal. It sends `version.saved`, `build.queued`, `build.started`, `build.finished`, `build.attached`, `build.failed`, `release.composed` and `flow.stage_changed` as each happens. It holds at most 8 clients, and a ninth gets 503 `serve.too_many_clients`. A comment line goes out after 15 s with no event. A client that reconnects with a `Last-Event-ID` the 256-event ring still holds gets the events after it, and any other gets `resync` first. The journal is read from a copy of its file and its `-wal`, because SQLite's read-only open still writes the `-shm` index. So `serve` leaves `jobs.sqlite`, `-wal` and `-shm` as they are.
- **From MCP.** `serve.start` starts `serve` for the bound project inside the MCP server, on `127.0.0.1` and a free port, and gives its URL. A second call gives the same URL and starts nothing. `serve.status` says whether it runs, and `serve.stop` stops it, so its URL no longer answers. `benchhand mcp --serve` starts it as soon as the session is bound and logs its URL on stderr. Either way it is a thread of the server, so it ends when the server ends, also when the client goes away without `serve.stop` (bead bhn-bn3w.9.4).
- **What it changes.** Nothing of the record. It takes no store lock. Its only write is the compare cache, plus a request folder under `.benchhand/work/kernel/` that it removes. It answers each request in a thread of its own. Each read of a connection waits at most 10 s, which is a timeout on each read, not on the whole request.
- **Stopping.** Ctrl-C ends every event stream and stops it, and it exits 0.

### `init`

`benchhand init [FOLDER] [--allow-enclosing-repo] [--allow-new-identity]` creates a project without an agent host. It runs the tool `project.open` with `init: true` through the chain ([contract](contract/generated/server/project-open.md)) on `FOLDER`, or the working directory, and prints its envelope. Its result, its refusals and its exit code are the tool's.

- **What it writes.** `benchhand.toml` with a new project id, and `flow.toml` with the shipped check lists when the folder holds none. With no git repository holding the folder, it creates one with an unborn `main`. It also records this worktree's id and the folder's location, as every open does. The other files in the folder stay. When `init` creates the repository, it also sets `[git] branch = "always"` in `benchhand.toml`, a `benchhand.toml` already in the folder included, and leaves its other bytes as they were.
- **A repository above the folder.** When the git repository that holds the folder has its root above it, the first `init` in that worktree is refused with `git.enclosing_repo`, which names the root, and writes nothing. Exit 1. A fix line on stderr names the command that confirms the repository. `--allow-enclosing-repo` is that confirmation, the tool's `adopt_repository`: the project's history then goes into that repository.
- **A folder whose history holds another id.** When `benchhand.toml` names no project id but the repository's history holds versions, or a location record, of a project in that folder, `init` is refused with `project.identity_conflict`, which names that id, and writes nothing. Exit 1. Put the recorded `[project] id` back to keep the project. `--allow-new-identity` is the confirmation, the tool's `allow_new_identity`: the folder then gets a new project id, and the old project's tags stay in the repository with no project.
- **A folder that holds a project.** When the folder holds the project this worktree recorded there, `init` reopens it, keeps its id and writes no new `benchhand.toml`. Exit 0. A copy of that project in another folder of the same worktree is refused with `project.moved`, which names the original folder, and nothing is written. Exit 1.
- **Other refusals.** A folder in the prototype's layout (`design/` or `.benchhand/sealed/`) is refused before any call with `project.old_layout`, as every command refuses it, and exits 2. A folder that doesn't exist is the open's refusal, exit 1. Neither writes anything. Until the open succeeds, the folder isn't a project: a call refused before the open, such as one whose arguments break a `--limit` bound, writes nothing into it, and its audit entry goes to the user state directory.
- Once `init` has run, `setup --project FOLDER`, `doctor --project FOLDER` and every other command that works on a project run there.

### `debug call`

`benchhand debug call TOOL [JSON]` runs the tool through the chain, on surface `debug`, in process, with the registry that the MCP server also uses. The names it offers are the tools of that surface, which leaves out every `admin` tool. The arguments are the JSON text given, or standard input when it is `-`.

- An unknown name or an `admin` name is a usage error: nothing on stdout, the names the surface offers on stderr, exit 2.
- Text that isn't JSON gives the finding `cli.debug.json_invalid` at the argument, an `error` envelope, and exit 1.
- Valid JSON goes to the chain unchanged, so a schema failure or an argument over the budget is the chain's own finding.
- A call with no JSON argument sends `{}`. Standard input is read up to one byte past the chain's argument bound, so the chain refuses an oversized input with its own finding.
- The output is the envelope with `--json`. Without it, the text output shows the findings, then the payload as indented JSON.
- The exit code is the envelope's, by the table below.
- A tool that runs as a job answers `pending`. The command prints that envelope on stderr and waits for the job to end, then prints the job's final result, the envelope the chain's finaliser stamped and audited, on stdout and exits by it. A job that ended `interrupted` prints the `refused` result `jobs.not_finalised`, whose next action is the call that started the job. A wait that you interrupt with Ctrl-C prints the `refused` finding `jobs.not_finalised` that says the wait was interrupted, not that the job was, names the job id, and gives `jobs.result` of that job as the next action: the job may still run, or end `cancelled` as the command stops it. The wait is bounded by the long hook deadline in force (`providers.long_hook_timeout_s`) plus 60 s: a job still not over then, such as another process's running job that a keyed retry attached to, prints the `refused` finding `jobs.wait_timed_out` with `jobs.status` of the job as the next action. A run with no job service prints the `pending` envelope on stderr, leaves stdout empty and exits 1, so the start of a job never passes for its result. The run's job service is the project's, in a project on the v8 layout.

## Exit codes

The exit code comes from the envelope that the command prints. The envelope has no exit code field: its status, its verdict and the code of its first finding carry the code. One function, `exit_code` in `exit_codes.py`, makes the mapping.

A command exits 0 when it did what was asked, 1 when it refused or reports a failure, and 2 for a usage or infrastructure error only.

| Status | Verdict | First finding | Exit |
| --- | --- | --- | --- |
| `ok` | none or `pass` | any | 0 |
| `pending` | none | any | 0 |
| `ok` | `fail`, `unknown` or `not_assessed` | any | 1 |
| `refused` | none | any | 1 |
| `error` | none | any other code | 1 |
| `error` | none | under `infra.` | 2 |

`not_assessed` exits 1: nothing was checked, so it never passes. A report that is `unknown` exits 1 too, so `doctor` exits 1 while any required check is unknown.

The CLI keeps no list of finding codes. The producer of an infrastructure failure, such as a missing compile tool or a provider that can't start, puts a finding whose code starts with `infra.` first.

Two exits are not envelopes. A usage error, such as an unknown option or a malformed `--limit`, exits 2 before any call. An edge failure before dispatch, such as a tool registry that can't be read, exits 2 too.

A command run outside a project prints plain text, not an envelope, and exits 1 on a refusal. That 1 is the table's 1.

## Output

Each kind of outcome has one row.

| Outcome | stdout | stderr | Exit |
| --- | --- | --- | --- |
| Usage error, before any call | nothing | the usage message | 2 |
| Edge failure before dispatch, such as an unreadable registry | with `--json`, one `error` envelope whose first finding is `infra.`; otherwise nothing | the finding | 2 |
| Input that doesn't parse | the `error` envelope with the finding | nothing more | 1 |
| A refusal by the chain or the tool | the envelope | nothing more | by the exit table |
| A tool result (`ok` or `pending`) | the envelope, or its text | a one-line status, `<command>: <verdict or status>` | by the exit table |

The table holds for both modes. Without `--json`, stdout holds the text output in place of the envelope on the rows that print one. A usage error prints nothing on stdout in either mode.

The text output has one line for each finding: `<severity> <code> <location>: <message>`. The line after it, `  fix: <action>`, gives the fix. The first actionable finding comes first. A refusal ends with `refused: <reason>`. A command adds the lines of an `ok` payload: `config list` one line for each limit, and `doctor` its check table. A path under the home folder is shown as `~` in every human-readable stream.

`doctor` prints one block for each check: `<status> <id> (required|optional): <title>`, then its reason, its facts and its fix, each on a line of its own, and last a line for the report's status. That status covers the required checks only, and the line also counts how every required and every optional check ended. Each check that isn't `pass` or `skip` is also a finding of the envelope: code `doctor.<check id>.<status>` (a check of a provider has its family's code, `doctor.provider.environment.<status>`), severity `error` for a failed required check and `warning` otherwise, the check's fix as `action`, and the check id as `subject`. A finding about the user's `benchhand.toml` names it in `host_path` with `~` for the home folder. The text output prints such a finding once, in the check's block, and `--json` holds it as a finding.

## `--json`

- With `--json`, stdout holds exactly one result envelope, in the contract of [the envelope](contract/envelope.md), and nothing else. Progress and logs go to stderr.
- The CLI prints the whole result. The size bound of spec 008 applies to MCP results only, so the CLI never cuts an envelope.
- It never changes the envelope: the text equals what the MCP surface sends before its bound. A top-level field that is null is absent, as the contract has it.
- A usage error prints nothing on stdout, with `--json` or without it.
- An edge failure before dispatch prints the one `error` envelope whose first finding is `infra.edge_failed`, and exits 2.
- Text output and JSON show the same checks, statuses and fixes. `doctor --json` and the `env.doctor` tool give one report from one service.

## Configuration: `benchhand.toml`

`benchhand.toml` is one file format with two places.

| File | Location |
| --- | --- |
| The user's | The user configuration directory of the platform: `~/.config/benchhand/` on Linux, `~/Library/Application Support/benchhand/` on macOS, `%LOCALAPPDATA%\benchhand` on Windows. |
| The project's | The project root, beside the record folder `design/`. |

A missing file gives every setting its default. Each file is validated on its own against its contract before the two are merged, so a valid project value can't hide a broken user value. A file that doesn't parse or fails its contract gives a finding with the file, the line, the key and the expected type. A finding names the file and the key and leaves the value out. The CLI is configured only through this file and `--limit`: no setting has an environment variable. The edge reads each file once per run, and the stamp of a tool result names the bytes that the run used.

The shape of the file is one contract, [`config/benchhand`](contract/generated/config/benchhand.md), generated from `contracts/config/benchhand.tsp`. It composes the settings of other specs, each in its own table. Every table is optional, and an unknown table or key is an error.

| Table | Owner | Holds |
| --- | --- | --- |
| `providers` | spec 010 | The provider manifests that the user's file adds, `select`, the deadline overrides, `env_passthrough` and the host's timers and bounds. |
| `audit` | spec 011 | `retention_days` and `rotate_bytes` of the audit log. |
| `chain` | spec 011 | The bounds on a call's arguments. |
| `jobs` | spec 004 | The job journal's retention and the job limits. |
| `envelope` | spec 008 | The result bound and the limits of the saved results behind a handle. |
| `flow` | spec 001 | The flow engine's bounds. |
| `assembly` | spec 006 | The depth of an assembly. |
| `record` | spec 007 | The length of a quote and the largest record YAML file that the host parses. |
| `user` | bead bhn-41rth | `name`, who the user is: the approver that `release.approve` and `record.approve_decision` record when a call gives no `by`. |

A key that became a fixed constant or was removed is a retired key. Each file that has one gives the warning `settings.retired_key` with the file and the key, and the value is ignored. The warning is never an unknown-key error.

### Precedence

A setting comes from these layers, each overriding the ones before it:

1. its default;
2. the user's file;
3. the project's file;
4. a `--limit` option, for a registered limit only.

The rule is plain. A project's file may raise or lower any limit within the limit's range.

### Who is the approver

An approval call may leave out `by`. The tool then takes the name from `name` in the `[user]` table of the user's file, else from git's `user.name` for the project's repository, and records which in the approval's `by_source` (`config` or `git`). A `by` the call names always wins and is recorded as `call`. With no name from either place the call is refused (`release.approval_missing` or `decision.approval_missing`), and the message names both places.

`release.prepare` returns the name as `approver`, beside the gate view and outside its digest, so the agent shows it to the user and confirms it instead of asking.

Only the user's file sets `[user]`. A `[user]` table in a project's file gives the warning `settings.user_only` and is ignored, so a committed file never names the approver. The server reads the file once, at start, so a change takes effect on the next start. git's `user.name` is read as git resolves it for the repository, so the repository's own value comes before the global one. `GIT_AUTHOR_NAME` and the other identity variables belong to version saves and don't name an approver.

### Who may name a provider

Runnable providers come only from installed plugins and from `providers.manifests` in the user's file. A project's file can't add one.

- A `providers.manifests` entry in a project's file gives the warning `settings.provider_unauthorized` and adds nothing. The fix names the user's `providers.manifests`.
- `providers.select`, a list of provider names, narrows the set, and a project's value overrides the user's. When the merged configuration sets the key, only the providers it lists are used, and every other provider stays unstarted. When no file sets the key, every runnable provider is used. An empty list selects none. A name that no runnable provider has grants nothing and gives the warning `settings.provider_not_selectable`. A refused item of the list is dropped and the key still counts as set, so a refusal never widens the selection.
- A project's file may also override a provider's deadlines.
- A manifest entry in the old form `{ path, sha256 }` is read as its path. The hash is ignored, with the info finding `settings.provider_pin_ignored` once per process.

The command `provider trust` and the tool `provider.trust` don't exist. ADR-0026 removed both, and FR-078 of the spec replaced them with the rule above.

### How a file problem is reported

A file that exists and can't be read, parsed or checked leaves every setting in it unknown. Every command except `doctor` refuses to run then, with the loader's finding on stderr, and exits 2. `doctor` reports the finding as a failed `config` check and goes on. The same holds for a limit set to a value that can't be applied.

## Limits

A limit is a named number that bounds some work, written `<table>.<field>` as in `benchhand.toml`. One registry, in `benchhand_core.config.limits`, holds each limit with its owner, its default, its minimum, its ceiling and its unit. A value that a published contract, a protocol or a computed budget fixes isn't registered.

A limit's value comes from the layers of [Precedence](#precedence), and its source is `default`, `user`, `project` or `cli`. The source of a value from a file also names the file.

- A value outside the minimum and the ceiling is refused with `settings.limit_out_of_range`, naming the source, the key and the allowed range. The same holds for a value of the wrong type. Every command that reads the limit refuses with the finding, and `doctor` reports it as a failed `config` check and goes on.
- `--limit NAME=VALUE` takes a whole number, applies to the one run it is given on, and is never written. Give it once for each limit. A name that no entry has gives `settings.limit_unknown`. Both that and a value out of range are usage errors: exit 2, nothing on stdout. No tool input carries a limit, so an MCP caller can't pass one.
- `config list` shows every limit with its value, default, minimum, ceiling and source. `config get NAME` shows one. `--project DIR` names the project whose file joins the merge. Outside a project the merge has no project layer, and a `--project` that isn't a project is refused with `settings.no_project`.
- `config set NAME VALUE` writes the user's file, or with `--project DIR` that project's file. It keeps the file's comments, order and layout, changes no other key and creates a missing file. Before it writes, it refuses a name that no entry has and a value out of range, with the same codes. A retired key is refused as a name that no entry has.
- `doctor`'s `config` check lists, as a fact, each limit whose value isn't its default, with the value and its source.

`benchhand_core.config.limits` holds these entries:

| Limit | Owner spec | Default | Minimum | Ceiling | Unit |
| --- | --- | --- | --- | --- | --- |
| `assembly.max_depth` | 006 | 32 | 1 | 256 | levels |
| `audit.retention_days` | 011 | 30 | 1 | 480 | days |
| `audit.rotate_bytes` | 011 | 8,388,608 | 1 | 134,217,728 | bytes |
| `chain.max_arguments_bytes` | 011 | 1,048,576 | 1 | 16,777,216 | bytes |
| `chain.max_arguments_depth` | 011 | 64 | 1 | 256 | levels |
| `envelope.handle_max_rows` | 008 | 1,000 | 1 | 16,000 | entries |
| `envelope.handle_retention_days` | 008 | 14 | 1 | 224 | days |
| `envelope.result_bound_bytes` | 008 | 20,000 | 16,384 | 320,000 | bytes |
| `envelope.store_max_result_bytes` | 008 | 16,777,216 | 1 | 268,435,456 | bytes |
| `envelope.store_max_session_bytes` | 008 | 67,108,864 | 1 | 1,073,741,824 | bytes |
| `envelope.store_max_session_results` | 008 | 256 | 1 | 4,096 | entries |
| `evidence.job_threshold_bytes` | 007 | 268,435,456 | 1 | 4,294,967,296 | bytes |
| `evidence.job_threshold_packets` | 007 | 200 | 1 | 3,200 | entries |
| `flow.excerpt_max_chars` | 001 | 200 | 1 | 3,200 | chars |
| `flow.max_issues` | 001 | 100 | 1 | 1,600 | entries |
| `freecad.addon_fetch_timeout_s` | 015 | 600 | 1 | 9,600 | seconds |
| `freecad.probe_timeout_s` | 015 | 120 | 1 | 1,920 | seconds |
| `freecad.version_read_timeout_s` | 015 | 15 | 1 | 240 | seconds |
| `jobs.journal_max_rows` | 004 | 20,000 | 1 | 320,000 | entries |
| `jobs.journal_retention_days` | 004 | 30 | 1 | 480 | days |
| `jobs.log_max_bytes` | 004 | 16,777,216 | 1 | 268,435,456 | bytes |
| `jobs.max_running_jobs` | 004 | 8 | 1 | 128 | entries |
| `jobs.writer_hold_ms` | 004 | 2,000 | 1 | 32,000 | milliseconds |
| `jobs.writer_wait_ms` | 004 | 5,000 | 1 | 80,000 | milliseconds |
| `kernel.build_workers` | 016 | 4 | 1 | 64 | entries |
| `kernel.diff_reply_headroom_s` | 016 | 5 | 1 | 80 | seconds |
| `kernel.diff_time_budget_s` | 016 | 30 | 1 | 480 | seconds |
| `kernel.source_max_bytes` | 016 | 268,435,456 | 1 | 4,294,967,296 | bytes |
| `kernel.source_max_files` | 016 | 4,096 | 1 | 10,000 | entries |
| `providers.build_lock_wait_s` | 010 | 900 | 1 | 14,400 | seconds |
| `providers.build_queue_keys` | 010 | 16 | 1 | 256 | entries |
| `providers.build_timeout_s` | 010 | 900 | 1 | 14,400 | seconds |
| `providers.download_max_bytes` | 010 | 2,147,483,648 | 1 | 34,359,738,368 | bytes |
| `providers.download_timeout_s` | 010 | 600 | 1 | 9,600 | seconds |
| `providers.hook_timeout_s` | 010 | 300 | 1 | 4,800 | seconds |
| `providers.initialize_timeout_s` | 010 | 60 | 1 | 960 | seconds |
| `providers.long_hook_timeout_s` | 010 | 3,600 | 1 | 57,600 | seconds |
| `providers.request_queue_length` | 010 | 64 | 1 | 1,024 | entries |
| `providers.shutdown_timeout_s` | 010 | 5 | 1 | 80 | seconds |
| `providers.stderr_ring_bytes` | 010 | 65,536 | 65,536 | 1,048,576 | bytes |
| `providers.stderr_tail_bytes` | 010 | 4,096 | 1 | 65,536 | bytes |
| `providers.warm_pool_size` | 010 | 4 | 1 | 64 | entries |
| `server.max_in_flight_calls` | 014 | 8 | 1 | 64 | entries |
| `server.max_request_bytes` | 014 | 2,097,152 | 1,048,576 | 33,554,432 | bytes |
| `server.max_waiting_calls` | 014 | 64 | 0 | 1,024 | entries |
| `server.roots_discovery_timeout_s` | 014 | 2 | 1 | 32 | seconds |
| `server.shutdown_grace_s` | 014 | 10 | 1 | 160 | seconds |

Bead `bhn-isx4j` retires the two keys of the `record` table, which nothing read: `record.yaml_max_bytes`, since the record store that applied it went in M5.7 slice (f), and `record.quote_max_chars`, since the record rules went in slice (f2). A violation's quote is cut at a fixed 120 characters. A file that sets either still loads, with `settings.retired_key`, and `config list` shows neither.

Two keys were registry entries that nothing read. Bead `bhn-04j49` retires them: `flow.escalate_after_attempts` and `flow.max_view_packets`. Every open finding that fails or reads unknown asks the owner, with no count of attempts (spec 001, FR-070, amended 2026-12-20). Bead `bhn-mol-g7o.25` holds the count. No issue view holds packets. A file that sets one still loads, with `settings.retired_key`. Each returns as a setting with the code that reads it. Every command reads every other entry above from the limits in force for the call. Three entries are the exception. `freecad.probe_timeout_s` is accepted and resolved, and nothing reads it: `benchhand freecad probe` runs under the host's call deadline instead. `server.max_in_flight_calls` and `server.max_waiting_calls` are the others. Version 0.3.0 accepts and resolves both, but enforces neither: `benchhand mcp` runs tool execution one call at a time, whatever `server.max_in_flight_calls` says, and no call is refused for `server.max_waiting_calls` (bead `bhn-l4na2` holds the call budgets).

A server that `benchhand mcp` starts with no `--project` resolves a project's limits when `project.open` binds it. It merges the user's file, that project's file and `--limit`, in the order of [Precedence](#precedence). An explicit `project.open` reads the project's `benchhand.toml` twice, before it writes anything and again just before it binds; the binding keeps that last read as its snapshot, and nothing reads the file again for the binding. A call keeps the snapshot it was admitted under to its end, so a binding that the root discovery makes meanwhile reaches only the next call. A call on that project can find the file unreadable, or a limit set to a value that the loader can't apply. The loader then refuses the call with its own finding until someone fixes the file. The server's own limits (`server.*`) follow the binding where the transport can follow it. `server.max_request_bytes` applies from the binding on when the project lowers it, and never rises above the start's value, because the transport's body cap is fixed at start. A project value that leaves less than 64 KiB between the request bound and `chain.max_arguments_bytes` is ignored for that limit alone, with `settings.limit_out_of_range`, and the binding goes ahead. `server.shutdown_grace_s` is the bound project's. `server.roots_discovery_timeout_s` is the start's, because the discovery runs before any project binds. A project file that the loader refuses leaves the session unbound.

`providers.download_timeout_s` and `providers.download_max_bytes` bound the downloads of a provider's environment build (the packages `uv` fetches). They are not the bounds of `setup`'s FreeCAD download. Those are the fixed `DOWNLOAD_TIMEOUT_S` (30 minutes) and `DOWNLOAD_MAX_BYTES` (2 GiB) of `benchhand_core.env.limits`, because that one file is far larger than a provider's packages. `providers.stderr_ring_bytes` has a minimum equal to its default on purpose. Its smallest size is the ceiling of `providers.stderr_tail_bytes`, so a tail always fits the ring. A project can only raise it.

Spec 009's own bounds are not registry entries. The `doctor` probe's time and output cap, and the download and extraction bounds of `setup`, are fixed constants in `benchhand_core.env.limits`, and the walk of `rules compile` has no bound. The project retired the old keys for them.
