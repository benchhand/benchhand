// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "./common.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/recheck-stamp/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.0",
      note: """
        `record/recheck-stamp.schema.json` (version `0.3.0`) is provisional. It is `.benchhand/recheck.json`, tool state outside the record (spec 013, FR-032, FR-045, FR-048 and FR-079). It requires `stage`, `gate`, `decision`, `version`, `manifest_sha256`, `manifest`, `expected_sha256` and `assessment_sha256` and `transition`, `{from, to}` as two stages. It refuses any other key, so it holds no date and no `record_sha256`. `manifest` maps each project-relative record path to `{blob, sha256}`. `blob` is the Git object id in the repository's own hash algorithm, 40 or 64 hex digits, and verify compares it alone. The entry count is bounded by the fixed constant `RECHECK_MAX_MANIFEST_ENTRIES` in `benchhand_core.recheck.limits`, and the schema carries no bound. `transition` copies the values of the gate decision's transition and doesn't refer to `record/decision`. Spec 013 owns it. Migration note: none, because no file of this shape existed before.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/recheck-stamp.schema.json` moves from 0.2.0 to 0.3.0.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `record/recheck-stamp.schema.json` 0.2.0 makes `transition` required (bead bhn-3l97n, spec 013 FR-032). The stamp writer copies it from the staged gate decision, which spec 012 gave an optional `transition`, and verify refuses a stamp whose `transition` differs from the one its decision records as `recheck.stamp_stale`. The change is breaking, and while the contract is at 0.x a breaking change needs a minor bump. Migration note: a 0.1.0 stamp with no `transition` is `recheck.malformed`; stamp the record again with `recheck.stamp`. The stamp is tool state outside Git, so nothing else holds one.
        """,
    }
  ]
)
namespace Records.RecheckStamp;

/** Provisional: the recheck stamp, .benchhand/recheck.json, tool state outside the record (spec 013, FR-032, FR-045, FR-048, FR-079). It binds the evidence of the staged record to the gate decision that approved its stage, never to a date. Its manifest maps each tracked record file of the stamped snapshot to its Git blob id and the SHA-256 of its bytes; verify compares the blob ids only. The stamp writer bounds the manifest's entry count, and the schema doesn't */
@summary("benchhand recheck stamp (recheck.json), provisional")
@id("https://benchhand.dev/contracts/record/recheck-stamp.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
model RecheckStamp {
  /** The stage the stamp was made at */
  stage: Common.stage;

  /** The gate that approved the stage */
  gate: Common.gate_id;

  /** The gate decision the stamp binds to */
  decision: Common.decision;

  /** The transition the gate decision states, copied from it */
  transition: {
    from: Common.stage;
    to: Common.stage;
  };

  /** The built version the evidence judged */
  version: Common.version;

  /** The version digest: the sha256 of the raw bytes of the version's manifest.json */
  manifest_sha256: Common.sha256;

  /** Each tracked record file of the stamped snapshot, by project-relative path */
  @extension("propertyNames", Common.project_path)
  manifest: Record<manifest_entry>;

  /** Spec 007's expected-obligation digest */
  expected_sha256: Common.sha256;

  /** The digest of spec 007's evidence assessment the stamp checked */
  assessment_sha256: Common.sha256;
}

model manifest_entry {
  /** The Git object id of the file's blob, in the repository's own hash algorithm: 40 hex digits for SHA-1, 64 for SHA-256 */
  @pattern("^([0-9a-f]{40}|[0-9a-f]{64})$")
  blob: string;

  /** The SHA-256 of the file's raw bytes, kept for evidence and display */
  sha256: Common.sha256;
}

@@example(
  RecheckStamp,
  #{
    stage: Common.stage.detail,
    gate: "parts_reviewed",
    decision: "DR-004",
    transition: #{ from: Common.stage.parts, to: Common.stage.detail },
    version: "v2",
    manifest_sha256: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    manifest: #{
      `design/parts/TST-0001/part.yaml`: #{
        blob: "3b18e512dba79e4c8300dd08aeb37f8e728b8dad",
        sha256: "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      },
    },
    expected_sha256: "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc",
    assessment_sha256: "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",
  }
);
