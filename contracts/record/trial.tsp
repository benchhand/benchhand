// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "./bundle-manifest.tsp";
import "./common.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/record/trial/")
namespace Records.Trial;

/** Provisional: the trials of a project, design/trials.yaml (spec 001, FR-073). A trial is an observation on a specimen of a revision, against one requirement, under stated conditions. It names its revision and its specimen, and binds each to a sealed manifest by its sha256, because a name alone doesn't identify what was tested. Validation verifies both against the version's seals: the revision's manifest_sha256 must be the version digest of the trial's version, and the specimen's bundle must verify, have that manifest sha256 and be bound to the same version. A trial that fails either check never counts. Which trials are due is read from the version's sealed requirements (record/requirements verification.trial), never from this file. A trial counts only when it passed, is on the candidate version and verifies; one due before issue must also name the revision the release issues (record/product flow.release_purpose) */
@summary("benchhand trial record (design/trials.yaml), provisional")
@id("https://benchhand.github.io/benchhand/contracts/record/trial.schema.json")
@extension("x-version", "0.1.1")
@extension("x-status", "provisional")
model Trials {
  @minItems(1)
  trials: trial[];
}

/** A trial id */
@pattern("^TRL-[0-9]{3}$")
scalar trial_id extends string;

/** What a trial observed: pass, fail, or inconclusive, which never counts as a pass */
union trial_result {
  "pass",
  "fail",
  "inconclusive",
}

/** One trial. Validation checks that each id appears once in the file, which the schema can't */
model trial {
  id: trial_id;

  /** The requirement the trial verifies */
  requirement: Common.requirement_id;

  /** The candidate version the trial was run on */
  version: Common.version;

  revision: trial_revision;
  specimen: specimen;

  /** The conditions the trial ran under: setup, load, environment and duration */
  conditions: Common.nonblank_text;

  /** What was observed */
  observed: Common.nonblank_text;

  result: trial_result;

  /** The decision that records the trial, when one does */
  decision?: Common.decision;
}

/** The revision the trial's specimen was made at, bound to the version digest it was built from */
model trial_revision {
  id: Common.revision;

  /** The version digest: the sha256 of the raw bytes of the trial version's sealed manifest.json. Validation refuses a trial whose digest isn't the verified digest of its version */
  manifest_sha256: Common.sha256;
}

/** The item tested, bound to the sealed bundle it was made from */
model specimen {
  /** The specimen's identity, such as a serial number or a coupon label */
  id: Common.nonblank_text;

  made_from: {
    /** The sealed bundle directory the specimen was made from, project-relative: a sealed bundle under .benchhand/sealed/, or a legacy hw/ path. Validation refuses a bundle that doesn't verify, or that is bound to another version */
    bundle: BundleManifest.sealed_bundle_path | Common.project_path;

    /** The sha256 of the raw bytes of the bundle's manifest.json */
    manifest_sha256: Common.sha256;
  };
}

@@example(
  Trials,
  #{
    trials: #[
      #{
        id: "TRL-001",
        requirement: "REQ-001",
        version: "v3",
        revision: #{
          id: "A",
          manifest_sha256: "9f2c4e1a7b3d5f6e8091a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f7",
        },
        specimen: #{
          id: "unit 1",
          made_from: #{
            bundle: ".benchhand/sealed/drawings/v3/print-set",
            manifest_sha256: "6b1d0e2f3a4c5b6d7e8f9a0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f7a8b9c0d",
          },
        },
        conditions: "11 N static load on the clip for 10 minutes at 23 °C",
        observed: "no crack and no permanent set",
        result: "pass",
        decision: "DR-004",
      }
    ],
  }
);
