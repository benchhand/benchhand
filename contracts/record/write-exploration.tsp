// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// record.write_exploration: create an exploration, add a round to it and update its latest round, in
// explorations/EX-nnn-<slug>/ (proposal "Exploration history on the Design page", 2026-12-24, §1 How the agent writes
// it; bead bhn-bn3w.9.28, M6.10b) [C-17].

import "@typespec/json-schema";
import "../project/exploration.tsp";
import "../project/exploration-round.tsp";
import "../store/one-path-plan.tsp";
import "../store/result.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}record/write-exploration/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `record/write-exploration.schema.json` 0.2.0 makes `op_id` optional on `record.write_exploration` (bead `bhn-9rd01`). A call that leaves it out gets a ULID the server makes, and the envelope's `op_id` (`envelope/envelope` 0.10.0) reports the one the write ran on, so a caller that wants to retry has it; a call that gives one works as before. Every caller had to make a ULID, which cost an agent a hand-written generator in each script. The change loosens a required argument, so it is additive. Its `idempotentHint` is now false: a call that leaves `op_id` out and is sent again runs as a new write, so only a caller that gives its own `op_id` before the first attempt can retry safely. Migration note: none.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `record/write-exploration.schema.json` (version `0.1.0`) is provisional and new. Its root, `RecordWriteExplorationArguments`, holds the arguments of `record.write_exploration` (bead `bhn-bn3w.9.28`, M6.10b): `op_id` and `action` are required. `action` `create` needs `title` and takes `question` and `scale`; `add_round` needs `exploration` and `round`, and takes `fates` and `sketches`; `update_round` needs `exploration`, `round`, `number` and `sha256`, and takes `sketches`. Each action refuses the arguments of the others. `round` is a round file without its `round` and `date`, which the tool sets. A fate is `carried`, `dropped` (with a `reason`), `merged` (with `into` and a `reason`) or `chosen`. A sketch import names a concept of the round and a project file to copy. The payload is `Store.Result.ExplorationReply`, and the descriptor sets `v8_layout`. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Records.WriteExploration;

const recordWriteExplorationTool: Tool.Descriptor.ToolDescriptor = #{
  name: "record.write_exploration",
  title: "Write an exploration or one of its rounds",
  description: "Records a design exploration in explorations/EX-nnn-<slug>/. create writes exploration.toml, numbered one past the highest EX number in explorations/. add_round writes round-NN.toml, numbered one past the exploration's highest round and dated today, and sets the fate the call gives of every concept the previous round left open, in one write plan, so no earlier round stays open. update_round replaces the latest round's content from sha256, the sha256 of its file's bytes as record.read or the last write returned them; an earlier round is history and is refused as exploration.round_closed. A sketch import copies a PNG, JPEG or WebP of at most 2 MiB, judged by its bytes, from a project file reached with no link followed, to sketches/<concept>.<ext>, with a round suffix, then a count, when the folder or an earlier import of the call holds that name, and names it in the round. Every write is create-only for a new file, and a file an editor saved since is write.conflict, with its bytes kept. A retry with the same op_id of a write that completed returns its first reply and writes nothing; a refusal stores no reply, so a retry of a refused call is judged again against the files as they are then. Nothing is written for a refusal: an unknown exploration, a fate missing or naming no open concept, a round past 99, an exploration past EX-999, a linked explorations/ folder, a round file that isn't UTF-8, a file that would break its contract, or an exploration the save's exploration checks would fail at a file the call writes.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: #{
    read_only: false,
    destructive: false,
    idempotent: false,
    open_world: false,
  },
};

