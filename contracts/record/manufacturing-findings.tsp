// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "./bundle-manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/manufacturing-findings/")
@extension(
  "x-history",
  #[
    #{
      version: "2.0.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/manufacturing-findings.schema.json` moves from 1.2.1 to 2.0.0.
        """,
    },
    #{
      version: "1.2.1",
      note: """
        The record folder rename from `hw/` to `design/` (spec 003, FR-001) changed the descriptions, summaries and `@@example` values that named `hw/`, in every other contract that did. Each of these files raised its patch version once: `common/finding`, `env/setup`, `envelope/envelope`, `flow/activation`, `flow/migration`, `flow/view`, `provider/protocol`, `tool/audit`, `tool/provenance`, and under `record/` the `assembly`, `bom-row`, `bundle-manifest`, `decision`, `drawing`, `evidence-assessment`, `interfaces`, `manufacturing-capabilities`, `manufacturing-check-result`, `manufacturing-evidence`, `manufacturing-findings`, `manufacturing-guideline`, `manufacturing-materials`, `manufacturing-selection`, `part`, `policy`, `product`, `requirements`, `trial` and `verification-row` contracts. No accepted instance changed. The generated Python models take their class names from the summaries, so `BenchhandProductRecordHwProductYaml` is now `BenchhandProductRecordDesignProductYaml`, and the same holds for every record document model. An example that shows a prototype value keeps `hw/`. These are a sealed bundle or a producer bundle in a prototype project (`decision`, `evidence-assessment` and `manufacturing-findings`), and the descriptions that name a legacy `hw/` path (`bundle-manifest`, `manufacturing-findings` and `trial`). A sealed path in a description moved to `.benchhand/sealed/` (`evidence-assessment`, `manufacturing-check-result` and `envelope`). Migration note: none for instances. Code that imports a generated record model by its class name takes the new name.
        """,
    },
    #{
      version: "1.2.0",
      note: """
        `record/manufacturing-findings.schema.json` 1.2.0 names two definitions, so `flow/activation`'s finding facts can refer to them (spec 001, FR-070 and FR-071). The changes are:
        
        - `producer_bundle` is the producer bundle a disposition names, its `bundle` and its `manifest_sha256`. `disposition.producer` is now a `$ref` to it, with the same shape.
        - `finding_status` holds the statuses of a producer finding: every value of `disposition.status` but `accepted_not_verified`, which names a result row and never a finding. `disposition.status` stays one flat enum of five values, so a CEL scope over a disposition still types it as a `string` (ADR-0020). A test keeps the two lists apart by exactly that one value.
        
        The file accepts the same instances as 1.1.0, and the breaking-change check against `main` reports no breaking change. New definitions are additive, so the minor version goes up. A CEL scope that reaches `disposition.producer` now names its message `ProducerBundle`, after the definition, where it was `DispositionProducer`. No shipped scope reaches it. The generated Python model's `Producer` is now `ProducerBundle`, and `FindingStatus` is new. No code in this repository used the old name. Migration note: import `ProducerBundle`.
        """,
    },
    #{
      version: "1.1.0",
      note: """
        `record/manufacturing-findings.schema.json` 1.1.0 adds the `accepted_not_verified` disposition (spec 001, FR-070 and FR-071), as [flow-hybrid-delta](../../../flow-hybrid-delta.md) proposes. The hybrid flow extends this file rather than adding a second disposition record. The changes are:
        
        - `status` gains `accepted_not_verified`.
        - A disposition gains three optional fields:
          - `version`, a `Common.version`;
          - `requirement`, a `Common.requirement_id`;
          - `obligation`, a `Common.obligation_id`.
        - A fourth conditional joins the `allOf`. An `accepted_not_verified` disposition requires the three new fields and `decision`. The result bundle and its current result are the `producer` bundle and its `manifest_sha256`, which every disposition already names. That scope identifies the row, so the disposition needs no `finding`: a check packet can hold an `unknown` outcome with no findings. The conditional's `else` requires `finding` for every other status, so `finding` leaves the disposition's `required` list.
        - `producer.bundle` accepts a sealed bundle path under `.benchhand/sealed/` (spec 003), the `BundleManifest.sealed_bundle_path` scalar, as well as the legacy `hw/` path.
        - The descriptions say that the file is append-only. The profile's route table derives the activity that owns a finding from its code, so the record doesn't store it.
        
        The breaking-change check against `main` reports `/$defs/disposition/allOf/3` as `schema-constrained`. The change still widens the schema. The new `if` matches only the new status, which 1.0.0 refused, so its `then` never applies to a 1.0.0 disposition. Its `else` requires `finding`, which every 1.0.0 disposition names. The sealed path only adds accepted bundle paths. With no release tag reachable the check skips, so this note argues the widening, and the minor version goes up.
        
        The schema can't say that the named row reads `unknown`, or that the decision's scope covers the row. Both need the producer bundle and the decision record, so the evidence assessment checks them (spec 001, bead `bhn-5yn`). Until it does, an `accepted_not_verified` disposition settles nothing. A consumer that switches on `status` must handle `accepted_not_verified`, and a consumer of `finding` must handle a disposition without one. Migration note: none.
        """,
    }
  ]
)
namespace Records.ManufacturingFindings;

/** The lead's dispositions of immutable producer findings. Each names the exact producer bundle manifest it lives in and, apart from accepted_not_verified, the finding id; producer rows are never copied or edited here. The file is append-only: a later disposition of the same finding in the same bundle manifest supersedes an earlier one, and a rerun publishes a new bundle beside the old one, so it adds findings and never removes a fail. The activity that owns a finding is derived from its code by the flow profile's route table, and is not stored. Declining or waiving a finding never turns a mandatory fail or unknown into a pass: the original outcome is evaluated together with the permitted, scoped disposition */
@summary("benchhand finding dispositions (design/manufacturing/findings.yaml)")
@id("https://benchhand.dev/contracts/record/manufacturing-findings.schema.json")
@extension("x-version", "2.0.0")
model ManufacturingFindings {
  dispositions: disposition[];
}

/** One disposition of one producer finding, or of one result row. An accepted_not_verified disposition accepts one unknown row as accepted, not verified: it names one requirement, one version, the result bundle with its manifest sha256 (producer), one obligation in that bundle, and the owner's decision. That scope identifies the row, so it needs no finding id: a check packet can hold an unknown outcome with no findings. Every other status names its finding. It counts only while that row reads unknown and the decision's scope names the same requirement, obligation, version, bundle and manifest sha256; the row still reads unknown, and the same obligation in another bundle stays unverified. A disposition with that status on a row that reads pass or fail is refused */
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ status: #{ `const`: "accepted_waiver" } } },
      then: #{ required: #["waiver", "decision"] },
      `else`: #{ not: #{ required: #["waiver"] } },
    },
    #{
      `if`: #{ properties: #{ status: #{ `const`: "declined" } } },
      then: #{ required: #["decision"] },
    },
    #{
      `if`: #{ properties: #{ status: #{ `const`: "resolved" } } },
      then: #{
        anyOf: #[
          #{ required: #["replacement_evidence"] },
          #{ required: #["decision"] }
        ],
      },
    },
    #{
      `if`: #{ properties: #{ status: #{ `const`: "accepted_not_verified" } } },
      then: #{
        required: #["requirement", "version", "obligation", "decision"],
      },
      `else`: #{ required: #["finding"] },
    }
  ]
)
model disposition {
  /** the producer finding id; required for every status but accepted_not_verified, whose scope names its row */
  finding?: Common.semantic_id;

  code?: Common.finding_code;
  producer: producer_bundle;
  status:
    | "open"
    | "resolved"
    | "accepted_waiver"
    | "declined"
    | "accepted_not_verified";
  reason: Common.text;
  decision?: Common.decision;

  /** the built version the finding was given on */
  version?: Common.version;

  /** the requirement an accepted_not_verified disposition is scoped to */
  requirement?: Common.requirement_id;

  /** the obligation of the producer bundle whose row the disposition names */
  obligation?: Common.obligation_id;

  @minItems(1)
  @uniqueItems
  replacement_evidence?: Common.evidence_id[];

  waiver?: Common.waiver;
}

/** The producer bundle a disposition names: its directory and the sha256 of its manifest */
model producer_bundle {
  /** the producer bundle directory, project-relative: a sealed bundle under .benchhand/sealed/, or a legacy hw/ path */
  bundle: BundleManifest.sealed_bundle_path | Common.project_path;

  manifest_sha256: Common.sha256;
}

/** The dispositions of a producer finding: each status of disposition.status but accepted_not_verified, which names a result row and never a finding */
union finding_status {
  "open",
  "resolved",
  "accepted_waiver",
  "declined",
}

@@example(
  ManufacturingFindings,
  #{
    dispositions: #[
      #{
        finding: "overhang_1",
        producer: #{
          bundle: "hw/checks/v1/TST-0001",
          manifest_sha256: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        },
        status: "accepted_waiver",
        reason: "trial print",
        decision: "DR-001",
        waiver: #{
          decision: "DR-001",
          subject: #{ PN: "TST-0001" },
          criterion: "creep",
          operating_envelope: "below 30 deg_C",
          until_change: "any load change",
          reason: "trial",
          consequence: "sag",
          authority: "lead",
        },
      }
    ],
  }
);

@@example(
  ManufacturingFindings,
  #{
    dispositions: #[
      #{
        code: "assembly.access.unknown",
        producer: #{
          bundle: ".benchhand/sealed/checks/v3/assembly-access",
          manifest_sha256: "9b74c9897bac770ffc029102a200c5de4c5e7d1f3a2b6c8d9e0f1a2b3c4d5e6f",
        },
        status: "accepted_not_verified",
        reason: "no tool reach model yet; the owner accepts the row unverified",
        decision: "DR-020",
        version: "v3",
        requirement: "REQ-001",
        obligation: "assembly.access@op:op-1",
      }
    ],
  }
);
