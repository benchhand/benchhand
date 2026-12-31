// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The release gate view (design-v8.7 §5 Release, §2 Release reading and Requirements, §10; bead bhn-hdcaj.5, M4.5):
// what release.prepare shows the user, and what release.approve recomputes and binds by its digest. The stored
// approval (store/approval) and the release's manifest.json (store/release-manifest) reuse its parts.

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../process/check-result.tsp";
import "../project/interfaces.tsp";
import "../project/requirements.tsp";
import "../project/shared.tsp";
import "../provider/protocol.tsp";
import "../store/manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/release/view/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.1",
      note: """
        `release/view.schema.json` 0.1.1 marks the view's six lists, `checks`, `waivable`, `failed`, `payload`, `missing` and `mates_with`, with spec 008's `x-bounded` (bead `bhn-06otg`). On the MCP surface, a gate view over the result bound is now cut into parts that `result.retrieve` returns in order, a prefix of each list at a time, beside the view's unmarked fields and `release/prepare`'s `view_sha256`. Before, the cut had no list to shorten, so the lamp assembly's view of 17,500 bytes was one item no part could hold, `envelope.part_unshowable`, and no agent could read or approve it. The shape, the view's RFC 8785 bytes and so `view_sha256` don't change, and a stored approval or release manifest still verifies. Migration note: none. A caller assembles every part before it shows the view to the user and asks for an approval.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `release/view.schema.json` (version `0.1.0`) is provisional and new (design-v8.7 §5 Release; bead `bhn-hdcaj.5`, M4.5). Its root, `ReleaseView`, is the gate view of one version and its kept build: `version`, `version_commit`, `build_commit`, `checks`, one `ReleaseResult` per release check and subject (`save_checks`, `build_checks`, `outputs_present`, `requirements_met` per `must` requirement, `drift_accepted`, and `machine_resolved` per process that has a machine kind), each with the pairs it covers; `waivable`, each (check, subject) whose results are `warn` or `unknown` and that a waiver must name before the release can be approved; `failed`, each pair with a `fail`, which no waiver covers; `payload`, every zip entry but `manifest.json` with its path, sha256 and size; `missing`, the source paths that `[source] no_redistribute` keeps out of the zip; and `mates_with`, each interface between an existing part and one that isn't. Its `$defs` hold `ReleaseResult`, `ReleasePair`, `PayloadEntry`, `MatesWith` and `ReleaseWaiver`, which `release/prepare`, `release/approve`, `store/approval` and `store/release-manifest` reuse. A requirement's `credit` says whether its result was measured, only asserted by its author, or neither. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Release.View;

/** Provisional: the gate view of one version and its kept build (design-v8.7 §5 Release). checks holds one result per release check and subject; waivable each pair a waiver must name; failed each pair that fails, which no waiver covers; payload every zip entry but manifest.json. Each list is marked x-bounded, so spec 008's cut may shorten it; a caller assembles the whole view before it asks the user to approve. A release can be approved only when failed is empty and a waiver names every waivable pair. The object is closed */
@summary("ReleaseView")
@id("https://benchhand.dev/contracts/release/view.schema.json")
@extension("x-version", "0.1.1")
@extension("x-status", "provisional")
model ReleaseView {
  /** The version, without the tag prefix */
  version: Store.Manifest.ManifestSemver;

  /** The commit the version's tag names */
  version_commit: Store.Manifest.CommitId;

  /** The version's kept build, <P>/builds/<V> */
  build_commit: Store.Manifest.CommitId;

  /** One result per release check and subject, in check order */
  @maxItems(100000)
  @extension("x-bounded", true)
  checks: ReleaseResult[];

  /** Each (check, subject) whose results are warn or unknown, and none fail: a waiver must name it */
  @maxItems(100000)
  @extension("x-bounded", true)
  waivable: ReleasePair[];

  /** Each (check, subject) with a fail: never waived, and the release is blocked while one stands */
  @maxItems(100000)
  @extension("x-bounded", true)
  failed: ReleasePair[];

  /** Every zip entry but manifest.json, sorted by path */
  @maxItems(100000)
  @extension("x-bounded", true)
  payload: PayloadEntry[];

  /** The version's source paths that [source] no_redistribute keeps out of the zip, sorted */
  @maxItems(100000)
  @extension("x-bounded", true)
  missing: PayloadPath[];

  /** Each interface that joins an existing part to a part that isn't existing, by interface id */
  @maxItems(10000)
  @extension("x-bounded", true)
  mates_with: MatesWith[];
}

/** A release check */
union ReleaseCheckId {
  "save_checks",
  "build_checks",
  "outputs_present",
  "requirements_met",
  "drift_accepted",
  "machine_resolved",
}

/** One release check's result on one subject, at the release milestone: its status, the finding code that says why when it isn't pass, its message, and the pairs it covers that aren't pass or not_applicable (every verified_by pair for requirements_met). measured and limit are requirements_met's: the value judged and the limit it was judged against. credit is requirements_met's: measured when a check measured it, asserted when only its author's status says met, none otherwise */
model ReleaseResult {
  check: ReleaseCheckId;

  @minLength(1)
  @maxLength(400)
  subject: string;

  status: Process.CheckResult.CheckResultStatus;
  reason?: Common.Finding.FindingCode;

  @minLength(1)
  @maxLength(4000)
  message: string;

  measured?: Process.CheckResult.CheckResultMeasured;
  limit?: Project.Requirements.ProjectRequirementLimit;
  credit?: RequirementCredit;

  @maxItems(100000)
  covers: ReleasePair[];
}

/** How a requirement's result was reached: measured by a check, asserted by its author only, or none */
union RequirementCredit {
  "measured",
  "asserted",
  "none",
}

/** One (check, subject) pair of a save, build or release result: its milestone, its status (missing when no result names it), the finding codes of its results, its first result's message, and the value it measured */
model ReleasePair {
  milestone: Process.CheckResult.CheckResultMilestone;

  @minLength(1)
  @maxLength(200)
  check: string;

  @minLength(1)
  @maxLength(400)
  subject: string;

  status: Process.CheckResult.CheckResultStatus | "missing";

  @maxItems(1000)
  reasons: Common.Finding.FindingCode[];

  @minLength(1)
  @maxLength(4000)
  message: string;

  measured?: Process.CheckResult.CheckResultMeasured;
}

/** A zip entry's path: / separators, not absolute, no empty, . or .. segment, no trailing /, and no control character */
@pattern("^[^/\\u0000-\\u001f\\u007f]+(/[^/\\u0000-\\u001f\\u007f]+)*$")
@extension("not", #{ pattern: "(^|/)\\.{1,2}(/|$)" })
@maxLength(4096)
scalar PayloadPath extends string;

/** One zip entry: its path in the zip, and the sha256 and size of its bytes */
model PayloadEntry {
  path: PayloadPath;
  sha256: Provider.Protocol.Sha256;

  @minValue(0)
  size: integer;
}

/** An interface that joins an existing part to a part that isn't existing: what the product attaches to (O28) */
model MatesWith {
  `interface`: Project.Interfaces.ProjectInterfaceId;
  existing: Project.Shared.ProjectPartNumber;
  part: Project.Shared.ProjectPartNumber;
  kind: Project.Interfaces.ProjectInterfaceKind;
}

/** A waiver: the (check, subject) it names and the person's reason */
model ReleaseWaiver {
  @minLength(1)
  @maxLength(200)
  check: string;

  @minLength(1)
  @maxLength(400)
  subject: string;

  /** The person's reason, of 1 to 4,000 characters with at least one that isn't white space */
  @minLength(1)
  @maxLength(4000)
  @pattern("[^\\u0009-\\u000d\\u001c-\\u0020\\u0085\\u00a0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000\\ufeff]")
  reason: string;
}

@@example(
  ReleaseView,
  #{
    version: "0.1.0",
    version_commit: "1111111111111111111111111111111111111111",
    build_commit: "2222222222222222222222222222222222222222",
    checks: #[
      #{
        check: "requirements_met",
        subject: "REQ-101",
        status: "fail",
        reason: "requirement.not_met",
        message: "REQ-101: mass_target on LMP-0004 measured 60 g, against at most 50 g",
        measured: #{ quantity: "mass", value: 60, unit: "g" },
        limit: #{ max: 50, unit: "g" },
        credit: "measured",
        covers: #[
          #{
            milestone: "build",
            check: "mass_target",
            subject: "LMP-0004",
            status: "pass",
            reasons: #[],
            message: "60 g, within 10 % of the 60 g target",
            measured: #{ quantity: "mass", value: 60, unit: "g" },
          }
        ],
      },
      #{
        check: "drift_accepted",
        subject: "project",
        status: "unknown",
        reason: "check.not_built",
        message: "kernel drift isn't assessed yet (M4.4), so drift_accepted is unknown until waived",
        covers: #[],
      }
    ],
    waivable: #[
      #{
        milestone: "release",
        check: "drift_accepted",
        subject: "project",
        status: "unknown",
        reasons: #["check.not_built"],
        message: "kernel drift isn't assessed yet (M4.4), so drift_accepted is unknown until waived",
      }
    ],
    failed: #[
      #{
        milestone: "release",
        check: "requirements_met",
        subject: "REQ-101",
        status: "fail",
        reasons: #["requirement.not_met"],
        message: "REQ-101: mass_target on LMP-0004 measured 60 g, against at most 50 g",
      }
    ],
    payload: #[
      #{
        path: "env/lock.txt",
        sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        size: 1024,
      }
    ],
    missing: #[],
    mates_with: #[],
  }
);
