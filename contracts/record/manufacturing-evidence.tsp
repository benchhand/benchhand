// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "./bundle-manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/manufacturing-evidence/")
@extension(
  "x-history",
  #[
    #{
      version: "3.0.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/manufacturing-evidence.schema.json` moves from 2.0.0 to 3.0.0.
        """,
    },
    #{
      version: "2.0.0",
      note: """
        `record/manufacturing-evidence.schema.json` 2.0.0 lets a ledger entry's `bundle.path` name a sealed bundle under `.benchhand/sealed/` as well as a `design/` or `hw/` path (spec 003, FR-012; bead `bhn-9rr9`). The path was a `Common.project_path`; it is now that or a `record/bundle-manifest` `sealed_bundle_path`. The change is a pure widening: every 1.x ledger still validates. The breaking-change check counts the wrapped `anyOf` as an exact change, the removed `$ref`, and asks for a major version, as it did for `record/bundle-manifest` 2.0.0. Nothing is released, so the major costs nothing. Migration note: none.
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
namespace Records.ManufacturingEvidence;

/** Accepted evidence per requirement, part, component, interface or operation, one entry per evidence level: CAD-valid, geometrically manufacturable, process planned, simulation-supported and physically validated are independent facets. A pass or fail cites its artifacts or sealed bundle and the configuration, material, process and conditions it applies to; physically validated evidence also records the specimen, protocol, instrument calibration, results, date, approver and scope. Planned and unknown are never a pass, and waived stays waived */
@summary("benchhand evidence ledger (design/manufacturing/evidence.yaml)")
@id("https://benchhand.dev/contracts/record/manufacturing-evidence.schema.json")
@extension("x-version", "3.0.0")
model ManufacturingEvidence {
  entries: entry[];
}

union fingerprint_domain {
  "material",
  "lot",
  "condition",
  "process",
  "route",
  "orientation",
  "setup",
  "capability",
  "finish",
  "load",
  "environment",
  "interface",
  "occurrences",
  "criterion",
  "source",
  "geometry",
  "use_case",
  "appearance",
}

@extension(
  "anyOf",
  #[#{ required: #["requirement"] }, #{ required: #["obligation"] }]
)
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ result: #{ `enum`: #["pass", "fail"] } } },
      then: #{
        required: #["configuration", "criterion"],
        anyOf: #[#{ required: #["artifacts"] }, #{ required: #["bundle"] }],
      },
    },
    #{
      `if`: #{
        properties: #{
          result: #{ `enum`: #["pass", "fail"] },
          level: #{ `const`: "physically_validated" },
        },
      },
      then: #{ required: #["physical"] },
    },
    #{
      `if`: #{ properties: #{ result: #{ `const`: "waived" } } },
      then: #{ required: #["waiver"] },
      `else`: #{ not: #{ required: #["waiver"] } },
    }
  ]
)
@extension("x-keyword-order", #["anyOf", "allOf"])
model entry {
  id: Common.evidence_id;
  requirement?: Common.requirement_id;
  obligation?: Common.obligation_id;
  subject: Common.subject;
  level: Common.evidence_level;
  result: "unknown" | "planned" | "pass" | "fail" | "waived";
  method: Common.text;
  criterion?: Common.criterion;
  source?: Common.source;
  configuration?: {
    version: Common.version;
    manifest_sha256: Common.sha256;
    rev?: Common.revision;
    geometry_sha256?: Common.sha256;
  };

  /** sha256 of each normalized dependency the evidence relied on, by domain; a changed fingerprint makes the evidence stale until an impact assessment carries it forward */
  @minProperties(1)
  @extension("propertyNames", fingerprint_domain)
  @extension(
    "x-keyword-order",
    #["minProperties", "propertyNames", "additionalProperties"]
  )
  fingerprints?: Record<Common.sha256>;

  @minItems(1)
  artifacts?: Common.file_hash[];

  bundle?: {
    /** the bundle directory, project-relative: a sealed bundle under .benchhand/sealed/, or a legacy hw/ path */
    path: BundleManifest.sealed_bundle_path | Common.project_path;

    manifest_sha256: Common.sha256;
  };
  tool?: Common.text;
  producer?: Common.text;
  uncertainty?: Common.text;
  coverage?: Common.text;
  physical?: {
    /** the actual item tested: coupon, part or assembly, with its identity */
    specimen: Common.text;

    /** the as-built configuration and revision */
    configuration: Common.text;

    /** the material and lot as used */
    material: Common.text;

    /** the route and settings as used */
    process: Common.text;

    protocol: Common.text;
    setup?: Common.text;

    /** the instrument and its calibration */
    instrument: Common.text;

    results: Common.text;
    date: Common.date;
    approver: Common.text;

    /** what the result covers: a coupon covers its coupon scope, not assembly or end-use life */
    scope: Common.text;
  };
  waiver?: Common.waiver;

  @minItems(1)
  @uniqueItems
  decisions?: Common.decision[];

  note?: Common.text;
}

@@example(
  ManufacturingEvidence,
  #{
    entries: #[
      #{
        id: "EV-001",
        requirement: "REQ-001",
        subject: #{ PN: "TST-0001" },
        level: "physically_validated",
        result: "pass",
        method: "coupon load test",
        criterion: #{
          property: "load",
          operator: ">=",
          value: 11,
          units: "N",
          source: #{
            kind: "user",
            reference: "bench test request",
            origin: "the user",
          },
        },
        configuration: #{
          version: "v1",
          manifest_sha256: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
          rev: "X1",
        },
        artifacts: #[
          #{
            path: "design/manufacturing/sources/test.csv",
            sha256: "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
          }
        ],
        physical: #{
          specimen: "coupon 1",
          configuration: "v1",
          material: "TST lot 1",
          process: "print",
          protocol: "TST protocol",
          instrument: "TST scale, calibrated",
          results: "12 N",
          date: "2026-01-02",
          approver: "lead",
          scope: "coupon only",
        },
      },
      #{
        id: "EV-002",
        requirement: "REQ-002",
        subject: #{ PN: "TST-0001" },
        level: "process_planned",
        result: "planned",
        method: "print trial",
      }
    ],
  }
);
