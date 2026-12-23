// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "./bundle-manifest.tsp";
import "./common.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/trial/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/trial.schema.json` moves from 0.1.1 to 0.2.0.
        """,
    },
    #{
      version: "0.1.1",
      note: """
        The record folder rename from `hw/` to `design/` (spec 003, FR-001) changed the descriptions, summaries and `@@example` values that named `hw/`, in every other contract that did. Each of these files raised its patch version once: `common/finding`, `env/setup`, `envelope/envelope`, `flow/activation`, `flow/migration`, `flow/view`, `provider/protocol`, `tool/audit`, `tool/provenance`, and under `record/` the `assembly`, `bom-row`, `bundle-manifest`, `decision`, `drawing`, `evidence-assessment`, `interfaces`, `manufacturing-capabilities`, `manufacturing-check-result`, `manufacturing-evidence`, `manufacturing-findings`, `manufacturing-guideline`, `manufacturing-materials`, `manufacturing-selection`, `part`, `policy`, `product`, `requirements`, `trial` and `verification-row` contracts. No accepted instance changed. The generated Python models take their class names from the summaries, so `BenchhandProductRecordHwProductYaml` is now `BenchhandProductRecordDesignProductYaml`, and the same holds for every record document model. An example that shows a prototype value keeps `hw/`. These are a sealed bundle or a producer bundle in a prototype project (`decision`, `evidence-assessment` and `manufacturing-findings`), and the descriptions that name a legacy `hw/` path (`bundle-manifest`, `manufacturing-findings` and `trial`). A sealed path in a description moved to `.benchhand/sealed/` (`evidence-assessment`, `manufacturing-check-result` and `envelope`). Migration note: none for instances. Code that imports a generated record model by its class name takes the new name.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `record/trial.schema.json` (version `0.1.0`) is provisional. It is `hw/trials.yaml`, the trials of a project (spec 001, FR-073; [the flow contract delta](../../../flow-hybrid-delta.md)). It holds `trials`, at least one. A trial requires these fields and refuses any other key:
        
        - `id`, such as `TRL-001`, and `requirement`, the requirement it verifies;
        - `version`, the candidate version it ran on;
        - `revision`, with `id`, a `Common.revision`, and `manifest_sha256`, the version digest of the trial's version;
        - `specimen`, with `id`, a `Common.nonblank_text`, and `made_from`, the sealed bundle the specimen was made from: a `bundle` path, under `.benchhand/sealed/` or a legacy `hw/` path, and the sha256 of its `manifest.json`;
        - `conditions` and `observed`, each a `Common.nonblank_text`;
        - `result`, the new union `trial_result`: `pass`, `fail` or `inconclusive`.
        
        It may also name a `decision`. The two sha256 values bind the revision and the specimen to seals, so validation can check that each is known. A name alone doesn't identify what was tested. Validation refuses a trial in these cases:
        
        - the revision's digest isn't the verified digest of its version;
        - the specimen's bundle doesn't verify, has another sha256 or is bound to another version.
        
        The schema only checks that `revision.id` is a well-formed revision. Trials are due before freeze as well as before issue. A trial due before issue must name the revision being issued, `flow.release_purpose.revision`, and the release step checks that (bead `bhn-9fbb`). No sealed manifest records a specimen id, so the specimen is bound by its bundle only. Validation also refuses a trial whose seals it can't read, a cited decision with no readable record, and a trial id that the file repeats. The schema sets no maximum. Validation refuses more than 1,000 trials, and a `conditions` or `observed` longer than 4,000 characters. Spec 009's limit registry will hold both limits (bead `bhn-ektj`). Until a seal reader serves those checks (bead `bhn-sqtk`), validation refuses every trial as unverified. The release step decides which trials count (bead `bhn-9fbb`). Spec 001 owns the contract. Migration note: none, because no file of this shape existed before.
        """,
    }
  ]
)
namespace Records.Trial;

/** Provisional: the trials of a project, design/trials.yaml (spec 001, FR-073). A trial is an observation on a specimen of a revision, against one requirement, under stated conditions. It names its revision and its specimen, and binds each to a sealed manifest by its sha256, because a name alone doesn't identify what was tested. Validation verifies both against the version's seals: the revision's manifest_sha256 must be the version digest of the trial's version, and the specimen's bundle must verify, have that manifest sha256 and be bound to the same version. A trial that fails either check never counts. Which trials are due is read from the version's sealed requirements (record/requirements verification.trial), never from this file. A trial counts only when it passed, is on the candidate version and verifies; one due before issue must also name the revision the release issues (record/product flow.release_purpose) */
@summary("benchhand trial record (design/trials.yaml), provisional")
@id("https://benchhand.dev/contracts/record/trial.schema.json")
@extension("x-version", "0.2.0")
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
