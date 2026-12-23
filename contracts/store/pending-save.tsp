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

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/pending-save/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `store/pending-save.schema.json` (version `0.1.0`) is provisional and new. Its root, `PendingSaveRecord`, is `save.json` in the commit that `<W>/pending-save` names while a named save runs (design-v8.7 §§3, 5 Named save, 12; bead `bhn-gp6tx.9`). It holds `format` (`benchhand.pending-save/1`, the format dispatch key [C-40]), `op_id`, `project_path`, `tag`, `tag_object`, `version_commit`, the pinned `head`, `old_tip`, `disposition`, `index_installed`, `worktree_plan`, whose paths are `store/intent`'s `PlanPath`, and the facts of the save's reply that no later read can rebuild: its `findings`, its save `checks`, its `suggestion` and `branch_never`, so the result step 9 writes is the reply the save gave, whichever process runs step 9. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.PendingSave;

/** Provisional: a running named save, save.json of the commit that <W>/pending-save names (design-v8.7 §5 Named save). op_id is the caller's id of the call, which the tag object carries and which keys its result. tag is the version tag's name, without refs/tags/, and tag_object the annotated tag object its create publishes. version_commit is the version commit C. head is what HEAD named at the pin, and old_tip the commit it resolved to then, H0, or null for an unborn branch. disposition is null until the save decides what step 8 does with the branch, the index and the worktree files; index_installed says whether §12 installed C's entries in the index. worktree_plan is the write plan for .gitignore and .benchhand/version/**. findings, checks, suggestion and branch_never are what the reply says besides the version: the warnings and notes of the capture, the derivation, the machines and the suggestion; the save checks; the suggestion; and whether the captured config's [git] branch is never, so a tag-only skip is what the user asked for and the reply names no git.branch_skipped. The object is closed */
@summary("PendingSaveRecord")
@id("https://benchhand.dev/contracts/store/pending-save.schema.json")
@extension("x-version", "0.1.0")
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

/** What step 8 of a named save decided for the branch, the index and the worktree files. outcome integrated moved them to C; skipped left them, with the reason; checkout_not_updated saved the version and left the checkout, with the reason (design-v8.7 §12) */
model SaveDisposition {
  outcome: "integrated" | "skipped" | "checkout_not_updated";
  reason: SkipReason | null;
}

/** Why step 8 left the checkout: detached, HEAD named no branch, so the save is tag only; tag_only, this benchhand saves tag only and moves no branch yet (M2.9 builds the branch update) */
union SkipReason {
  "detached",
  "tag_only",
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
