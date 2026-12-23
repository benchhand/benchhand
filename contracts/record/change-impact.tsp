// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "./common.tsp";
import "./manufacturing-evidence.tsp";
import "../common/finding.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/change-impact/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/change-impact.schema.json` moves from 0.2.0 to 0.3.0.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `record/change-impact.schema.json` 0.2.0 adds the optional `service_class_downgrade` (spec 007, FR-048; bead bhn-2khm). It holds `before` and `after`, each a `record/common` `service_class`, and `waived_obligations`, the obligation ids that a ledger waiver covers now and that the earlier class would have refused. It is present only when the current product's service class is lower than the earlier side's. `truncated` may name `service_class_downgrade`, for a cut `waived_obligations`. The change is additive, because the field is optional, so a 0.1.0 payload stays valid. Migration note: none.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `record/change-impact.schema.json` (version `0.1.0`) is provisional. It is the payload of `flow.impact`, which the tool computes and never stores (spec 013, FR-020 to FR-028, FR-056, FR-057 and FR-070). It requires every field but `proposed_recheck_from`, and refuses any other key:
        
        - `since` and `status` (`unchanged`, `impact` or `incomplete`);
        - `incomplete`, each unread input with the subjects it might affect, and `recheck`, the window of stages a gate treats as not passed;
        - `changed`, `additions` and `removals`, keyed by subject key: a PN, an interface id, `op:<operation>`, a requirement id or `product`;
        - `stale_obligations` and `stale_evidence`, with the domains of `record/manufacturing-evidence`'s `fingerprint_domain`, or `unrecorded` for evidence that recorded no fingerprints;
        - `carry_forward`, `selection`, `affected_parts` and `findings`;
        - `truncated`, which names each cut list, `findings` included, with the count it left out (FR-056).
        
        `since` names the sealed version that `flow.impact` compared against (FR-064). The in-process comparison of two records returns its own result without `since` and is never this payload.
        
        An unread input is a plain path string, not a `Common.project_path`, because it can name a `.benchhand/sealed` path. The list bound is the fixed constant `IMPACT_MAX_ENTRIES` in `benchhand_core.record.impact.limits`, and no setting holds it (FR-041, FR-061). Spec 013 owns it. Migration note: none, because no message of this shape existed before.
        """,
    }
  ]
)
namespace Records.ChangeImpact;

/** Provisional: the payload of flow.impact, computed and never stored (spec 013, FR-020 to FR-028, FR-056, FR-057, FR-070). It compares an earlier record state with the current one over spec 007's domain fingerprints: the changed domains per subject, the subjects added and removed, the obligations and evidence made stale with their domains, the evidence that may carry forward, the selection comparison, the proposed recheck threshold and the affected parts. Each list and map is sorted by its key and cut at a fixed bound; truncated names each cut list with the count left out, and a reader treats a non-empty truncated as an incomplete result. The in-process result is never cut */
@summary("benchhand change impact (flow.impact payload), provisional")
@id("https://benchhand.dev/contracts/record/change-impact.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
model ChangeImpact {
  /** The earlier side: the sealed version flow.impact compared against (FR-064). The in-process comparison of two records returns its own result without since, and is never this payload */
  since: impact_since;

  /** unchanged only when both sides were read in full and no domain, addition, removal or selection input changed; incomplete when a side couldn't be read */
  status: impact_status;

  /** Each input that couldn't be read, with the subjects it might affect; empty unless status is incomplete */
  incomplete: unread_input[];

  recheck: recheck_window;

  /** The changed domains of each subject */
  @extension("propertyNames", subject_key)
  changed: Record<subject_domains>;

  /** Subjects only on the current side */
  additions: subject_key[];

  /** Subjects only on the earlier side */
  removals: subject_key[];

  /** The changed domains each stale obligation depends on */
  @extension("propertyNames", Common.obligation_id)
  stale_obligations: Record<subject_domains>;

  /** The changed domains each stale evidence entry depends on, or unrecorded when it recorded no fingerprints */
  @extension("propertyNames", Common.evidence_id)
  stale_evidence: Record<stale_evidence_domains>;

  /** Evidence that may carry forward: candidates only, never accepted */
  carry_forward: carry_forward_candidate[];

  selection: selection_comparison;

  /** The stage the recheck proposes to restart from; never later than the recorded recheck_from */
  proposed_recheck_from?: Common.stage;

  /** After freeze only: the changed parts and their dependents */
  affected_parts: Common.pn[];

  /** Present only when the product's service class is lower than on the earlier side (spec 007, FR-048) */
  service_class_downgrade?: service_class_downgrade;

  /** Each cut list of this payload, with the count of entries left out */
  @extension("propertyNames", truncated_list)
  truncated: Record<omitted_count>;

  findings: global.Common.Finding.Finding[];
}

union impact_status {
  "unchanged",
  "impact",
  "incomplete",
}

union recheck_status {
  "complete",
  "incomplete",
}

/** A fingerprinted subject, as spec 007's fingerprints.subject_key forms it: a PN, an interface id, op:<assembly operation id>, a requirement id or product */
@pattern("^([A-Z]{2,5}-[0-9]{4}|IF-[0-9]{3}|op:[a-z][a-z0-9_-]*|REQ-[0-9]{3}|product)$")
scalar subject_key extends string;

@extension("x-inline", true)
model subject_domains is ManufacturingEvidence.fingerprint_domain[];

union stale_evidence_domain {
  ManufacturingEvidence.fingerprint_domain,
  "unrecorded",
}

@extension("x-inline", true)
model stale_evidence_domains is stale_evidence_domain[];

union truncated_list {
  "incomplete",
  "changed",
  "additions",
  "removals",
  "stale_obligations",
  "stale_evidence",
  "carry_forward",
  "affected_parts",
  "service_class_downgrade",
  "findings",
}

@extension("x-inline", true)
@minValue(1)
scalar omitted_count extends integer;

model impact_since {
  version?: Common.version;
  manifest_sha256?: Common.sha256;
}

model unread_input {
  /** The project-relative path of the input; it can name a .benchhand/sealed path, so it isn't a Common.project_path */
  input: Common.text;

  subjects: subject_key[];
}

/** The window a gate treats as not passed */
model recheck_window {
  status: recheck_status;
  stages: Common.stage[];
}

/** A product service class lower than on the earlier side, with each obligation that a ledger waiver covers now and that the earlier class would have refused. after is unknown when the current record names no known class. The list is sorted and cut at a fixed bound */
model service_class_downgrade {
  before: Common.service_class;
  after: Common.service_class;
  waived_obligations: Common.obligation_id[];
}

model carry_forward_candidate {
  evidence: Common.evidence_id;
  note: Common.text;
}

/** Each side's selection input digest of its own inputs, never a recorded digest. compared is false when either side has no selection record or its inputs can't be read */
model selection_comparison {
  compared: boolean;
  changed?: boolean;
}

@@example(
  ChangeImpact,
  #{
    since: #{
      version: "v1",
      manifest_sha256: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    },
    status: "impact",
    incomplete: #[],
    recheck: #{ status: "complete", stages: #[Common.stage.detail] },
    changed: #{ `TST-0001`: #["material", "geometry"] },
    additions: #["TST-0002"],
    removals: #["IF-001"],
    stale_obligations: #{ `cad.readback@TST-0001`: #["geometry"] },
    stale_evidence: #{ `EV-001`: #["material"], `EV-002`: #["unrecorded"] },
    carry_forward: #[
      #{ evidence: "EV-003", note: "the finish did not change" }
    ],
    selection: #{ compared: true, changed: false },
    proposed_recheck_from: Common.stage.detail,
    affected_parts: #[],
    truncated: #{},
    findings: #[],
  }
);
