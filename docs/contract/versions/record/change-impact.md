# `record/change-impact` version history

`record/change-impact.schema.json` (version `0.1.0`) is provisional. It is the payload of `flow.impact`, which the tool computes and never stores (spec 013, FR-020 to FR-028, FR-056, FR-057 and FR-070). It requires every field but `proposed_recheck_from`, and refuses any other key:

- `since` and `status` (`unchanged`, `impact` or `incomplete`);
- `incomplete`, each unread input with the subjects it might affect, and `recheck`, the window of stages a gate treats as not passed;
- `changed`, `additions` and `removals`, keyed by subject key: a PN, an interface id, `op:<operation>`, a requirement id or `product`;
- `stale_obligations` and `stale_evidence`, with the domains of `record/manufacturing-evidence`'s `fingerprint_domain`, or `unrecorded` for evidence that recorded no fingerprints;
- `carry_forward`, `selection`, `affected_parts` and `findings`;
- `truncated`, which names each cut list, `findings` included, with the count it left out (FR-056).

`since` names the sealed version that `flow.impact` compared against (FR-064). The in-process comparison of two records returns its own result without `since` and is never this payload.

An unread input is a plain path string, not a `Common.project_path`, because it can name a `.benchhand/sealed` path. The list bound is the fixed constant `IMPACT_MAX_ENTRIES` in `benchhand_core.record.impact.limits`, and no setting holds it (FR-041, FR-061). Spec 013 owns it. Migration note: none, because no message of this shape existed before.

`record/change-impact.schema.json` 0.2.0 adds the optional `service_class_downgrade` (spec 007, FR-048; bead bhn-2khm). It holds `before` and `after`, each a `record/common` `service_class`, and `waived_obligations`, the obligation ids that a ledger waiver covers now and that the earlier class would have refused. It is present only when the current product's service class is lower than the earlier side's. `truncated` may name `service_class_downgrade`, for a cut `waived_obligations`. The change is additive, because the field is optional, so a 0.1.0 payload stays valid. Migration note: none.
