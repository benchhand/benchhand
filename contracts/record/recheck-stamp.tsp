// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "./common.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/record/recheck-stamp/")
namespace Records.RecheckStamp;

/** Provisional: the recheck stamp, .benchhand/recheck.json, tool state outside the record (spec 013, FR-032, FR-045, FR-048, FR-079). It binds the evidence of the staged record to the gate decision that approved its stage, never to a date. Its manifest maps each tracked record file of the stamped snapshot to its Git blob id and the SHA-256 of its bytes; verify compares the blob ids only. The stamp writer bounds the manifest's entry count, and the schema doesn't */
@summary("benchhand recheck stamp (recheck.json), provisional")
@id("https://benchhand.github.io/benchhand/contracts/record/recheck-stamp.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model RecheckStamp {
  /** The stage the stamp was made at */
  stage: Common.stage;

  /** The gate that approved the stage */
  gate: Common.gate_id;

  /** The gate decision the stamp binds to */
  decision: Common.decision;

  /** The transition the gate decision states, copied from it */
  transition?: {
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
