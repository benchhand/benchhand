// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../common/finding.tsp";
import "./bundle-manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/evidence-assessment/")
@extension(
  "x-history",
  #[
    #{
      version: "3.0.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/evidence-assessment.schema.json` moves from 2.0.0 to 3.0.0.
        """,
    },
    #{
      version: "2.0.0",
      note: """
        `record/evidence-assessment.schema.json` 2.0.0 takes the same change in the `bundle` of a critical finding, which may now name a sealed bundle under `.benchhand/sealed/` as well as a `design/` or `hw/` path (spec 003, FR-012; bead `bhn-9rr9`). It is a pure widening too, so every 1.x assessment still validates, and the check asks for a major version for the same reason. Migration note: none.
        """,
    },
    #{
      version: "1.2.0",
      note: """
        `record/evidence-assessment.schema.json` 1.2.0 adds the optional `accepted_not_verified` (bead `bhn-5yn`, spec 001 FR-071). It lists the result rows, each a `bundle` and an `obligation`, that the assessment let through because an `accepted_not_verified` disposition covers an unknown row and its decision accepts that exact row. The status of such an obligation still reads `unknown`. The change is additive, so a 1.1.0 assessment still validates. The field is left out when no row is let through, so the digest of an assessment with no accepted row doesn't change.
        """,
    },
    #{
      version: "1.1.0",
      note: """
        `record/evidence-assessment.schema.json` 1.1.0 adds the optional `causes` to an obligation status (bead `bhn-mol-t0l.3`, spec 005). A cause is a `code`, a `Common.finding_code`, and a `subject`, such as the assembly operation id. The status lists them for a joint the record judges, apart from its `reasons`, whose texts are fixed and quote no record value. The change is additive, so a 1.0.1 assessment still validates. The digest of an assessment leaves out a `causes` nobody set, so an approval over an assessment with no joint rows stays valid. An approval over an assessment whose joint rows changed their reason text, or gained `causes`, no longer matches: it refuses, which fails closed, and the owner must approve it again (a documented 0.x change).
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
namespace Records.EvidenceAssessment;

/** The evidence of one built record version: the status of every obligation the record implies, each from three sources only (the record itself, the sealed required-check packets of the version and the accepted ledger design/manufacturing/evidence.yaml), the result of each evidence level per requirement, part, interface, assembly operation and the product as independent facets, the findings about the evidence, the unresolved critical producer findings and the acceptance digest a freeze records and a release checks. Unknown, planned and untested never become pass; stale evidence counts as nothing; a waived obligation stays waived */
@summary("benchhand evidence assessment of one built version")
@id("https://benchhand.dev/contracts/record/evidence-assessment.schema.json")
@extension("x-version", "3.0.0")
model EvidenceAssessment {
  version: Common.version;

  /** sha256 of .benchhand/sealed/versions/<V>/manifest.json */
  manifest_sha256: Common.sha256;

  /** computed: producer outcomes whose inputs changed since the build are stale. not_computed: the built record could not be compared with the current one, so no producer pass, fail or not_applicable outcome counts, and a finding says why */
  build_staleness: "computed" | "not_computed";

  /** sha256 of the expected obligations, as canonical JSON */
  expected_sha256: Common.sha256;

  /** one status per expected obligation, sorted by obligation id */
  statuses: obligation_status[];

  /** per requirement, part, interface, op:<assembly operation> and product: each evidence level's worst status over its obligations, or not_required where none applies */
  facets: Record<facets>;

  findings: global.Common.Finding.Finding[];

  /** producer findings of severity critical whose outcome is fail or unknown and that no disposition settles */
  critical: critical_finding[];

  /** false when a producer packet was partial or refused */
  complete: boolean;

  acceptance: acceptance_formed | acceptance_refused;

  /** The result rows the assessment let through on an accepted unknown (spec 001, FR-071): an obligation of a sealed result bundle whose row reads unknown, covered by an accepted_not_verified disposition whose decision accepts that exact row. The obligation's status still reads unknown. Absent when no row is let through */
  accepted_not_verified?: accepted_row[];
}

/** One result row an accepted_not_verified disposition covers: the sealed result bundle and the obligation in it */
model accepted_row {
  bundle: BundleManifest.sealed_bundle_path | Common.project_path;
  obligation: Common.obligation_id;
}

union evidence_result {
  "pass",
  "fail",
  "waived",
  "not_applicable",
  "not_assessed",
  "stale",
  "planned",
  "unknown",
}

model obligation_status {
  obligation: Common.obligation;
  result: evidence_result;

  /** the packet bundles, ledger entry ids or `record` that decided it */
  sources: string[];

  reasons: string[];

  /** The findings behind the reasons of a joint the record judges, each by its stable code and the subject it is about, apart from the reason text, which quotes no record value, except that a place step the record decides keeps its authored reason and names its retaining step ids (spec 006 FR-020) */
  causes?: status_cause[];

  /** the approved waiver, when the result is waived */
  waiver?: Common.waiver;
}

model status_cause {
  code: Common.finding_code;

  /** What the cause is about, such as the assembly operation id */
  subject: Common.text;
}

union facet_result {
  evidence_result,
  "not_required",
}

model facets {
  cad_valid: facet_result;
  geometrically_manufacturable: facet_result;
  process_planned: facet_result;
  simulation_supported: facet_result;
  physically_validated: facet_result;
}

model critical_finding {
  finding: Common.semantic_id;
  code?: Common.finding_code;

  /** the producer bundle directory, project-relative: a sealed bundle under .benchhand/sealed/, or a legacy hw/ path */
  bundle: BundleManifest.sealed_bundle_path | Common.project_path;

  obligation?: Common.obligation_id;
  consequence?: Common.text;
}

/** The acceptance inventory (project-relative path to sha256) and its digest: sha256 of {"schema": "cad-acceptance-inventory/1", "files": the sorted [path, sha256] pairs} as canonical JSON */
model acceptance_formed {
  status: "formed";
  evidence_sha256: Common.sha256;
  inventory: Record<Common.sha256>;
}

model acceptance_refused {
  status: "refused";

  /** why the inventory cannot be formed: a missing, linked, escaping or refused path */
  reason: Common.text;
}

@@example(
  EvidenceAssessment,
  #{
    version: "v1",
    manifest_sha256: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    build_staleness: "computed",
    expected_sha256: "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    statuses: #[
      #{
        obligation: #{
          id: "cad.readback@TST-0001",
          family: "cad.readback",
          subject: #{ PN: "TST-0001" },
          level: "cad_valid",
          stage: Common.stage.layout,
          basis: "TST-0001: B-rep validity and readback",
        },
        result: "pass",
        sources: #["hw/checks/v1/cad"],
        reasons: #["TST readback"],
      }
    ],
    facets: #{
      `TST-0001`: #{
        cad_valid: "pass",
        geometrically_manufacturable: "not_required",
        process_planned: "not_required",
        simulation_supported: "not_required",
        physically_validated: "not_required",
      },
    },
    findings: #[],
    critical: #[],
    complete: true,
    acceptance: #{
      status: "formed",
      evidence_sha256: "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc",
      inventory: #{
        `design/verification.csv`: "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",
      },
    },
  }
);
