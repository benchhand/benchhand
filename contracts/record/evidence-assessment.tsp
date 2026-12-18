// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../common/finding.tsp";
import "./bundle-manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/record/evidence-assessment/")
namespace Records.EvidenceAssessment;

/** The evidence of one built record version: the status of every obligation the record implies, each from three sources only (the record itself, the sealed required-check packets of the version and the accepted ledger design/manufacturing/evidence.yaml), the result of each evidence level per requirement, part, interface, assembly operation and the product as independent facets, the findings about the evidence, the unresolved critical producer findings and the acceptance digest a freeze records and a release checks. Unknown, planned and untested never become pass; stale evidence counts as nothing; a waived obligation stays waived */
@summary("benchhand evidence assessment of one built version")
@id("https://benchhand.github.io/benchhand/contracts/record/evidence-assessment.schema.json")
@extension("x-version", "2.0.0")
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
