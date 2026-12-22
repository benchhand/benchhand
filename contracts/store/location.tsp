// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The worktree's location record, the blob of <W>/location = refs/benchhand/<project-id>/wt/<wtid>/location
// (design-v8.7 §§1, 3; bead bhn-yxm1r.6). The first open in a worktree creates it; a later open compares the folder
// it was called on with it and gives project.moved when they differ.

import "@typespec/json-schema";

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
  project_path: WorktreeRelativePath | ".";
}

/** A folder's path relative to the worktree root, as the host names it, with / separators: not absolute, normalised (no empty, . or .. segment, and no trailing /), and no control character (U+0000 to U+001F, U+007F), the rule of project.open's absolute folder. Any other character a host path holds, such as : in hw/lamp:rev-b, is kept */
@pattern("^[^/\\u0000-\\u001f\\u007f]+(/[^/\\u0000-\\u001f\\u007f]+)*$")
@extension("not", #{ pattern: "(^|/)\\.{1,2}(/|$)" })
scalar WorktreeRelativePath extends string;

@@example(WorktreeLocation, #{ project_path: "hw/lamp" });
@@example(WorktreeLocation, #{ project_path: "." });
@@example(WorktreeLocation, #{ project_path: "hw/lamp:rev-b" });
