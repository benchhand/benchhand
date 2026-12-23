// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The inputs and payloads of spec 005's three Phase 3 profile tools and their descriptors (spec 005, FR-077;
// plan.md, Contracts 3; lead decision 005-Q1; critique C6). project.questions and project.check_profile take no
// arguments: the project is the call context's (spec 011). project.record_profile takes, for each applicable field,
// an answer or an accepted default, typed by the field's own product contract, so a string where a field takes
// none is refused at its pointer before the body runs (FR-082). The bodies are the record service's
// (benchhand_core.record.profile); spec 011 owns the descriptor model and the chain.

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../record/common.tsp";
import "../record/product.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/project/profile/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `project/profile.schema.json` (version `0.2.0`) is provisional. It holds the arguments and payloads of spec 005's three Phase 3 profile tools and carries their descriptors (spec 005, FR-077; plan.md, Contracts 3; lead decision 005-Q1). Each descriptor has stage-gate class `none`, execution mode `sync`, phase 3, no flag and no idempotency key, and the annotations not destructive and closed world:
        
        - `project.questions` (`projectQuestionsTool`, `read`, read-only and idempotent): its input, the `$defs` entry `ProjectQuestionsInput`, is `NoArguments`. The payload, `ProfileQuestions`, lists every project-start question in order. Each `ProfileQuestion` holds its `number`, its `wording`, `applies` and the `fields` its answer fills. Each `ProfileQuestionField` holds its `field`, the key that `flow.profile.asked` uses, its `default` from `record/product`, and `applies`. An `if`, `then` and `else` on both require `reason`, `fdm_not_planned` or `print_in_place_not_offered`, when `applies` is false, and refuse it when it is true.
        - `project.record_profile` (`projectRecordProfileTool`, `write`, not read-only and not idempotent, since a second call replaces the profile under a new decision): its input is the root, `RecordProfileInput`. It holds `answers`, nested as the product record nests the fields, and the optional `decision`, a `record/common` `decision`. Each answer holds `value`, typed by `$ref` to that field's schema in `record/product`, or `accepted_default`, which can only be `true`. So the input holds no free text (FR-082). The recording, not the contract, refuses a field that holds both or neither, and an answer to a field that doesn't apply. The input model's `x-tool-result` carries an example refusal, which the tool's bundled output schema publishes as its `examples`: an `error` result whose first finding is the skipped option and whose second is the missing answer. The payload, `RecordedProfile`, holds the `decision` written and `asked`, each field written with its `asked` entry, keyed by `ProfileField`.
        - `project.check_profile` (`projectCheckProfileTool`, `read`, read-only and idempotent): its input, `ProjectCheckProfileInput`, is `NoArguments`, and the project is the call context's. The payload, `ProfileCheck`, holds `verdict` and `findings`, `common/finding`'s `Finding` items in spec 008's order. An `if`, `then` and `else` make the verdict `fail` when a finding has severity `error` and `pass` otherwise. The envelope's verdict is this verdict, on an `ok` result (spec 008, FR-034). The input model's `x-tool-result` holds that rule, so the tool's bundled output schema refuses an `ok` result without an envelope `verdict`, or with an envelope `verdict` that differs from the payload's. An `ok` result cut to the chain's fallback keeps its verdict and leaves the payload out, so the rule needs the payload only to compare. A refused or error result is untouched.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `project/profile.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Project.Profile;

const projectQuestionsTool: Tool.Descriptor.ToolDescriptor = #{
  name: "project.questions",
  title: "List the project-start questions",
  description: "Returns the project-start questions in order: each one's number and wording, the profile fields its answer fills with each field's default, and whether the question and each field apply to the project's product and parts, with the reason when one doesn't. Needs a project with a product record. Changes nothing.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

const projectRecordProfileTool: Tool.Descriptor.ToolDescriptor = #{
  name: "project.record_profile",
  title: "Record the project profile",
  description: "Writes the answers to the project-start questions into design/product.yaml, as flow.profile and storage.sealed_binaries, and an accepted design decision that lists each answer and who gave it, both in one transaction. Every field that applies needs an answer or an accepted default, never both. Without decision, takes the next free DR-###. A second recording replaces the profile under its new decision. Refuses, and writes nothing, for an answer to a field that doesn't apply, a field neither answered nor accepted or both, a decision id that is taken, a product.yaml that changed meanwhile, and one whose edit would drop a comment.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: #{
    read_only: false,
    destructive: false,
    idempotent: false,
    open_world: false,
  },
};

const projectCheckProfileTool: Tool.Descriptor.ToolDescriptor = #{
  name: "project.check_profile",
  title: "Check the project profile",
  description: "Checks the project's recorded profile: that it exists, cites an approving decision, records how each field that applies was settled and keeps each accepted default, and doesn't conflict with the parts, requirements, interfaces, FEA cases or policy. Returns the findings, with the verdict fail when one is an error and pass otherwise. Needs a project with a product record. Changes nothing.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

/** Provisional: the arguments of project.record_profile (spec 005, FR-002 to FR-007, FR-077, FR-082 and FR-087). answers holds, for each field that applies, the value the user gave or accepted_default true; a field the call leaves out is neither. Each value takes its field's own product contract, an enum, a boolean or a number, so the input holds no free text. decision is the new decision's id; without it the transaction takes the next free DR-###. A refusal is an error whose first finding is the skipped option, an answer to a field that doesn't apply (profile.option_skipped, FR-004), then one finding per field neither answered nor accepted (profile.answer_missing) or both (profile.answer_conflict), each at the field's pointer; nothing is written. Its x-tool-result holds an example refusal, which the tool's bundled output schema carries. The payload is RecordedProfile. The $defs hold the payloads of the three profile tools and the arguments of the two that take none */
@summary("benchhand project.record_profile arguments and spec 005's profile tool payloads, provisional")
@id("https://benchhand.dev/contracts/project/profile.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension(
  "x-tool-result",
  #{
    examples: #[
      #{
        status: "error",
        warm: true,
        warm_reason: "no provider ran",
        findings: #[
          #{
            code: "profile.option_skipped",
            severity: "error",
            path: "design/product.yaml",
            pointer: "/flow/profile/processes/fdm/overhang_deg",
            message: "question 5 doesn't apply to this product, so /flow/profile/processes/fdm/overhang_deg is skipped",
          },
          #{
            code: "profile.answer_missing",
            severity: "error",
            path: "design/product.yaml",
            pointer: "/flow/profile/critique",
            message: "question 3: /flow/profile/critique is neither answered nor accepted as its default",
          }
        ],
        next_actions: #[],
      }
    ],
  }
)
@extension("x-tool", projectRecordProfileTool)
@extension("x-tool-payload", RecordedProfile)
model RecordProfileInput {
  answers: ProfileAnswers;

  /** The new decision's id, which must not exist yet. Absent takes the next free DR-### */
  decision?: Records.Common.decision;
}

/** The answers, by the profile field each fills, nested as the product record nests them: flow.profile's fields at the top, processes.fdm's below processes, and storage.sealed_binaries below storage */
model ProfileAnswers {
  fea?: ProfileFeaAnswer;
  stack_up?: ProfileStackUpAnswer;
  critique?: ProfileCritiqueAnswer;
  processes?: ProfileProcessAnswers;
  storage?: ProfileStorageAnswers;
}

/** The answers that fill flow.profile.processes */
model ProfileProcessAnswers {
  fdm?: ProfileFdmAnswers;
}

/** The answers that fill flow.profile.processes.fdm, which apply only when the product plans an FDM process; the print-in-place clearances only while print_in_place is true */
model ProfileFdmAnswers {
  orientation?: ProfileOrientationAnswer;
  supports?: ProfileSupportsAnswer;
  overhang_deg?: ProfileOverhangAnswer;
  bridge_mm?: ProfileLimitAnswer;
  min_wall_mm?: ProfileLimitAnswer;
  min_feature_mm?: ProfileLimitAnswer;
  warp?: ProfileWarpAnswer;
  cosmetic_faces?: ProfileBooleanAnswer;
  print_in_place?: ProfileBooleanAnswer;
  pip_clearance_mm?: ProfileClearanceAnswers;
}

/** The answers that fill flow.profile.processes.fdm.pip_clearance_mm */
model ProfileClearanceAnswers {
  xy?: ProfileClearanceAnswer;
  z?: ProfileClearanceAnswer;
}

/** The answers that fill the product's storage */
model ProfileStorageAnswers {
  sealed_binaries?: ProfileSealedBinariesAnswer;
}

/** How one field is settled: value, the answer the user gave, or accepted_default true, the user accepting the field's default. The recording refuses a field that holds both or neither */
model ProfileAnswer<T> {
  /** The user's answer, in the field's product contract */
  value?: T;

  /** The user accepts the field's default; only ever true */
  accepted_default?: true;
}

model ProfileFeaAnswer is ProfileAnswer<Records.Product.fea>;
model ProfileStackUpAnswer
  is ProfileAnswer<Records.Product.ProductProductProfileStackUp>;
model ProfileCritiqueAnswer
  is ProfileAnswer<Records.Product.ProductProductProfileCritique>;
model ProfileOrientationAnswer
  is ProfileAnswer<Records.Product.ProductFdmProfileOrientation>;
model ProfileSupportsAnswer
  is ProfileAnswer<Records.Product.ProductFdmProfileSupports>;
model ProfileOverhangAnswer
  is ProfileAnswer<Records.Product.ProductFdmProfileOverhangDeg>;
model ProfileLimitAnswer is ProfileAnswer<Records.Product.product_limit>;
model ProfileWarpAnswer is ProfileAnswer<Records.Product.ProductFdmProfileWarp>;
model ProfileBooleanAnswer is ProfileAnswer<boolean>;
model ProfileClearanceAnswer is ProfileAnswer<Records.Product.clearance>;
model ProfileSealedBinariesAnswer
  is ProfileAnswer<Records.Product.ProductSealedBinaries>;

/** A profile field, by its key in flow.profile.asked: its path below flow.profile, and storage/sealed_binaries for the storage answer */
union ProfileField {
  "fea",
  "stack_up",
  "critique",
  "processes/fdm/supports",
  "processes/fdm/overhang_deg",
  "processes/fdm/bridge_mm",
  "processes/fdm/min_wall_mm",
  "processes/fdm/min_feature_mm",
  "processes/fdm/warp",
  "processes/fdm/orientation",
  "processes/fdm/cosmetic_faces",
  "processes/fdm/print_in_place",
  "processes/fdm/pip_clearance_mm/xy",
  "processes/fdm/pip_clearance_mm/z",
  "storage/sealed_binaries",
}

/** How a field was settled, as flow.profile.asked records it: user answered, or asked-accepted-default accepted the default */
union ProfileAsked {
  "user",
  "asked-accepted-default",
}

/** Each field the recording wrote, by its key in flow.profile.asked, with its asked entry */
@extension("propertyNames", ProfileField)
model ProfileAskedEntries is Record<ProfileAsked>;

/** The payload of project.record_profile: the decision written, and each field written with its asked entry, as flow.profile.asked now holds them */
model RecordedProfile {
  decision: Records.Common.decision;
  asked: ProfileAskedEntries;
}

/** Why a question or a field doesn't apply: fdm_not_planned, the product plans no FDM process at intent, as a part's process or on a part's route; print_in_place_not_offered, the profile doesn't offer print-in-place, so its clearances don't apply */
union ProfileNotApplicable {
  "fdm_not_planned",
  "print_in_place_not_offered",
}

/** The arguments of project.questions, which takes none. The payload is ProfileQuestions */
@extension("x-tool", projectQuestionsTool)
@extension("x-tool-payload", ProfileQuestions)
model ProjectQuestionsInput is Tool.Descriptor.NoArguments;

/** The payload of project.questions: every project-start question, in order (spec 005, FR-001, FR-004, FR-077) */
model ProfileQuestions {
  questions: ProfileQuestion[];
}

/** One project-start question: its number, its wording, the fields its answer fills and whether it applies to the project, with the reason when it doesn't. A question that fills no product field, such as the printer question, has no fields */
@extension("if", #{ properties: #{ applies: #{ `const`: false } } })
@extension("then", #{ required: #["reason"] })
@extension("else", #{ not: #{ required: #["reason"] } })
model ProfileQuestion {
  @minValue(1)
  number: integer;

  @minLength(1)
  wording: string;

  applies: boolean;
  reason?: ProfileNotApplicable;
  fields: ProfileQuestionField[];
}

/** One field a question's answer fills: its key, the default the product contract gives it, and whether it applies, with the reason when it doesn't. A field of a question that doesn't apply doesn't apply either */
@extension("if", #{ properties: #{ applies: #{ `const`: false } } })
@extension("then", #{ required: #["reason"] })
@extension("else", #{ not: #{ required: #["reason"] } })
model ProfileQuestionField {
  field: ProfileField;

  /** The field's default, from the product contract */
  default: unknown;

  applies: boolean;
  reason?: ProfileNotApplicable;
}

/** The arguments of project.check_profile, which takes none: the project is the call context's. The payload is ProfileCheck. Its x-tool-result rule holds an ok result to an envelope verdict, equal to the payload's verdict when the payload is there, and to its payload, unless the result is the chain's fallback for a result over its bound: that keeps the verdict and leaves the payload out, and carries truncated and the fallback's synthetic chain.result.over_bound finding */
@extension(
  "x-tool-result",
  #{
    `if`: #{ properties: #{ status: #{ `const`: "ok" } } },
    then: #{
      required: #["verdict"],
      anyOf: #[
        #{ required: #["payload"] },
        #{
          required: #["truncated", "findings"],
          properties: #{
            findings: #{
              contains: #{
                required: #["code", "synthetic"],
                properties: #{
                  code: #{ `const`: "chain.result.over_bound" },
                  synthetic: #{ `const`: true },
                },
              },
            },
          },
        }
      ],
      allOf: #[
        #{
          `if`: #{
            required: #["payload"],
            properties: #{
              payload: #{ properties: #{ verdict: #{ `const`: "fail" } } },
            },
          },
          then: #{ properties: #{ verdict: #{ `const`: "fail" } } },
        },
        #{
          `if`: #{
            required: #["payload"],
            properties: #{
              payload: #{ properties: #{ verdict: #{ `const`: "pass" } } },
            },
          },
          then: #{ properties: #{ verdict: #{ `const`: "pass" } } },
        }
      ],
    },
  }
)
@extension("x-tool", projectCheckProfileTool)
@extension("x-tool-payload", ProfileCheck)
model ProjectCheckProfileInput is Tool.Descriptor.NoArguments;

/** The payload of project.check_profile (spec 005, FR-008, FR-009, FR-077): the profile findings, in spec 008's finding order. verdict is fail when a finding has severity error and pass otherwise; the result is ok, and the envelope's verdict is this verdict (spec 008, FR-034) */
@extension(
  "if",
  #{
    properties: #{
      findings: #{
        contains: #{ properties: #{ severity: #{ `const`: "error" } } },
      },
    },
  }
)
@extension("then", #{ properties: #{ verdict: #{ `const`: "fail" } } })
@extension("else", #{ properties: #{ verdict: #{ `const`: "pass" } } })
model ProfileCheck {
  verdict: ProfileVerdict;

  /** In spec 008's order */
  findings: global.Common.Finding.Finding[];
}

union ProfileVerdict {
  "pass",
  "fail",
}

@@example(
  RecordProfileInput,
  #{
    answers: #{
      fea: #{ value: #{ enabled: false } },
      stack_up: #{ accepted_default: true },
      critique: #{ value: Records.Product.ProductProductProfileCritique.light },
      storage: #{
        sealed_binaries: #{ value: Records.Product.ProductSealedBinaries.lfs },
      },
    },
  }
);
@@example(
  RecordProfileInput,
  #{
    answers: #{
      fea: #{ accepted_default: true },
      stack_up: #{ accepted_default: true },
      critique: #{ accepted_default: true },
      processes: #{
        fdm: #{
          orientation: #{
            value: Records.Product.ProductFdmProfileOrientation.propose,
          },
          supports: #{ value: Records.Product.ProductFdmProfileSupports.free },
          overhang_deg: #{ value: 45 },
          bridge_mm: #{ value: 10 },
          min_wall_mm: #{ value: 1.2 },
          min_feature_mm: #{ accepted_default: true },
          warp: #{ accepted_default: true },
          cosmetic_faces: #{ value: true },
          print_in_place: #{ value: true },
          pip_clearance_mm: #{
            xy: #{ value: 0.3 },
            z: #{ accepted_default: true },
          },
        },
      },
      storage: #{ sealed_binaries: #{ accepted_default: true } },
    },
    decision: "DR-007",
  }
);
@@example(
  RecordedProfile,
  #{
    decision: "DR-004",
    asked: #{
      fea: "user",
      stack_up: "asked-accepted-default",
      critique: "user",
      `storage/sealed_binaries`: "user",
    },
  }
);
@@example(ProjectQuestionsInput, #{});
@@example(
  ProfileQuestions,
  #{
    questions: #[
      #{
        number: 1,
        wording: "Must any part carry a load where breaking or bending would matter? Should I simulate it?",
        applies: true,
        fields: #[
          #{
            field: "fea",
            default: #{ enabled: true, mode: "accurate" },
            applies: true,
          }
        ],
      },
      #{
        number: 2,
        wording: "Which fits must not jam or rattle with real, imperfect parts: only the critical ones, all of them, or none?",
        applies: true,
        fields: #[#{ field: "stack_up", default: "auto", applies: true }],
      },
      #{
        number: 3,
        wording: "How much review before release: full, a quick re-check of retainers, mounts and walls, or none?",
        applies: true,
        fields: #[#{ field: "critique", default: "full", applies: true }],
      },
      #{
        number: 4,
        wording: "Which printer, nozzle and filament? What is the bed size?",
        applies: false,
        reason: "fdm_not_planned",
        fields: #[],
      },
      #{
        number: 5,
        wording: "Are supports allowed, or must parts print support-free? Do you know your overhang, bridge, thinnest-wall and smallest-feature limits?",
        applies: false,
        reason: "fdm_not_planned",
        fields: #[
          #{
            field: "processes/fdm/supports",
            default: "allowed",
            applies: false,
            reason: "fdm_not_planned",
          },
          #{
            field: "processes/fdm/overhang_deg",
            default: "calibrated",
            applies: false,
            reason: "fdm_not_planned",
          },
          #{
            field: "processes/fdm/bridge_mm",
            default: "calibrated",
            applies: false,
            reason: "fdm_not_planned",
          },
          #{
            field: "processes/fdm/min_wall_mm",
            default: "calibrated",
            applies: false,
            reason: "fdm_not_planned",
          },
          #{
            field: "processes/fdm/min_feature_mm",
            default: "calibrated",
            applies: false,
            reason: "fdm_not_planned",
          },
          #{
            field: "processes/fdm/warp",
            default: "calibrated",
            applies: false,
            reason: "fdm_not_planned",
          }
        ],
      },
      #{
        number: 6,
        wording: "Will you pick the print orientation, or should I propose options? Which faces must stay clean?",
        applies: false,
        reason: "fdm_not_planned",
        fields: #[
          #{
            field: "processes/fdm/orientation",
            default: "user",
            applies: false,
            reason: "fdm_not_planned",
          },
          #{
            field: "processes/fdm/cosmetic_faces",
            default: false,
            applies: false,
            reason: "fdm_not_planned",
          }
        ],
      },
      #{
        number: 7,
        wording: "Would you like hinges or joints printed already assembled where that fits?",
        applies: false,
        reason: "fdm_not_planned",
        fields: #[
          #{
            field: "processes/fdm/print_in_place",
            default: false,
            applies: false,
            reason: "fdm_not_planned",
          },
          #{
            field: "processes/fdm/pip_clearance_mm/xy",
            default: "calibrated",
            applies: false,
            reason: "fdm_not_planned",
          },
          #{
            field: "processes/fdm/pip_clearance_mm/z",
            default: "calibrated",
            applies: false,
            reason: "fdm_not_planned",
          }
        ],
      },
      #{
        number: 8,
        wording: "How should sealed generated binaries (STEP, GLB, renders) be tracked: out of git, in Git LFS, or in plain git?",
        applies: true,
        fields: #[
          #{
            field: "storage/sealed_binaries",
            default: "ignored",
            applies: true,
          }
        ],
      }
    ],
  }
);
@@example(
  ProfileQuestions,
  #{
    questions: #[
      #{
        number: 1,
        wording: "Must any part carry a load where breaking or bending would matter? Should I simulate it?",
        applies: true,
        fields: #[
          #{
            field: "fea",
            default: #{ enabled: true, mode: "accurate" },
            applies: true,
          }
        ],
      },
      #{
        number: 2,
        wording: "Which fits must not jam or rattle with real, imperfect parts: only the critical ones, all of them, or none?",
        applies: true,
        fields: #[#{ field: "stack_up", default: "auto", applies: true }],
      },
      #{
        number: 3,
        wording: "How much review before release: full, a quick re-check of retainers, mounts and walls, or none?",
        applies: true,
        fields: #[#{ field: "critique", default: "full", applies: true }],
      },
      #{
        number: 4,
        wording: "Which printer, nozzle and filament? What is the bed size?",
        applies: true,
        fields: #[],
      },
      #{
        number: 5,
        wording: "Are supports allowed, or must parts print support-free? Do you know your overhang, bridge, thinnest-wall and smallest-feature limits?",
        applies: true,
        fields: #[
          #{
            field: "processes/fdm/supports",
            default: "allowed",
            applies: true,
          },
          #{
            field: "processes/fdm/overhang_deg",
            default: "calibrated",
            applies: true,
          },
          #{
            field: "processes/fdm/bridge_mm",
            default: "calibrated",
            applies: true,
          },
          #{
            field: "processes/fdm/min_wall_mm",
            default: "calibrated",
            applies: true,
          },
          #{
            field: "processes/fdm/min_feature_mm",
            default: "calibrated",
            applies: true,
          },
          #{ field: "processes/fdm/warp", default: "calibrated", applies: true }
        ],
      },
      #{
        number: 6,
        wording: "Will you pick the print orientation, or should I propose options? Which faces must stay clean?",
        applies: true,
        fields: #[
          #{
            field: "processes/fdm/orientation",
            default: "user",
            applies: true,
          },
          #{
            field: "processes/fdm/cosmetic_faces",
            default: false,
            applies: true,
          }
        ],
      },
      #{
        number: 7,
        wording: "Would you like hinges or joints printed already assembled where that fits?",
        applies: true,
        fields: #[
          #{
            field: "processes/fdm/print_in_place",
            default: false,
            applies: true,
          },
          #{
            field: "processes/fdm/pip_clearance_mm/xy",
            default: "calibrated",
            applies: false,
            reason: "print_in_place_not_offered",
          },
          #{
            field: "processes/fdm/pip_clearance_mm/z",
            default: "calibrated",
            applies: false,
            reason: "print_in_place_not_offered",
          }
        ],
      },
      #{
        number: 8,
        wording: "How should sealed generated binaries (STEP, GLB, renders) be tracked: out of git, in Git LFS, or in plain git?",
        applies: true,
        fields: #[
          #{
            field: "storage/sealed_binaries",
            default: "ignored",
            applies: true,
          }
        ],
      }
    ],
  }
);
@@example(ProjectCheckProfileInput, #{});
@@example(ProfileCheck, #{ verdict: "pass", findings: #[] });
@@example(
  ProfileCheck,
  #{
    verdict: "fail",
    findings: #[
      #{
        code: "profile.not_asked",
        severity: "error",
        path: "design/product.yaml",
        pointer: "/flow/profile/asked/critique",
        message: "/flow/profile/critique has no flow.profile.asked entry: its question was never asked",
      }
    ],
  }
);
@@example(
  ProfileCheck,
  #{
    verdict: "pass",
    findings: #[
      #{
        code: "profile.storage_superseded",
        severity: "warning",
        path: "design/product.yaml",
        pointer: "/storage/results_in_git",
        message: "the product holds storage.results_in_git and no storage.sealed_binaries: spec 003's storage.sealed_binaries supersedes the yes or no, so absent it reads as ignored",
        action: "Answer the storage question again, which records storage.sealed_binaries.",
      }
    ],
  }
);
