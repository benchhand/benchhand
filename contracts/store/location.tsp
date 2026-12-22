// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The worktree's location record, the blob of <W>/location = refs/benchhand/<project-id>/wt/<wtid>/location
// (design-v8.7 §§1, 3; bead bhn-yxm1r.6). The first open in a worktree creates it; a later open compares the folder
// it was called on with it and gives project.moved when they differ.

import "@typespec/json-schema";
import "../config/benchhand.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/location/")
namespace Store.Location;

/** Provisional: where this worktree's project lives, the blob that <W>/location names. project_path is the project folder's path relative to the worktree root, with / separators, and "." for the root itself. The object is closed (design-v8.7 §1, Project location) */
@summary("WorktreeLocation")
@id("https://benchhand.dev/contracts/store/location.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model WorktreeLocation {
  project_path: Config.Benchhand.ProjectRelativePath | ".";
}

@@example(WorktreeLocation, #{ project_path: "hw/lamp" });
@@example(WorktreeLocation, #{ project_path: "." });
