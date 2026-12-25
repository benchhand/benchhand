// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The stored reply of a finished named save, the blob that <P>/results/by-id/wt-<wtid>/<op_id> names, so a retry
// with the same op_id returns the same version and disposition (design-v8.7 §§3, 5 Named save step 9; bead
// bhn-gp6tx.9) [FI-7].
// A restore's result is store/result's; the two share the ref folder and differ in format.

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../process/check-result.tsp";
import "./intent.tsp";
import "./manifest.tsp";
import "./pending-save.tsp";
import "./result.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/save-result/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.0",
      note: """
        `store/save-result.schema.json` version `0.3.0` follows `store/pending-save` 0.3.0 (design-v8.7 §12; bead `bhn-gp6tx.10`, M2.9): the reply's `disposition` refuses the contradictions that version refuses, such as `integrated` with a reason, or a skip with `worktree_conflicts`, and takes the reasons `submodule` and `branch_checked_out`, the latter with `checked_out_in`. A breaking change that a 0.x contract announces with a minor version. Migration note: none, because every result benchhand wrote is one of the shapes `0.3.0` keeps.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `store/save-result.schema.json` version `0.2.0` is additive (design-v8.7 §12; bead `bhn-gp6tx.10`, M2.9): the reply's `disposition` is `store/pending-save` 0.2.0's, which gains `worktree_conflicts` and `recovered` for an `integrated` outcome and the reasons of a skip or a `checkout_not_updated` outcome that the branch, worktree-file and index update gives. Migration note: none, because a reader of `0.1.0` results reads them unchanged.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `store/save-result.schema.json` (version `0.1.0`) is provisional and new. Its root, `SaveResultRecord`, is the blob that `<P>/results/by-id/wt-<wtid>/<op_id>` names, with `<wtid>` the worktree id (rc.8 named it `<P>/results/<name>/<op_id>`, after the worktree's folder; ADR-0032) once a named save finishes, so a retry with the same `op_id` returns the same version and disposition (design-v8.7 §§3, 5 Named save step 9; bead `bhn-gp6tx.9`). It holds `format` (`benchhand.save-result/1`), `op_id`, `kind`, `at` and `reply`: the version, its tag, the tag object, the version commit, `base`, the `disposition` of `store/pending-save`, and the reply's `findings`, save `checks` and `suggestion`, so a retry gives the reply the save gave. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.SaveResult;

/** Provisional: the stored reply of a finished named save. at is when the result was written, in UTC to the second. The object is closed */
@summary("SaveResultRecord")
@id("https://benchhand.dev/contracts/store/save-result.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
model SaveResultRecord {
  format: "benchhand.save-result/1";
  op_id: Store.Intent.Ulid;
  kind: "save";
  at: Store.Result.ResultTimestamp;
  reply: SaveReply;
}

/** The reply of a named save: the version and its tag, the tag object and the version commit, base, the commit the version follows in git (H0, its parent), or null in an unborn repository, the disposition step 8 recorded, and the findings, save checks and suggestion the save replied with: its warnings and notes, git.branch_skipped included, as the save's own settings decided them */
model SaveReply {
  version: Store.Manifest.ManifestSemver;
  tag: Store.PendingSave.TagName;
  tag_object: Store.Intent.ObjectId;
  version_commit: Store.Intent.ObjectId;
  base: Store.Intent.ObjectId | null;
  disposition: Store.PendingSave.SaveDisposition;
  findings: Common.Finding.Finding[];
  checks: Process.CheckResult.CheckResult[];
  suggestion: Store.PendingSave.SaveSuggestion;
}

@@example(
  SaveResultRecord,
  #{
    format: "benchhand.save-result/1",
    op_id: "01JH0000000000000000000001",
    kind: "save",
    at: "2026-12-23T10:00:00Z",
    reply: #{
      version: "0.1.0",
      tag: "v0.1.0",
      tag_object: "1111111111111111111111111111111111111111",
      version_commit: "2222222222222222222222222222222222222222",
      base: "3333333333333333333333333333333333333333",
      disposition: #{ outcome: "skipped", reason: "tag_only" },
      findings: #[
        #{
          code: "git.branch_skipped",
          severity: "warning",
          subject: "tag_only",
          path: ".",
          message: "this benchhand saves the version as its tag only, and the branch, the index and the files are as they were",
        }
      ],
      checks: #[],
      suggestion: #{
        previous: null,
        suggested: "0.1.0",
        bump: null,
        reasons: #[],
      },
    },
  }
);
