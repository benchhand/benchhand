// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The result blob that <P>/results/<wt>/<op_id> names: the stored reply of a finished write plan, so a retry with
// the same op_id returns it and a replay after it only resumes (design-v8.7 §§3, 5 Restore; bead bhn-gp6tx.2)
// [C-18, FI-8]. A named save's result (M2.8) joins this record with its own reply.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/result/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `store/result.schema.json` (version `0.1.0`) is provisional and new. Its root, `ResultRecord`, is the blob that `<P>/results/<wt>/<op_id>` names, the stored reply of a finished write plan, so a retry with the same `op_id` returns it and a replay after it only resumes (design-v8.7 §§3, 5 Restore; bead `bhn-gp6tx.2`) [C-18, FI-8]. It holds `format`, `op_id`, `kind`, `plan_id`, the plan that wrote it, so a replay of another plan never takes it for its own, `at`, and `reply`: the `direction`, the commit `to`, the `recovered` slots and `recovered_omitted`, how many more the record leaves out to stay within its read cap. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.Result;

/** Provisional: the stored reply of a finished operation. kind is the operation: a restore, a decision retitle or a flow loop back. plan_id is the plan that wrote it, so a replay of another plan never takes it for its own. at is when the result was written, in UTC to the second. The object is closed */
@summary("ResultRecord")
@id("https://benchhand.dev/contracts/store/result.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model ResultRecord {
  format: "benchhand.result/1";

  @pattern("^[0-9A-HJKMNP-TV-Z]{26}$")
  op_id: string;

  kind: "restore" | "decision" | "flow";

  @pattern("^[0-9A-HJKMNP-TV-Z]{26}$")
  plan_id: string;

  at: ResultTimestamp;
  reply: PlanReply;
}

/** The reply of a write plan that finished: the direction it finished in, to, the commit that <W>/head names once it is done (the plan's to on resume, its from on abort), recovered, each slot whose bytes differed from its start when the plan completed, which an editor wrote through a descriptor it opened before the displacement, and recovered_omitted, how many more such slots the record leaves out to stay within its 64 KiB read cap; recovered list names every slot */
model PlanReply {
  direction: "resume" | "abort";

  @pattern("^[0-9a-f]{40}$")
  to: string;

  recovered: RecoveredSlot[];

  @minValue(0)
  recovered_omitted: int32;
}

/** A slot the reply names as write.recovered: the project path it was displaced from and the slot file, relative to the project folder */
model RecoveredSlot {
  path: ResultFilePath;
  slot: ResultFilePath;
}

/** A file's path relative to the project folder: / separators, not absolute, no empty, . or .. segment, no trailing /, and no control character (U+0000 to U+001F, U+007F) */
@pattern("^[^/\\u0000-\\u001f\\u007f]+(/[^/\\u0000-\\u001f\\u007f]+)*$")
@extension("not", #{ pattern: "(^|/)\\.{1,2}(/|$)" })
scalar ResultFilePath extends string;

/** A date-time in UTC to the second, RFC 3339-shaped: an uppercase T and the offset Z */
@pattern("^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])T([01][0-9]|2[0-3]):[0-5][0-9]:([0-5][0-9]|60)Z$")
scalar ResultTimestamp extends string;

@@example(
  ResultRecord,
  #{
    format: "benchhand.result/1",
    op_id: "01JH0000000000000000000001",
    kind: "restore",
    plan_id: "01JH0000000000000000000002",
    at: "2026-12-22T10:00:00Z",
    reply: #{
      direction: "resume",
      to: "2222222222222222222222222222222222222222",
      recovered: #[],
      recovered_omitted: 0,
    },
  }
);
