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
@baseUri("https://benchhand.dev/contracts/project/decision/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `project/decision.schema.json` 0.2.0 adds the required `status` to `approval`: the status the user chose, `accepted` or `rejected`, which must equal the file's for the approval to count, so a rejected decision edited to `accepted` reads as `proposed` (design-v8.7 §5 Decisions; bead `bhn-gp6tx.13`) [C-13]. Migration note: an `[approval]` table written before 0.2.0 has no `status`; add the status the user approved, or approve the decision again with `record.approve_decision`.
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
@id("https://benchhand.dev/contracts/project/decision.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
model DecisionFile {
  id: ProjectDecisionId;

  /** One line, the title the slug comes from */
  @extension("not", #{ pattern: "[\\n\\r]" })
  title: ProjectNonblankText;

  /** The agent writes only proposed; accepted and rejected need the user's approval (O18) */
  status: ProjectDecisionStatus;

  /** The date it was written, YYYY-MM-DD */
  @pattern("^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$")
  date: string;

  /** The decisions it supersedes */
  @uniqueItems
  supersedes?: ProjectDecisionId[];

  /** What it affects: part numbers, requirement ids, or flow for a loop back */
  @uniqueItems
  affects?: ProjectDecisionAffects[];

  approval?: ProjectDecisionApproval;
}

/** Text with at least one character that isn't whitespace, by the code-point class of Records.Common.nonblank_text, which the regex engines read alike */
@pattern("[^\\u0009-\\u000d\\u001c-\\u0020\\u0085\\u00a0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000\\ufeff]")
scalar ProjectNonblankText extends string;

/** A part number, a requirement id, or flow */
@minLength(1)
scalar ProjectDecisionAffects extends string;

/** A decision id, DR- and three digits */
@pattern("^DR-[0-9]{3}$")
scalar ProjectDecisionId extends string;

/** The user's approval of an accepted or rejected status, as record.approve_decision writes it: who, on which channel, in their words, when, the status they chose, and the digest of the content they approved (design-v8.7 §5 Decisions). A status or digest other than the file's makes the decision read as proposed [C-13] */
model ProjectDecisionApproval {
  by: ProjectNonblankText;
  channel: ProjectApprovalChannel;
  quote: ProjectNonblankText;

  /** The time in UTC, to the second */
  @pattern("^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
  at: string;

  /** The status the user chose, which must equal the file's for the approval to count [C-13] */
  status: ProjectApprovedStatus;

  /** The sha256 of the RFC 8785 bytes of the decision's entity without status and approval */
  @pattern("^[0-9a-f]{64}$")
  decision_sha256: string;
}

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
