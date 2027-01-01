// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}common/finding/")
@extension(
  "x-history",
  #[
    #{
      version: "2.0.2",
      note: """
        `common/finding.schema.json` 2.0.2 adds an example, the reviewer's finding that the critique guide shows, which that guide now serves from the contract instead of a hand-written copy (bead `bhn-kycoq`). No shape changes. Migration note: none.
        """,
    },
    #{
      version: "2.0.1",
      note: """
        `common/finding.schema.json` 2.0.1 names no finding code that M5.7 slice f3 deleted (bead `bhn-am9yq`; PR #1672 review r1, r2). The description of `FindingCode` and the first `@@example` cited `record.version_unsupported`, which went with the record store. Both cite `record.schema` now, and the example is the finding that loading a part's `part.toml` gives for a `supply` that the contract doesn't allow, at its pointer, line and column, in place of a record whose `record_version` wasn't supported. No accepted instance changes and no field or constraint changes. Migration note: none.
        """,
    },
    #{
      version: "2.0.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `common/finding.schema.json` moves from 1.3.0 to 2.0.0.
        """,
    },
    #{
      version: "1.3.0",
      note: """
        `common/finding.schema.json` 1.3.0 lets a finding about a file outside the project carry its line, so a finding about the user's `benchhand.toml` can point at a line (spec 009 FR-063). `line` leaves `dependentRequired`. A `dependentSchemas` entry asks a finding with `line` for `path` or `host_path` instead. `column` still needs `line`, and `pointer` still needs `path`, so a finding with `host_path` carries no pointer. The generated Python model and the TypeScript types leave out `dependentRequired` and `dependentSchemas`. `benchhand_contracts.Finding` and the Ajv validator check the published schema, so both refuse what it refuses. Every 1.2.1 finding with `line` has `path`, which meets the first branch. The breaking-change check against `main` reports no breaking change, and the minor version goes up. Migration note: a finding about a host file may now carry `line` and `column`. A consumer that read the line of a host file from `message` can read the field instead. The `host_path` description also no longer says "with ~ for the home folder": the path is shown as read, with no `~` rewriting (owner item 62). This is a description change, so it needs no further bump.
        """,
    },
    #{
      version: "1.2.1",
      note: """
        The record folder rename from `hw/` to `design/` (spec 003, FR-001) changed the descriptions, summaries and `@@example` values that named `hw/`, in every other contract that did. Each of these files raised its patch version once: `common/finding`, `env/setup`, `envelope/envelope`, `flow/activation`, `flow/migration`, `flow/view`, `provider/protocol`, `tool/audit`, `tool/provenance`, and under `record/` the `assembly`, `bom-row`, `bundle-manifest`, `decision`, `drawing`, `evidence-assessment`, `interfaces`, `manufacturing-capabilities`, `manufacturing-check-result`, `manufacturing-evidence`, `manufacturing-findings`, `manufacturing-guideline`, `manufacturing-materials`, `manufacturing-selection`, `part`, `policy`, `product`, `requirements`, `trial` and `verification-row` contracts. No accepted instance changed. The generated Python models take their class names from the summaries, so `BenchhandProductRecordHwProductYaml` is now `BenchhandProductRecordDesignProductYaml`, and the same holds for every record document model. An example that shows a prototype value keeps `hw/`. These are a sealed bundle or a producer bundle in a prototype project (`decision`, `evidence-assessment` and `manufacturing-findings`), and the descriptions that name a legacy `hw/` path (`bundle-manifest`, `manufacturing-findings` and `trial`). A sealed path in a description moved to `.benchhand/sealed/` (`evidence-assessment`, `manufacturing-check-result` and `envelope`). Migration note: none for instances. Code that imports a generated record model by its class name takes the new name.
        """,
    },
    #{
      version: "1.2.0",
      note: """
        `common/finding.schema.json` 1.2.0 adds two optional properties, `measured` and `limit`, for a finding about a measured quantity (spec 008, FR-012). Each refers to spec 005's `Common.Quantity.quantity`: a value or a closed interval in a unit of the fixed list. A finding that carries them still names the value and the limit in its `message`. The breaking-change check against `main` reports no breaking change, and the minor version goes up. Migration note: none for producers; consumers accept the two optional fields.\n
        The 1.1.2 schema closes the finding object, so no finding valid under 1.1.2 holds either property. Every finding valid under 1.1.2 stays valid. The published 1.1.0 examples also still validate. That doesn't hold for every finding 1.1.0 accepted: 1.1.1 refuses a `path` such as `C:/hw/x.yaml`, and 1.2.0 still does.\n
        Superseded by security cut S26 (bead bhn-5wqf.26): the legacy flow settler is deleted, and with it the two info codes below. No schema changes, since `FindingCode` is an open pattern.\n
        History: Security cut S13 adds two info codes, `flow.legacy_settled.set_aside` and `flow.legacy_settled.kept_save`, for the one-time notices of a legacy flow settle. `FindingCode` is an open pattern and the flow engine's catalogue of codes is `flow/findings.py`, so both codes fit `common/finding.schema.json` 1.2.1 unchanged, and no version moves.
        """,
    },
    #{
      version: "1.1.2",
      note: """
        `common/finding.schema.json` 1.1.2 moves the rule of `Finding.code` into the named scalar `FindingCode`, which `tool/audit` reuses for `reason_code` and `finding_codes` (spec 011). The pattern is unchanged, so the schema accepts the same findings, and the patch version goes up. Migration note: none.
        """,
    },
    #{
      version: "1.1.1",
      note: """
        `common/finding.schema.json` 1.1.1 refuses a `ProjectPath` that starts with a drive letter, such as `C:/hw/x.yaml` or `c:x.yaml`. Nothing else changed: the `not` that refused a `..` segment now also refuses `^[A-Za-z]:`. `Finding.path` and the provenance stamp's `inputs[].path` both refer to the scalar, so both refuse a drive path. A colon later in the path, as in `hw/C:/x.yaml`, stays valid. The change refuses instances that 1.1.0 and its Ajv validator accepted. Before the first release a narrowing keeps its major version (see [Version bumps](../../../versioning.md#version-bumps)), and no release tag is reachable, so the breaking-change check skips. Spec 008 asks for a bump on every change, so the patch version goes up. Migration note: none. FR-044 never allowed a drive path, because such a path isn't relative to the project root. The containment walk already refuses one at run time, so no conforming producer wrote one. A refusal finding emitted under 1.1.0 could still carry the refused drive path in `Finding.path`, so it fails revalidation under 1.1.1: a retained finding omits `path` and uses `subject` instead.
        """,
    },
    #{
      version: "1.1.0",
      note: """
        `common/finding.schema.json` 1.1.0 lets a finding name a tool argument, or only its subject, instead of a project file (spec 008, FR-007, FR-043, FR-044, FR-047). The path rule moves into the `ProjectPath` definition, and `path` refers to it and leaves `required`. New optional properties are:\n
        - `argument`, a `FindingArgument` with the argument's `pointer` and the failing rule's `schema_path`;
        - `line` and `column`, each 1-based;
        - `host_path`, for a file outside the project;
        - `synthetic` and `after_cut`, each only ever `true`.\n
        A `not` refuses a finding with both `path` and `argument`, or with both `path` and `host_path`. An `if` and `then` ask a finding with neither `path` nor `argument` for its `subject`. `dependentRequired` ties `pointer` and `line` to `path`, and `column` to `line`.\n
        The breaking-change check against `main` reports `ref-changed` on `path`, `constraint-added` for `not` and `if`, `schema-constrained` for `then`, and `required-added` for each `dependentRequired` entry. The change still widens the schema. Every 1.0.0 finding has a `path` that meets the same rule as before, so the `if` doesn't apply to it. It can't hold `argument` or `host_path`, because 1.0.0 objects are closed, so the `not` never matches it. Its `pointer` always comes with `path`. With no release tag reachable the check skips, so the widening is argued here and raises the minor version. Producers need no change. Consumers must accept a finding without `path`.
        """,
    }
  ]
)
namespace Common.Finding;

/** One problem a service reports, such as a record validation finding. code is stable and names the rule; message is for people and may change. error blocks; warning and info never do. A finding names at most one of a project file (path) and a tool argument (argument), and one that names neither names its subject */
@summary("benchhand finding")
@id("${ID_PREFIX}common/finding.schema.json")
@extension("x-version", "2.0.2")
@extension(
  "if",
  #{
    not: #{ anyOf: #[#{ required: #["path"] }, #{ required: #["argument"] }] },
  }
)
@extension("then", #{ required: #["subject"] })
@extension(
  "not",
  #{
    anyOf: #[
      #{ required: #["path", "argument"] },
      #{ required: #["path", "host_path"] }
    ],
  }
)
@extension("dependentRequired", #{ pointer: #["path"], column: #["line"] })
@extension(
  "dependentSchemas",
  #{
    line: #{
      anyOf: #[#{ required: #["path"] }, #{ required: #["host_path"] }],
    },
  }
)
model Finding {
  code: FindingCode;
  severity: "error" | "warning" | "info";

  /** The project file the finding is about */
  path?: ProjectPath;

  /** The tool argument the finding is about */
  argument?: FindingArgument;

  /** A JSON Pointer (RFC 6901) into the document at path; for a CSV file /<row index>/<column> */
  @pattern("^(/([^~/]|~[01])*)*$")
  pointer?: string;

  /** The 1-based line in the file at path or at host_path */
  @minValue(1)
  line?: integer;

  /** The 1-based column on line */
  @minValue(1)
  column?: integer;

  /** A file outside the project, such as one in the user's configuration or a provider's package, shown as read; never with path */
  @minLength(1)
  host_path?: string;

  @minLength(1)
  message: string;

  /** What fixes it */
  @minLength(1)
  action?: string;

  /** What the finding is about, for grouping: a part number, a document id, or the machine or tool a host diagnostic is about */
  @minLength(1)
  subject?: string;

  /** The measured value of a finding about a measured quantity; the message still names it */
  measured?: Common.Quantity.quantity;

  /** The limit the measured value was judged against; the message still names it */
  limit?: Common.Quantity.quantity;

  /** The finding stands in for saved items that a part of a cut result doesn't show; only ever true */
  synthetic?: true;

  /** A step of the tool-call chain added the finding after the result was cut, so the saved result doesn't hold it; only ever true */
  after_cut?: true;
}

/** A finding's stable code, which names its rule: lowercase words joined by dots, such as record.schema */
@pattern("^[a-z][a-z0-9]*(\\.[a-z0-9_]+)+$")
scalar FindingCode extends string;

/** A file path relative to the project root, with / separators, no .. segment and no drive letter */
@minLength(1)
@pattern("^[^/\\\\][^\\\\]*$")
@extension("not", #{ pattern: "(^|/)\\.\\.(/|$)|^[A-Za-z]:" })
scalar ProjectPath extends string;

/** The tool argument a finding is about */
model FindingArgument {
  /** A JSON Pointer (RFC 6901) to the argument in the call's arguments; "" is the whole arguments object */
  @pattern("^(/([^~/]|~[01])*)*$")
  pointer: string;

  /** Where the failing rule is: the $id of the schema that holds it, a #, and a JSON Pointer */
  @minLength(1)
  schema_path: string;
}

@@example(
  Finding,
  #{
    code: "record.schema",
    severity: "error",
    path: "parts/LMP-0004/part.toml",
    pointer: "/supply",
    line: 2,
    column: 1,
    message: "/supply: the value doesn't match the field's rule: \"made\" (project/part.schema.json#/$defs/PartSupply/enum)",
  }
);
@@example(
  Finding,
  #{
    code: "bom.unknown_part",
    severity: "error",
    path: "design/bom.csv",
    pointer: "/3/PN",
    message: "BOM PN LMP-0099 has no design/parts/LMP-0099/part.yaml and is not an assembly",
    subject: "LMP-0099",
  }
);
@@example(
  Finding,
  #{
    code: "chain.validation.argument_invalid",
    severity: "error",
    argument: #{
      pointer: "/PN",
      schema_path: "${ID_PREFIX}record/common.schema.json#/$defs/pn/pattern",
    },
    message: "argument PN 'lmp-1' does not match the part number pattern",
    action: "Pass a part number such as LMP-0001.",
  }
);
@@example(
  Finding,
  #{
    code: "config.unreadable",
    severity: "warning",
    host_path: "~/.config/benchhand/user.toml",
    message: "user.toml can't be read: permission denied",
    action: "Give your user read access to ~/.config/benchhand/user.toml.",
    subject: "user.toml",
  }
);
@@example(
  Finding,
  #{
    code: "settings.invalid_value",
    severity: "error",
    host_path: "~/.config/benchhand/benchhand.toml",
    line: 2,
    column: 1,
    message: "~/.config/benchhand/benchhand.toml line 2: jobs.result_max_bytes must be an integer",
    subject: "benchhand.toml",
  }
);
@@example(
  Finding,
  #{
    code: "record.unreadable",
    severity: "error",
    path: "design/parts/LMP-0001/part.yaml",
    line: 4,
    column: 7,
    message: "design/parts/LMP-0001/part.yaml line 4 column 7: expected a value after ':'",
    subject: "LMP-0001",
  }
);
@@example(
  Finding,
  #{
    code: "manufacturing.wall_too_thin",
    severity: "error",
    path: "design/parts/LMP-0001/part.yaml",
    message: "LMP-0001 wall thickness 0.8 mm is below the 1.2 mm minimum",
    subject: "LMP-0001",
    measured: #{ value: 0.8, units: "mm" },
    limit: #{ value: 1.2, units: "mm" },
  }
);
@@example(
  Finding,
  #{
    code: "part.wall_below_minimum",
    severity: "error",
    message: "LMP-0001 wall thickness 0.8 mm is below the 1.2 mm minimum",
    subject: "LMP-0001",
    measured: #{ value: 0.8, units: "mm" },
    limit: #{ value: 1.2, units: "mm" },
  }
);
