// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "./bundle-manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/record/manufacturing-findings/")
namespace Records.ManufacturingFindings;

/** The lead's dispositions of immutable producer findings. Each names the exact producer bundle manifest it lives in and, apart from accepted_not_verified, the finding id; producer rows are never copied or edited here. The file is append-only: a later disposition of the same finding in the same bundle manifest supersedes an earlier one, and a rerun publishes a new bundle beside the old one, so it adds findings and never removes a fail. The activity that owns a finding is derived from its code by the flow profile's route table, and is not stored. Declining or waiving a finding never turns a mandatory fail or unknown into a pass: the original outcome is evaluated together with the permitted, scoped disposition */
@summary("benchhand finding dispositions (design/manufacturing/findings.yaml)")
@id("https://benchhand.github.io/benchhand/contracts/record/manufacturing-findings.schema.json")
@extension("x-version", "1.2.1")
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
