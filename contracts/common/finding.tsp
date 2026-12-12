// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/common/finding/")
namespace Common.Finding;

/** One problem a service reports, such as a record validation finding. code is stable and names the rule; message is for people and may change. error blocks; warning and info never do. A finding names at most one of a project file (path) and a tool argument (argument), and one that names neither names its subject */
@summary("benchhand finding")
@id("https://benchhand.github.io/benchhand/contracts/common/finding.schema.json")
@extension("x-version", "1.3.0")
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

/** A finding's stable code, which names its rule: lowercase words joined by dots, such as record.version_unsupported */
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
    code: "record.version_unsupported",
    severity: "error",
    path: "design/product.yaml",
    pointer: "/record_version",
    message: "record_version 2 is not supported; this release reads record_version 3",
    action: "Use the benchhand release that wrote this record; nothing was changed.",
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
      schema_path: "https://benchhand.github.io/benchhand/contracts/record/common.schema.json#/$defs/pn/pattern",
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
