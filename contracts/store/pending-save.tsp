// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The pending-save record, save.json in the commit that <W>/pending-save names while a named save runs (design-v8.7
// §§3, 5 Named save, 12; bead bhn-gp6tx.9). Its commit's parent is the version commit, so the version stays
// reachable until the save is settled. The format field is the record's format dispatch key [C-40].

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../process/check-result.tsp";
import "./intent.tsp";
import "./manifest.tsp";
import "./result.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/pending-save/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.0",
      note: """
        `store/pending-save.schema.json` version `0.3.0` narrows `SaveDisposition` and `PendingSaveRecord` to the records step 8 writes (design-v8.7 §12; bead `bhn-gp6tx.10`, M2.9), since a recovery decides from the disposition whether it writes. An `allOf` of conditionals asks `integrated` for a null `reason`, `skipped` for a reason of a skip and no `worktree_conflicts` or `recovered`, and `checkout_not_updated` for a reason of its own. `branch_checked_out` needs `checked_out_in`, the other worktree's folder, and no other reason has it. `index_installed` is true exactly when the outcome is `integrated`. `SkipReason` gains `submodule`, a path the save changes that is a submodule, and `branch_checked_out`, the branch checked out in another worktree. A record that `0.2.0` accepted with a contradiction is refused, a breaking change that a 0.x contract announces with a minor version. Every record benchhand wrote is one of the shapes `0.3.0` keeps. Migration note: none, because no producer wrote a contradictory record.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `store/pending-save.schema.json` version `0.2.0` is additive (design-v8.7 §12; bead `bhn-gp6tx.10`, M2.9, which builds the branch, worktree-file and index update of save step 8). `PendingSaveRecord` gains the optional `branch_always`, whether the captured config's `[git] branch` is `always`, so the step 8 a recovery runs decides as the save would; a `0.1.0` record has none, which reads as false, so it stays tag only. `SaveDisposition` gains the optional `worktree_conflicts`, the paths step 4 kept with the user's bytes, and `recovered`, the slots it named, for an `integrated` outcome. `SkipReason` gains `in_progress`, `filtered_path`, `index_busy`, `index_too_large`, `index_differs`, `branch_moved` and `lock_lost` for a skip, and `index_lock_lost` and `head_moved`, with `branch_moved`, for `checkout_not_updated`. Migration note: none, because a reader of `0.1.0` records reads them unchanged.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `store/pending-save.schema.json` (version `0.1.0`) is provisional and new. Its root, `PendingSaveRecord`, is `save.json` in the commit that `<W>/pending-save` names while a named save runs (design-v8.7 §§3, 5 Named save, 12; bead `bhn-gp6tx.9`). It holds `format` (`benchhand.pending-save/1`, the format dispatch key [C-40]), `op_id`, `project_path`, `tag`, `tag_object`, `version_commit`, the pinned `head`, `old_tip`, `disposition`, `index_installed`, `worktree_plan`, whose paths are `store/intent`'s `PlanPath`, and the facts of the save's reply that no later read can rebuild: its `findings`, its save `checks`, its `suggestion` and `branch_never`, so the result step 9 writes is the reply the save gave, whichever process runs step 9. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.PendingSave;

/** Provisional: a running named save, save.json of the commit that <W>/pending-save names (design-v8.7 §5 Named save). op_id is the caller's id of the call, which the tag object carries and which keys its result. tag is the version tag's name, without refs/tags/, and tag_object the annotated tag object its create publishes. version_commit is the version commit C. head is what HEAD named at the pin, and old_tip the commit it resolved to then, H0, or null for an unborn branch. disposition is null until the save decides what step 8 does with the branch, the index and the worktree files; index_installed says whether §12 installed C's entries in the index. worktree_plan is the write plan for .gitignore and .benchhand/version/**. findings, checks, suggestion and branch_never are what the reply says besides the version: the warnings and notes of the capture, the derivation, the machines and the suggestion; the save checks; the suggestion; and whether the captured config's [git] branch is never, so a tag-only skip is what the user asked for and the reply names no git.branch_skipped. branch_always says whether that [git] branch is always, so step 8 may move the branch; absent, as in a record of 0.1.0, it is false. The object is closed */
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ index_installed: #{ `const`: true } } },
      then: #{
        properties: #{
          disposition: #{
            type: "object",
            properties: #{ outcome: #{ `const`: "integrated" } },
          },
        },
      },
    },
    #{
      `if`: #{
        properties: #{
          disposition: #{
            type: "object",
            properties: #{ outcome: #{ `const`: "integrated" } },
          },
        },
      },
      then: #{ properties: #{ index_installed: #{ `const`: true } } },
    }
  ]
)
@summary("PendingSaveRecord")
@id("https://benchhand.dev/contracts/store/pending-save.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
model PendingSaveRecord {
  format: "benchhand.pending-save/1";
  op_id: Store.Intent.Ulid;

  /** The project folder's path relative to the worktree root, with / separators, and "." for the root itself */
  project_path: Store.Intent.ProjectFolderPath | ".";

  tag: TagName;
  tag_object: Store.Intent.ObjectId;
  version_commit: Store.Intent.ObjectId;
  head: PinnedHead;
  old_tip: Store.Intent.ObjectId | null;
  disposition: SaveDisposition | null;
  index_installed: boolean;
  worktree_plan: Store.Intent.PlanPath[];
  findings: Common.Finding.Finding[];
  checks: Process.CheckResult.CheckResult[];
  suggestion: SaveSuggestion;
  branch_never: boolean;
  branch_always?: boolean;
}

/** The suggested next version of a save: previous, the version it follows, or null for the first; suggested, the version the suggester gave; bump and reasons, the bump it suggested and why, null and empty for the first version */
model SaveSuggestion {
  previous: Store.Manifest.ManifestSemver | null;
  suggested: Store.Manifest.ManifestSemver;
  bump: Store.Manifest.ManifestBumpLevel | null;
  reasons: Store.Manifest.ManifestBumpReason[];
}

/** A version tag's name without refs/tags/: the tag prefix and the semver, with no / and no control character */
@minLength(1)
@maxLength(512)
@pattern("^[^/\\u0000-\\u001f\\u007f]+$")
scalar TagName extends string;

/** What HEAD named at the pin: a branch, by its full ref name, or detached, with branch null. oid is the commit it resolved to, or null for an unborn branch */
model PinnedHead {
  kind: "branch" | "detached";
  branch: string | null;
  oid: Store.Intent.ObjectId | null;
}

/** What step 8 of a named save decided for the branch, the index and the worktree files. outcome integrated moved them to C; skipped left them, with the reason; checkout_not_updated saved the version and left the checkout, with the reason (design-v8.7 §12). worktree_conflicts lists each worktree-plan path whose bytes step 4 kept as the user's, and recovered each slot step 4 named as write.recovered: for integrated, where the index holds C's blob for each path, and for checkout_not_updated once step 4 ran; a skip ran no step 4 and has neither. integrated has no reason, and each other outcome has one of its own */
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ outcome: #{ `const`: "integrated" } } },
      then: #{ properties: #{ reason: #{ type: "null" } } },
    },
    #{
      `if`: #{ properties: #{ outcome: #{ `const`: "skipped" } } },
      then: #{
        properties: #{
          reason: #{
            `enum`: #[
              "detached",
              "tag_only",
              "in_progress",
              "filtered_path",
              "submodule",
              "branch_checked_out",
              "index_busy",
              "index_too_large",
              "index_differs",
              "branch_moved",
              "lock_lost"
            ],
          },
        },
        not: #{
          anyOf: #[
            #{ required: #["worktree_conflicts"] },
            #{ required: #["recovered"] }
          ],
        },
      },
    },
    #{
      `if`: #{ properties: #{ outcome: #{ `const`: "checkout_not_updated" } } },
      then: #{
        properties: #{
          reason: #{
            `enum`: #[
              "index_lock_lost",
              "head_moved",
              "branch_moved",
              "in_progress",
              "filtered_path",
              "submodule",
              "branch_checked_out",
              "index_differs",
              "index_too_large",
              "lock_lost"
            ],
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ reason: #{ `const`: "branch_checked_out" } } },
      then: #{ required: #["checked_out_in"] },
      `else`: #{ not: #{ required: #["checked_out_in"] } },
    }
  ]
)
model SaveDisposition {
  outcome: "integrated" | "skipped" | "checkout_not_updated";
  reason: SkipReason | null;
  worktree_conflicts?: Store.Intent.PlanFilePath[];
  recovered?: Store.Result.RecoveredSlot[];

  /** The folder of the other worktree that has the branch checked out, for the reason branch_checked_out only */
  @minLength(1)
  @maxLength(4096)
  checked_out_in?: string;
}

/** Why step 8 left the branch or the checkout (design-v8.7 §12): detached, HEAD named no branch; tag_only, the captured config's [git] branch isn't always; in_progress, a merge, rebase, cherry-pick, revert or bisect is in progress; filtered_path, a managed path has a filter, text or eol attribute, or core.autocrlf is on; submodule, a managed path is a submodule (a gitlink) in H0 or C; branch_checked_out, another worktree has the branch checked out, and checked_out_in names it; index_busy, another tool holds index.lock; index_too_large, the index is past the bytes a save reads; index_differs, a managed path's index entry is neither H0's nor, on a recovery with the branch at C, C's, or a staged entry and a managed path are a file and a folder at one name; branch_moved, the branch holds neither H0 nor C, or another writer moved it from C before the index was written; lock_lost, a lock benchhand held no longer holds its token; index_lock_lost, the branch is at C and index.lock was lost, so the index isn't written; head_moved, HEAD names another branch than the save pinned */
union SkipReason {
  "detached",
  "tag_only",
  "in_progress",
  "filtered_path",
  "submodule",
  "branch_checked_out",
  "index_busy",
  "index_too_large",
  "index_differs",
  "branch_moved",
  "lock_lost",
  "index_lock_lost",
  "head_moved",
}

@@example(
  PendingSaveRecord,
  #{
    format: "benchhand.pending-save/1",
    op_id: "01JH0000000000000000000001",
    project_path: "hw/lamp",
    tag: "v0.1.0",
    tag_object: "1111111111111111111111111111111111111111",
    version_commit: "2222222222222222222222222222222222222222",
    head: #{
      kind: "branch",
      branch: "refs/heads/main",
      oid: "3333333333333333333333333333333333333333",
    },
    old_tip: "3333333333333333333333333333333333333333",
    disposition: null,
    index_installed: false,
    worktree_plan: #[
      #{
        path: ".gitignore",
        expect: "absent",
        target: "4444444444444444444444444444444444444444",
        expect_mode: null,
        target_mode: 420,
      }
    ],
    findings: #[],
    checks: #[],
    suggestion: #{
      previous: null,
      suggested: "0.1.0",
      bump: null,
      reasons: #[],
    },
    branch_never: false,
  }
);

@@example(
  PendingSaveRecord,
  #{
    format: "benchhand.pending-save/1",
    op_id: "01JH0000000000000000000001",
    project_path: ".",
    tag: "v0.2.0",
    tag_object: "1111111111111111111111111111111111111111",
    version_commit: "2222222222222222222222222222222222222222",
    head: #{
      kind: "detached",
      branch: null,
      oid: "3333333333333333333333333333333333333333",
    },
    old_tip: "3333333333333333333333333333333333333333",
    disposition: #{ outcome: "skipped", reason: "detached" },
    index_installed: false,
    worktree_plan: #[],
    findings: #[],
    checks: #[],
    suggestion: #{
      previous: "0.1.0",
      suggested: "0.2.0",
      bump: "minor",
      reasons: #[
        #{ code: "semver.part_added", bump: "minor", subject: "P-0002" }
      ],
    },
    branch_never: false,
  }
);

@@example(
  PendingSaveRecord,
  #{
    format: "benchhand.pending-save/1",
    op_id: "01JH0000000000000000000001",
    project_path: ".",
    tag: "v0.3.0",
    tag_object: "1111111111111111111111111111111111111111",
    version_commit: "2222222222222222222222222222222222222222",
    head: #{
      kind: "branch",
      branch: "refs/heads/main",
      oid: "3333333333333333333333333333333333333333",
    },
    old_tip: "3333333333333333333333333333333333333333",
    disposition: #{
      outcome: "integrated",
      reason: null,
      worktree_conflicts: #[".gitignore"],
      recovered: #[
        #{
          path: ".benchhand/version/manifest.json",
          slot: ".benchhand/recovered/01JH0000000000000000000001/01JH0000000000000000000002/.benchhand/version/manifest.json",
        }
      ],
    },
    index_installed: true,
    worktree_plan: #[],
    findings: #[],
    checks: #[],
    suggestion: #{
      previous: "0.2.0",
      suggested: "0.3.0",
      bump: "minor",
      reasons: #[],
    },
    branch_never: false,
    branch_always: true,
  }
);

@@example(
  PendingSaveRecord,
  #{
    format: "benchhand.pending-save/1",
    op_id: "01JH0000000000000000000001",
    project_path: ".",
    tag: "v0.3.0",
    tag_object: "1111111111111111111111111111111111111111",
    version_commit: "2222222222222222222222222222222222222222",
    head: #{
      kind: "branch",
      branch: "refs/heads/main",
      oid: "3333333333333333333333333333333333333333",
    },
    old_tip: "3333333333333333333333333333333333333333",
    disposition: #{
      outcome: "checkout_not_updated",
      reason: "index_lock_lost",
      worktree_conflicts: #[".gitignore"],
      recovered: #[],
    },
    index_installed: false,
    worktree_plan: #[],
    findings: #[],
    checks: #[],
    suggestion: #{
      previous: "0.2.0",
      suggested: "0.3.0",
      bump: "minor",
      reasons: #[],
    },
    branch_never: false,
    branch_always: true,
  }
);

@@example(
  PendingSaveRecord,
  #{
    format: "benchhand.pending-save/1",
    op_id: "01JH0000000000000000000001",
    project_path: ".",
    tag: "v0.3.0",
    tag_object: "1111111111111111111111111111111111111111",
    version_commit: "2222222222222222222222222222222222222222",
    head: #{
      kind: "branch",
      branch: "refs/heads/main",
      oid: "3333333333333333333333333333333333333333",
    },
    old_tip: "3333333333333333333333333333333333333333",
    disposition: #{
      outcome: "skipped",
      reason: "branch_checked_out",
      checked_out_in: "/home/user/lamp-review",
    },
    index_installed: false,
    worktree_plan: #[],
    findings: #[],
    checks: #[],
    suggestion: #{
      previous: "0.2.0",
      suggested: "0.3.0",
      bump: "minor",
      reasons: #[],
    },
    branch_never: false,
    branch_always: true,
  }
);
