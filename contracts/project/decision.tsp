// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The TOML front matter of decisions/DR-nnn-<slug>.md, between +++ lines; the Markdown body follows it
// (design-v8.3 §§1, 2, 5 Decisions; O18; bead bhn-yxm1r.3). An accepted or rejected status counts only with
// an approval bound to the decision's current digest; derivation reads any other as proposed, with a
// references warning, so that rule is the reader's (M2.12), not the schema's. Dates are TOML strings, so the
// front matter and the entity JSON hold the same text.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}project/decision/")
@extension(
  "x-history",
  #[
    #{
      version: "0.5.0",
      note: """
        `project/decision.schema.json` 0.5.0 adds the optional `review` table, the scope of a reviewer's verdict: `version`, the saved mainline version the reviewer reviewed, such as `0.4.0`, `version_commit`, the commit that version's tag named when the reviewer reviewed it, 40 lowercase hex digits, and `reviewer`, `mechanical` or `manufacturing` (bead `bhn-khv8h`). The flow reads a verdict as stale unless both its version and its commit are the newest version's, so the critique's review conditions need a verdict on the version that is newest now, no review of an older version credits a newer one, and no review of one commit credits another commit saved under the same name, such as a colliding tag from another clone. `record.write_decision` writes a `review` only for a version this project saved whose tag names that commit. The decision digest an approval binds covers it, as it covers `findings`. It is optional, so a decision of 0.4.0 still validates. The object is closed, so a reader of an earlier version refuses a decision that holds it. Migration note: none for an upgrade; a verdict written before this version has no `review`, so it credits no version: write it again with `review` once the reviewer has reviewed the newest version.
        """,
    },
    #{
      version: "0.4.0",
      note: """
        `project/decision.schema.json` 0.4.0 adds two optional lists, the critique's findings and the reconcile's dispositions, so a release can tell a finding that no disposition answers (bead `bhn-q0dy6`). `findings` names the reviewer findings a decision records, by the ids the reviewer gave them (`ProjectFindingId`: a letter or digit, then letters, digits, `.`, `_` or `-`, at most 40 characters), at most 100 and each once. `dispositions` holds at most 100 `ProjectDisposition` tables: `finding`, the id it answers, and `disposition`, `resolved`, `declined` or `accepted_risk`. The decision digest an approval binds covers both lists, as it covers `affects`, so the user's approval of a decision is bound to each disposition it holds. That a disposition counts only once its own decision reads `accepted`, and that two dispositions of one finding that differ leave it open, is the reader's rule (`release.prepare`), not the schema's. Both are optional, so a decision of 0.3.0 still validates. The object is closed, so a reader of an earlier version refuses a decision that holds either list. Migration note: none for an upgrade.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `project/decision.schema.json` 0.3.0 adds the optional `by_source` to `approval`: where `by` came from, `call` (the approval call named it), `config` (the user's `[user] name` in `benchhand.toml`) or `git` (git's `user.name` for the repository), as `record.approve_decision` fills `by` when a call omits it (bead `bhn-41rth`). It is optional, so an `approval` written before this version still validates, and a reader of this version accepts an earlier record. The object is closed, so a reader of an earlier version doesn't ignore it: a decision whose `[approval]` has `by_source` fails its contract there, reads as `proposed` with `decision.approval_missing`, and can't be built on as accepted or rejected until the decision is approved again with that reader. Migration note: none for an upgrade; after a downgrade, approve again each decision approved by this version. `docs/release/upgrade-notes.md` has the three consequences together.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `project/decision.schema.json` 0.2.0 adds the required `status` to `approval`: the status the user chose, `accepted` or `rejected`, which must equal the file's for the approval to count, so a rejected decision edited to `accepted` reads as `proposed` (design-v8.7 §5 Decisions; bead `bhn-gp6tx.13`) [C-13]. It also bounds what a hand edit can make a file hold: `title` is at most 500 characters, `supersedes` and `affects` at most 100 items, each `affects` item at most 200 characters, and `approval`'s `by` and `quote` at most 200 and 4000 characters (`ProjectApprovalBy`, `ProjectApprovalQuote`). Migration note: a file past one of these bounds breaks its contract and earns no approval credit; shorten it. Also: an `[approval]` table written before 0.2.0 has no `status`; add the status the user approved, or approve the decision again with `record.approve_decision`.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `project/decision.schema.json` (version `0.1.0`) is provisional and new. Its root, `DecisionFile`, is the TOML front matter of `decisions/DR-nnn-<slug>.md` between `+++` lines (design-v8.3 §§2 and 5; O18; bead `bhn-yxm1r.3`). Four fields are required: `id`, `title` (one nonblank line), `status` (`proposed`, `accepted` or `rejected`) and `date`. The `date` is a `YYYY-MM-DD` string, so the front matter and the entity JSON hold the same text. Three fields are optional: `supersedes`, `affects` and `approval`. The `approval` holds `by`, `channel` (`chat` or `app`), `quote`, `at` in UTC to the second, and `decision_sha256`. That an accepted or rejected status counts only with an approval of the current digest is the reader's rule (M2.12). Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Project.Decision;

/** Provisional: a decision's front matter. The object is closed (design-v8.3 §2) */
@summary("DecisionFile")
@id("${ID_PREFIX}project/decision.schema.json")
@extension("x-version", "0.5.0")
@extension("x-status", "provisional")
model DecisionFile {
  id: ProjectDecisionId;

  /** One line, the title the slug comes from, at most 500 characters */
  @extension("not", #{ pattern: "[\\n\\r]" })
  @maxLength(500)
  title: ProjectNonblankText;

  /** The agent writes only proposed; accepted and rejected need the user's approval (O18) */
  status: ProjectDecisionStatus;

  /** The date it was written, YYYY-MM-DD */
  @pattern("^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$")
  date: string;

  /** The decisions it supersedes, at most 100 */
  @uniqueItems
  @maxItems(100)
  supersedes?: ProjectDecisionId[];

  /** What it affects: part numbers, requirement ids, or flow for a loop back, at most 100 */
  @uniqueItems
  @maxItems(100)
  affects?: ProjectDecisionAffects[];

  /** The reviewer findings it records, by the ids the reviewer gave them, at most 100: release.prepare refuses a release while one has no disposition (bead bhn-q0dy6) */
  @uniqueItems
  @maxItems(100)
  findings?: ProjectFindingId[];

  /** The dispositions it records, one for each finding it answers, at most 100 */
  @maxItems(100)
  dispositions?: ProjectDisposition[];

  review?: ProjectDecisionReview;
  approval?: ProjectDecisionApproval;
}

/** The scope of a reviewer's verdict: the saved version it reviewed, the commit that version's tag named, and which review it is. The flow reads it as stale unless both the version and the commit are the newest version's, and the critique's review conditions need one of each reviewer on the newest version (bead bhn-khv8h) */
model ProjectDecisionReview {
  version: ProjectReviewedVersion;
  version_commit: ProjectReviewedCommit;
  reviewer: ProjectReviewer;
}

/** The commit a reviewed version's tag named: a git object id, 40 lowercase hex digits */
@pattern("^[0-9a-f]{40}$")
scalar ProjectReviewedCommit extends string;

/** A saved mainline version, such as 0.4.0: major, minor and patch, at most 64 characters */
@pattern("^(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)$")
@maxLength(64)
scalar ProjectReviewedVersion extends string;

/** Which review a verdict is: mechanical (cad-mech-reviewer) or manufacturing (cad-dfm-reviewer) */
union ProjectReviewer {
  "mechanical",
  "manufacturing",
}

/** The id a reviewer gave a finding, such as M0100-01 or DFM-0100-06: a letter or digit, then letters, digits, ., _ or -, at most 40 characters */
@pattern("^[A-Za-z0-9][A-Za-z0-9._-]*$")
@maxLength(40)
scalar ProjectFindingId extends string;

/** A disposition of one finding: resolved, declined or accepted_risk. It counts only once the user accepts the decision that holds it, whose approval covers it */
model ProjectDisposition {
  finding: ProjectFindingId;
  disposition: ProjectDispositionKind;
}

/** How a finding is answered: resolved (the fix is in a version), declined (with the reason in the body) or accepted_risk (the user accepts the risk) */
union ProjectDispositionKind {
  "resolved",
  "declined",
  "accepted_risk",
}

/** Text with at least one character that isn't whitespace, by the code-point class of Records.Common.nonblank_text, which the regex engines read alike */
@pattern("[^\\u0009-\\u000d\\u001c-\\u0020\\u0085\\u00a0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000\\ufeff]")
scalar ProjectNonblankText extends string;

/** A part number, a requirement id, or flow: 1 to 200 characters */
@minLength(1)
@maxLength(200)
scalar ProjectDecisionAffects extends string;

/** A decision id, DR- and three digits */
@pattern("^DR-[0-9]{3}$")
scalar ProjectDecisionId extends string;

/** The user's approval of an accepted or rejected status, as record.approve_decision writes it: who, on which channel, in their words, when, the status they chose, and the digest of the content they approved (design-v8.7 §5 Decisions). A status or digest other than the file's makes the decision read as proposed [C-13] */
model ProjectDecisionApproval {
  by: ProjectApprovalBy;

  /** Where by came from: the call, the user's configured name, or git's user.name. Absent in an approval written before the field existed */
  by_source?: ProjectApprovalBySource;

  channel: ProjectApprovalChannel;
  quote: ProjectApprovalQuote;

  /** The time in UTC, to the second */
  @pattern("^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
  at: string;

  /** The status the user chose, which must equal the file's for the approval to count [C-13] */
  status: ProjectApprovedStatus;

  /** The sha256 of the RFC 8785 bytes of the decision's entity without status and approval */
  @pattern("^[0-9a-f]{64}$")
  decision_sha256: string;
}

/** Who gave an approval: nonblank text of at most 200 characters */
@maxLength(200)
scalar ProjectApprovalBy extends ProjectNonblankText;

/** Where an approval's by came from: call (the call named it), config (the user's [user] name in benchhand.toml) or git (git's user.name for the repository) */
union ProjectApprovalBySource {
  "call",
  "config",
  "git",
}

/** The user's own words of an approval: nonblank text of at most 4000 characters */
@maxLength(4000)
scalar ProjectApprovalQuote extends ProjectNonblankText;

/** A decision's status: proposed, accepted or rejected */
union ProjectDecisionStatus {
  "proposed",
  "accepted",
  "rejected",
}

/** A status only the user's approval sets: accepted or rejected */
union ProjectApprovedStatus {
  "accepted",
  "rejected",
}

/** Where the user gave an approval: chat or app; never auto */
union ProjectApprovalChannel {
  "chat",
  "app",
}

@@example(
  DecisionFile,
  #{
    id: "DR-001",
    title: "Print the head in PETG",
    status: "proposed",
    date: "2026-12-22",
    affects: #["LMP-0004"],
  }
);

@@example(
  DecisionFile,
  #{
    id: "DR-007",
    title: "Dispositions of the mechanical review",
    status: "proposed",
    date: "2027-01-01",
    dispositions: #[
      #{ finding: "M0100-02", disposition: "resolved" },
      #{ finding: "M0100-03", disposition: "declined" },
      #{ finding: "M0100-01", disposition: "accepted_risk" }
    ],
  }
);

@@example(
  DecisionFile,
  #{
    id: "DR-006",
    title: "Mechanical review of 0.4.0",
    status: "proposed",
    date: "2027-01-02",
    affects: #["LMP-0002"],
    findings: #["M0100-01"],
    review: #{
      version: "0.4.0",
      version_commit: "2222222222222222222222222222222222222222",
      reviewer: "mechanical",
    },
  }
);
