// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../jobs/job.tsp";
import "../store/manifest.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}server/project-open/")
@extension(
  "x-history",
  #[
    #{
      version: "0.7.0",
      note: """
        `server/project-open.schema.json` 0.7.0 closes two ways `project.open` let an agent go wrong in the owner's rc.11 walkthrough (beads `bhn-2dij7`, `bhn-4qttp`). First, a call with no `folder` in a session with no bound project is now refused with `project.not_bound` and a next action that needs the user, where it answered `ok` with a payload that held no `root`: an open that opened nothing read as one that worked. The tool's description and the input's `folder` description say so. The payload keeps its optional `root`, `source` and `project_id`, so no payload that was valid stops being valid. Second, the input gains `init_confirmation`, an optional string: the token that confirms an `init` which would create a project. In a server's session an `init` in a folder that holds no project is refused with `project.init_unconfirmed` unless it carries the token that a refusal of `project.open` gave for that folder, in its next action's arguments, which also needs the user. A run of one command, such as `benchhand init`, takes none. A new optional field is additive, so the minor version goes up. Migration note: a 0.6.0 caller that called `project.open` with no folder and no bound project now gets a refusal, and one that called it with `init` in a folder with no project gets the refusal first and calls again with the token.
        """,
    },
    #{
      version: "0.6.0",
      note: """
        `server/project-open.schema.json` 0.6.0 makes the builds an open starts by itself visible (owner's rc.11 walkthrough; bead `bhn-2folh`). Open step 5 queues a `model.build` job of each saved version that has neither a build nor a failed build (design-v8.7 §5 Open), and the agent saw none of them, so it built the same versions again. `ProjectOpenPayload` gains the optional `builds`, at most 1,000 `ProjectOpenBuild` rows, each the `version` and the `job_id` of the job that builds it, one this open started or a running one it follows; absent when the open queued none. An open starts at most as many builds as `builds` names; a version past that, or whose start the job service refused, as at its capacity, isn't named and stays queued for the next open. The descriptor's description says so. Migration note: a consumer may ignore `builds`; an agent that wants a version built follows its job rather than call `model.build` again.
        """,
    },
    #{
      version: "0.5.0",
      note: """
        `server/project-open.schema.json` 0.5.0 adds the identity guard on `init` (bead `bhn-9us1z`). The input gains `allow_new_identity`, an optional boolean: the user's confirmation that `init` may give a folder a new project id although the repository's history holds versions, tags or location refs of another project in that folder. Without it such an `init` is refused with `project.identity_conflict`, which names the recorded id to keep, and writes nothing. A new optional field is additive, so the minor version goes up. Migration note: a 0.4.0 call stays valid; a 0.4.0 caller that runs `init` in a folder whose `benchhand.toml` lost its id but whose history holds another project's versions now gets `project.identity_conflict`, with the call that adds `allow_new_identity` as its next action.
        """,
    },
    #{
      version: "0.4.0",
      note: """
        `server/project-open.schema.json` 0.4.0 adds the ask-once step before Open adopts an enclosing repository (design-v8.7 §1; ADR-0032, decision 5; bead `bhn-qod5g`). The input gains `adopt_repository`, an optional boolean: the user's confirmation that the git repository whose root lies above the folder holds the project. The first open of such a folder in a worktree without it is refused with `git.enclosing_repo`, which names the repository's root, and writes nothing. The open with it records `<W>/location`, and that ref is the recorded answer: a later open in the same worktree doesn't ask again, while another worktree or clone asks once for itself. A new optional field is additive, so the minor version goes up. Migration note: a 0.3.0 call stays valid; a 0.3.0 caller that opens a folder below its repository's root for the first time in a worktree now gets `git.enclosing_repo`, with the call that adds `adopt_repository` as its next action.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `server/project-open.schema.json` 0.3.0 makes `project.open` the v8 Open (design-v8.7 §§1, 5 Open; bead `bhn-yxm1r.6`). The input gains `init`, an optional boolean that creates the project in a folder that holds none. The payload gains `project_id`, the ULID from `benchhand.toml`, and `dependentRequired` now asks for `root`, `source` and `project_id` together. The descriptor's access becomes `write` and its `read_only` annotation false: Open writes the worktree id, the location ref and, with `init`, `benchhand.toml` and a repository. A new optional field is additive, so the minor version goes up. Migration note: a call or payload of 0.2.0 without `project_id` and `root` stays valid; a 0.2.0 payload with a `root` lacks the `project_id` that 0.3.0 asks for, and no such payload was ever sent, because the tool had no body.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `server/project-open.schema.json` (version `0.2.0`) is provisional. Its root, `ProjectOpenInput`, is the arguments of `project.open`: an optional `folder`, an absolute path, and no other key (spec 014, FR-027 and FR-028). The root carries the `ProjectOpenTool` descriptor: access `read`, stage-gate class `none`, mode `sync`, no key field, phase 3, no flag, and read-only annotations. Its `$defs` hold the payload, `ProjectOpenPayload`, which requires `read_only`, a boolean, the calling client's sandbox state and never another client's (FR-029), and holds `root`, the bound folder, and `source`, what bound it: `option`, `root`, `working_directory` or `project_open`. Both are absent when no project is bound, and `dependentRequired` asks for one with the other. A folder with no record, and a folder other than the bound project, are the envelope's `refused` with a next action, never a payload. The tool checks that the folder holds a record. It stays at 0.x when the tool is registered (ADR-0026, cut 13). Spec 014 owns it. Migration note: none, because no message of this shape existed before.\n
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `server/project-open.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Server.ProjectOpen;

const ProjectOpenTool: Tool.Descriptor.ToolDescriptor = #{
  name: "project.open",
  title: "Open a project",
  description: "Opens the project in a folder and binds this session to it. Without arguments it opens the bound project, and with none bound it is refused with `project.not_bound`, which asks the user for the folder. With `folder`, an absolute path, it binds the session to that folder when no project is bound yet. Open uses the git repository that holds the folder, or creates one with an unborn main when none does, and records this worktree's id and the folder's place in it. It refuses a repository that libgit2 can't open, a copy of the project's folder in the same worktree, a folder in the prototype's layout, and a folder with no project. With `init` true it creates the project in a folder that holds none, writing the project id to benchhand.toml; a server's session needs the user's yes first: the call is refused with `project.init_unconfirmed` unless it carries `init_confirmation`, which only that refusal gives. When the repository's root lies above the folder, the first open in a worktree asks the user once: it refuses with a finding that names the root until a call with `adopt_repository` true confirms that repository, and the location it then records is the answer. A session holds one project: a folder other than the bound project is refused and the session keeps its project. A refused open writes nothing. It reports whether the calling client's sandbox is read-only. An open starts a build job of each saved version that has no build, by itself, and the payload's builds names each version with its job: jobs.status follows it, and a model.build of that version while it runs follows the same job.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: #{
    read_only: false,
    destructive: false,
    idempotent: true,
    open_world: false,
  },
};

/** Provisional: the arguments of project.open, which opens the session's project and binds the session to it (spec 014, FR-027 and FR-028; design-v8.7 §§1, 5 Open). Without folder it opens the bound project, or is refused when none is bound; with folder it binds the session to that folder when none is bound and the folder holds a project. init creates the project in a folder that holds none. The root carries the ProjectOpenTool descriptor, and the payload is ProjectOpenPayload. Every refusal is the envelope's refused or error with a finding, never a payload */
@summary("project.open arguments, provisional")
@id("${ID_PREFIX}server/project-open.schema.json")
@extension("x-version", "0.7.0")
@extension("x-status", "provisional")
@extension("x-tool", ProjectOpenTool)
@extension("x-tool-payload", ProjectOpenPayload)
model ProjectOpenInput {
  /** The folder to bind the session to, an absolute path; absent opens the bound project, and is refused when none is bound */
  folder?: project_folder;

  /** Create the project when the folder holds none: write a new [project] id to benchhand.toml, creating the file when it is absent. A folder that holds a project opens as it is. Refused where a recovery of this folder is pending, and in a folder in the prototype's layout */
  `init`?: boolean;

  /** The user's confirmation that the git repository whose root lies above the folder holds the project. The first open of the folder in a worktree needs it; the location ref that open records keeps the answer, so a later open there doesn't ask again. Without it, such an open is refused with git.enclosing_repo, naming the repository's root, and writes nothing */
  adopt_repository?: boolean;

  /** The user's confirmation that init may give the folder a new project id although the repository's history holds versions, tags or location refs of another project in that folder, which the new id leaves with no project. Without it, such an init is refused with project.identity_conflict, which names the recorded id to keep, and writes nothing */
  allow_new_identity?: boolean;

  /** The confirmation of an init that creates a project, which a server's session needs: the token that the refusal `project.init_unconfirmed` or `project.not_found` gave for this folder, in its next action's arguments. The user's yes comes before the call that carries it. A run of one command takes none */
  @pattern("^[0-9a-f]{32}$")
  init_confirmation?: string;
}

/** The session's project: its folder, what set it and its id, all present in every payload a 0.5.0 server gives, since a call with no bound project is refused, and the calling client's sandbox state: whether that client's host reports a read-only sandbox (spec 014, FR-027 and FR-029). Read-only is the calling client's state, not the project's: it is never another client's state, and it is reported, never refused, so no write tool is refused for it. That the folder holds a record is a tool rule, not a schema rule */
@extension(
  "dependentRequired",
  #{ root: #["source", "project_id"], source: #["root"], project_id: #["root"] }
)
model ProjectOpenPayload {
  /** The bound project's folder, resolved; absent only from the payload of a server before 0.5.0 with no project bound */
  root?: project_folder;

  source?: binding_source;

  /** The project id from benchhand.toml, a ULID; absent only from the payload of a server before 0.5.0 with no project bound */
  @pattern("^[0-9A-HJKMNP-TV-Z]{26}$")
  project_id?: string;

  /** Whether the calling client's host reports a read-only sandbox for that client, such as Codex's codex/sandbox-state; never another client's state (FR-029) */
  read_only: boolean;

  /** The build job of each saved version with no build that this open started by itself, or a running one it follows (design-v8.7 §5 Open step 5), at most 1,000; a version whose start was refused, as at the job service's capacity, or past the bound isn't named and stays queued for the next open; absent when none started */
  @minItems(1)
  @maxItems(1000)
  builds?: ProjectOpenBuild[];
}

/** A version's build job an open started by itself: the version and the job, which jobs.status follows */
model ProjectOpenBuild {
  version: Store.Manifest.ManifestSemver;
  job_id: Jobs.Job.JobId;
}

/** What bound the session's project: option, the --project option at start; root, a root the client lists; working_directory, the server's working directory once root discovery ends; project_open, a call to project.open */
union binding_source {
  "option",
  "root",
  "working_directory",
  "project_open",
}

/** An absolute path: a / or a drive letter with its separator first, and no control character (U+0000 to U+001F, U+007F) */
@pattern("^(/|[A-Za-z]:[\\\\/])[^\\u0000-\\u001f\\u007f]*$")
scalar project_folder extends string;

@@example(ProjectOpenInput, #{});
@@example(ProjectOpenInput, #{ folder: "/home/dev/lamp" });
@@example(ProjectOpenInput, #{ folder: "/home/dev/lamp", `init`: true });
@@example(
  ProjectOpenInput,
  #{ folder: "/home/dev/repo/hw/lamp", `init`: true, adopt_repository: true }
);
@@example(
  ProjectOpenInput,
  #{ folder: "/home/dev/lamp", `init`: true, allow_new_identity: true }
);
@@example(ProjectOpenPayload, #{ read_only: false });
@@example(
  ProjectOpenPayload,
  #{
    root: "/home/dev/lamp",
    source: "project_open",
    project_id: "01KDFZ8Q3M6V0R5T2N7XWJ4C9B",
    read_only: false,
  }
);
@@example(
  ProjectOpenPayload,
  #{
    root: "/home/dev/lamp",
    source: "root",
    project_id: "01KDFZ8Q3M6V0R5T2N7XWJ4C9B",
    read_only: true,
  }
);
@@example(
  ProjectOpenPayload,
  #{
    root: "/home/dev/lamp",
    source: "project_open",
    project_id: "01KDFZ8Q3M6V0R5T2N7XWJ4C9B",
    read_only: false,
    builds: #[
      #{ version: "0.2.0", job_id: "01KDG1JK4V2X6C8M0N2P4Q6R8S" },
      #{ version: "0.3.0", job_id: "01KDG1JK5W3Y7D9N1P3Q5R7S9T" }
    ],
  }
);
