# `jobs/tools` version history

`jobs/tools.schema.json` (version `0.2.0`) is provisional. It holds the inputs and payloads of the four `jobs.*` tools, and their descriptors (spec 004, FR-046 and FR-047). Each tool has its own input model, which carries its own `x-tool` and `x-tool-payload` (analyze T4):

- The root, `JobIdInput`, holds `job_id`, the `JobId` of `jobs/job`. `JobStatusInput`, `JobResultInput` and `JobCancelInput` spread it.
- `JobStartInput` holds `kind`, a `JobKind`, and `arguments`, a JSON object. Its optional `idempotency_key` is an `IdempotencyKey`, so the schema refuses a key outside that pattern (FR-026).
- `JobResult` is the payload of `jobs.result`. It holds the `job`, a `JobHandle`, and the kept, finalised `result`.
- `jobs.status` and `jobs.cancel` name `JobHandle` as their payload. `jobs.start` names `NoPayload`, because its handle travels in the envelope's `job` field.

The descriptors take the values of [spec 004's data model](../../../../specs/004-jobs/data-model.md#tool-descriptors). `jobs.start` is phase 4, with the first registered job kind, and sits behind the `jobs-start` feature flag, off by default (spec 014, FR-035). The other three tools are phase 3 and carry no flag (critique C10, lead decision LD2). Spec 004 declares the descriptors, and spec 011 owns their model. Spec 24 registers the tools, and until then each body is a stub. Migration note: none, because the contract is new.