/** Provisional: the arguments of record.write_exploration (bead bhn-bn3w.9.28). op_id is the call's id: a retry with it of a write that completed returns the first reply, and a refused call stores none. action create needs title and takes question and scale; add_round needs exploration and round and takes fates and sketches; update_round needs exploration, round, number and sha256 and takes sketches. Each action refuses the arguments only another action takes. The payload is RecordWriteExplorationPayload */
@summary("benchhand record.write_exploration arguments, provisional")
@id("${ID_PREFIX}record/write-exploration.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension("x-tool", recordWriteExplorationTool)
@extension("x-tool-payload", RecordWriteExplorationPayload)
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ action: #{ `const`: "create" } } },
      then: #{
        required: #["title"],
        not: #{
          anyOf: #[
            #{ required: #["exploration"] },
            #{ required: #["round"] },
            #{ required: #["number"] },
            #{ required: #["sha256"] },
            #{ required: #["fates"] },
            #{ required: #["sketches"] }
          ],
        },
      },
    },
    #{
      `if`: #{ properties: #{ action: #{ `const`: "add_round" } } },
      then: #{
        required: #["exploration", "round"],
        not: #{
          anyOf: #[
            #{ required: #["title"] },
            #{ required: #["question"] },
            #{ required: #["scale"] },
            #{ required: #["number"] },
            #{ required: #["sha256"] }
          ],
        },
      },
    },
    #{
      `if`: #{ properties: #{ action: #{ `const`: "update_round" } } },
      then: #{
        required: #["exploration", "round", "number", "sha256"],
        not: #{
          anyOf: #[
            #{ required: #["title"] },
            #{ required: #["question"] },
            #{ required: #["scale"] },
            #{ required: #["fates"] }
          ],
        },
      },
    }
  ]
)
model RecordWriteExplorationArguments {
  /** The call's id, a ULID, optional. A retry with the op_id of a write that finished returns its stored first reply and writes nothing; a refusal stores none. To retry safely after a lost reply, give your own op_id before the first attempt: a call that leaves it out gets a new one, which only the result's op_id reports, so the same call sent again runs as a new write */
  op_id?: Store.OnePathPlan.OpUlid;

  /** create writes a new exploration, add_round its next round, update_round its latest round */
  action: RecordWriteExplorationAction;

  /** The exploration a round belongs to */
  exploration?: Project.Exploration.ProjectExplorationId;

  /** create: the exploration's title, one line of at most 120 characters, which its folder's slug comes from */
  @extension("not", #{ pattern: "[\\n\\r]" })
  @maxLength(120)
  title?: Project.Decision.ProjectNonblankText;

  /** create: the question the rounds explore, at most 1000 characters */
  @maxLength(1000)
  question?: Project.Decision.ProjectNonblankText;

  /** create: the top of every round's score scale, 2 to 10; omitted, 5 */
  @minValue(2)
  @maxValue(10)
  scale?: int32;

  /** add_round and update_round: the round's content, which replaces the latest round's on update_round */
  round?: RecordWriteExplorationRound;

  /** update_round: the round it updates, which must be the exploration's latest */
  @minValue(1)
  @maxValue(99)
  number?: int32;

  /** update_round: the sha256 of the round file's bytes that the update starts from, in lowercase hex */
  sha256?: Store.OnePathPlan.FileSha256;

  /** add_round: the fate of each concept the previous round left open, which the call must give for every one */
  @maxItems(12)
  fates?: RecordWriteExplorationFate[];

  /** add_round and update_round: images to copy into sketches/ and name as a concept's sketch */
  @maxItems(12)
  sketches?: RecordWriteExplorationSketch[];
}

/** What record.write_exploration does */
union RecordWriteExplorationAction {
  "create",
  "add_round",
  "update_round",
}

/** A round as the call gives it: a round file without round and date, which the tool sets */
model RecordWriteExplorationRound {
  ...OmitProperties<Project.ExplorationRound.RoundFile, "round" | "date">;
}

/** The fate of a concept the previous round left open. dropped needs a reason, merged needs into and a reason, and no other status takes into */
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ status: #{ `const`: "dropped" } } },
      then: #{ required: #["reason"] },
    },
    #{
      `if`: #{ properties: #{ status: #{ `const`: "merged" } } },
      then: #{ required: #["into", "reason"] },
    },
    #{
      `if`: #{ not: #{ properties: #{ status: #{ `const`: "merged" } } } },
      then: #{ not: #{ required: #["into"] } },
    }
  ]
)
model RecordWriteExplorationFate {
  /** The open concept of the previous round */
  id: Project.Shared.ProjectEntityId;

  /** Any status but open */
  status: "carried" | "dropped" | "merged" | "chosen";

  /** Why, at most 500 characters */
  @maxLength(500)
  reason?: Project.Decision.ProjectNonblankText;

  /** merged: the concept it went into */
  into?: Project.Shared.ProjectEntityId;
}

/** An image to import as a concept's sketch: the concept of the round, and the project file to copy, relative to the project folder */
model RecordWriteExplorationSketch {
  concept: Project.Shared.ProjectEntityId;

  @maxLength(500)
  from: Store.OnePathPlan.ProjectFilePath;
}

/** What record.write_exploration returns: the file it wrote and every file of the call (Store.Result.ExplorationReply) */
model RecordWriteExplorationPayload {
  ...Store.Result.ExplorationReply;
}

@@example(
  RecordWriteExplorationArguments,
  #{
    op_id: "01JFZ8Q4K2M7N3P5R6S8T9V0WX",
    action: "create",
    title: "Harness anchor",
    question: "How the harness anchors to the mount",
  }
);
@@example(
  RecordWriteExplorationArguments,
  #{
    op_id: "01JFZ8Q4K2M7N3P5R6S8T9V0WY",
    action: "add_round",
    exploration: "EX-001",
    round: #{
      title: "Clamp study",
      stage: "concept",
      concepts: #[
        #{ id: "clamp-collar", label: "Bought clamp collar", status: "open" }
      ],
    },
    fates: #[
      #{ id: "shaft-root", status: "dropped", reason: "Frost locks the pawl" }
    ],
    sketches: #[
      #{ concept: "clamp-collar", from: ".benchhand/tmp/collar.png" }
    ],
  }
);
@@example(
  RecordWriteExplorationPayload,
  #{
    exploration: "EX-001",
    path: "explorations/EX-001-harness-anchor/round-02.toml",
    round: 2,
    created: true,
    written: #[
      "explorations/EX-001-harness-anchor/round-01.toml",
      "explorations/EX-001-harness-anchor/round-02.toml",
      "explorations/EX-001-harness-anchor/sketches/clamp-collar.png"
    ],
    sha256: "60303ae22b998861bce3b28f33eec1be758a213c86c93c076dbe9f558c11c752",
  }
);
