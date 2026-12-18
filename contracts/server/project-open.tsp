// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/server/project-open/")
namespace Server.ProjectOpen;

const ProjectOpenTool: Tool.Descriptor.ToolDescriptor = #{
  name: "project.open",
  title: "Open a project",
  description: "Reports the project this session is bound to: its folder, what set it and whether the calling client's sandbox is read-only. With `folder`, an absolute path, binds the session to that folder when no project is bound yet and the folder holds a record. A session holds one project: a folder with no record, or a folder other than the bound project, is refused and the session keeps its project. Writes nothing in the project.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: #{
    read_only: true,
    destructive: false,
    idempotent: true,
    open_world: false,
  },
};

/** Provisional: the arguments of project.open, which reports or sets the session's project and writes nothing in it (spec 014, FR-027 and FR-028). Without folder it reports the bound project; with folder it binds the session to that folder when none is bound and the folder holds a record. The root carries the ProjectOpenTool descriptor, and the payload is ProjectOpenPayload. A folder with no record, and a folder other than the bound project, are refused with a reason and a next action, never a payload */
@summary("project.open arguments, provisional")
@id("https://benchhand.github.io/benchhand/contracts/server/project-open.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-tool", ProjectOpenTool)
@extension("x-tool-payload", ProjectOpenPayload)
model ProjectOpenInput {
  /** The folder to bind the session to, an absolute path; absent reports the bound project */
  folder?: project_folder;
}

/** The session's project: its folder and what set it, both absent when no project is bound, and the calling client's sandbox state: whether that client's host reports a read-only sandbox (spec 014, FR-027 and FR-029). Read-only is the calling client's state, not the project's: it is never another client's state, and it is reported, never refused, so no write tool is refused for it. That the folder holds a record is a tool rule, not a schema rule */
@extension("dependentRequired", #{ root: #["source"], source: #["root"] })
model ProjectOpenPayload {
  /** The bound project's folder, resolved; absent when no project is bound */
  root?: project_folder;

  source?: binding_source;

  /** Whether the calling client's host reports a read-only sandbox for that client, such as Codex's codex/sandbox-state; never another client's state (FR-029) */
  read_only: boolean;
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
@@example(ProjectOpenPayload, #{ read_only: false });
@@example(
  ProjectOpenPayload,
  #{ root: "/home/dev/lamp", source: "project_open", read_only: false }
);
@@example(
  ProjectOpenPayload,
  #{ root: "/home/dev/lamp", source: "root", read_only: true }
);
