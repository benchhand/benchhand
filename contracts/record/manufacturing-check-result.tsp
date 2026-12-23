// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/manufacturing-check-result/")
@extension(
  "x-history",
  #[
    #{
      version: "2.0.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/manufacturing-check-result.schema.json` moves from 1.0.1 to 2.0.0.
        """,
    },
    #{
      version: "1.0.1",
      note: """
        The record folder rename from `hw/` to `design/` (spec 003, FR-001) changed the descriptions, summaries and `@@example` values that named `hw/`, in every other contract that did. Each of these files raised its patch version once: `common/finding`, `env/setup`, `envelope/envelope`, `flow/activation`, `flow/migration`, `flow/view`, `provider/protocol`, `tool/audit`, `tool/provenance`, and under `record/` the `assembly`, `bom-row`, `bundle-manifest`, `decision`, `drawing`, `evidence-assessment`, `interfaces`, `manufacturing-capabilities`, `manufacturing-check-result`, `manufacturing-evidence`, `manufacturing-findings`, `manufacturing-guideline`, `manufacturing-materials`, `manufacturing-selection`, `part`, `policy`, `product`, `requirements`, `trial` and `verification-row` contracts. No accepted instance changed. The generated Python models take their class names from the summaries, so `BenchhandProductRecordHwProductYaml` is now `BenchhandProductRecordDesignProductYaml`, and the same holds for every record document model. An example that shows a prototype value keeps `hw/`. These are a sealed bundle or a producer bundle in a prototype project (`decision`, `evidence-assessment` and `manufacturing-findings`), and the descriptions that name a legacy `hw/` path (`bundle-manifest`, `manufacturing-findings` and `trial`). A sealed path in a description moved to `.benchhand/sealed/` (`evidence-assessment`, `manufacturing-check-result` and `envelope`). Migration note: none for instances. Code that imports a generated record model by its class name takes the new name.
        """,
    }
  ]
)
namespace Records.ManufacturingCheckResult;

/** One producer's required-check packet for one version: the obligations it was asked to cover (enumerated from the record before it ran), one outcome per obligation, its findings, the dependency fingerprints it read and whether it covered every expected obligation. A producer cannot shrink its scope by omission: an expected obligation without an outcome makes the packet incomplete, and unknown never counts as pass. Ported to v3 from the prototype's manufacturing-check-result schema at reference_commit 412b5d9: its record_version is the v3 record_version */
@summary("benchhand manufacturing-intent check result (result.json of a .benchhand/sealed/checks/<V>/<S> bundle)")
@id("https://benchhand.dev/contracts/record/manufacturing-check-result.schema.json")
@extension("x-version", "2.0.0")
model ManufacturingCheckResult {
  schema_version: 1;
  record_version: Common.record_version;

  /** the writing tool and its version */
  producer: Common.text;

  @minItems(1)
  scope: Common.subject[];

  expected: Common.obligation[];
  outcomes: Common.obligation_outcome[];
  findings: Common.finding[];

  /** sha256 of each input the producer read, by name, such as the part record, material and capability profiles and the geometry */
  @extension("propertyNames", Common.semantic_id)
  dependencies: Record<Common.sha256>;

  /** true only when every expected obligation has an outcome */
  complete: boolean;

  /** fail if any outcome fails, else unknown if any is unknown or the packet is incomplete, else not_assessed if any outcome is, else pass (not_applicable outcomes aside) */
  result: Common.outcome;
}

@@example(
  ManufacturingCheckResult,
  #{
    schema_version: 1,
    record_version: 3,
    producer: "TST producer 1.0",
    scope: #[#{ PN: "TST-0001" }],
    expected: #[
      #{
        id: "cad.readback@TST-0001",
        family: "cad.readback",
        subject: #{ PN: "TST-0001" },
        level: "cad_valid",
        stage: Common.stage.layout,
        basis: "TST-0001: B-rep validity and readback",
      }
    ],
    outcomes: #[
      #{
        obligation: "cad.readback@TST-0001",
        outcome: "pass",
        level: "cad_valid",
        method: "TST readback",
        coverage: "the sealed STEP only",
      }
    ],
    findings: #[],
    dependencies: #{
      geometry: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    },
    complete: true,
    result: "pass",
  }
);
