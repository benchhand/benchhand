# `validation/tools` version history

`validation/tools.schema.json` (version `0.2.0`) is provisional. It holds the arguments and payloads of spec 007's three Phase 3 tools and carries their descriptors (spec 007, FR-028 and FR-044; plan.md, Tools; research R15). The names are the catalogue's (lead, 2026-11-28, 007-Q4). Each descriptor is `read`, with stage-gate class `none`, phase 3, no flag and no idempotency key, and the annotations read-only, not destructive, idempotent and closed world:

- `record.validate` (`recordValidateTool`, `sync`): its input, the `$defs` entry `RecordValidateInput`, is `NoArguments`. The payload is `tool/descriptor`'s `NoPayload`, because the findings are the envelope's.
- `evidence.assess` (`evidenceAssessTool`, `sync-or-job`): its input, `EvidenceAssessInput`, holds the optional `version`, a `record/common` `version`. The payload is `record/evidence-assessment`.
- `evidence.digest` (`evidenceDigestTool`, `sync`): its input, `EvidenceDigestInput`, holds the optional `version`. The payload is the root, `EvidenceDigest`. It requires `evidence_sha256`, a `record/common` `sha256`, and `inventory`, a map from project path to `sha256`, and refuses any other key.

Without a `version`, both evidence tools resolve the latest sealed version once. Bead `bhn-f9nh` builds the bodies. Spec 007 owns the contract. Migration note: none, because no message of these shapes existed before.
