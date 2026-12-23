// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A tool's descriptor (spec 011, research R2). The spec that owns a tool declares its descriptor as a
// `const` typed by ToolDescriptor, in the file of the tool's input and payload models, so the compiler checks
// it: an unknown union member fails as `unassignable`, an extra property as `unexpected-property`. Two
// extensions on the tool's input model point at it:
// - `@extension("x-tool", <descriptor const>)`: the descriptor, which the emitter writes into the input
//   model's schema as an object. The input model itself is the input contract and validates the whole
//   arguments object; a tool without arguments uses NoArguments.
// - `@extension("x-tool-payload", <payload model>)`: the payload contract, which the emitter writes as a
//   $ref to the payload model. It narrows the envelope's payload; a tool with no payload of its own names
//   NoPayload.
// - optionally `@extension("x-tool-result", #{ ... })`: a schema the tool's whole result must also match, and
//   examples of that result, which the tool's bundled output schema adds beside the shared envelope's rules.
// The normaliser lifts them out of the published schemas into the generated tool registry (tool/registry).
// The rules that tie fields to each other, such as a read tool's class and hints, are the descriptor
// check's (benchhand_core.middleware.descriptors), which names the tool in its finding.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/tool/descriptor/")
namespace Tool.Descriptor;

/** Provisional: what a benchhand tool declares about itself. Every MCP tool and every admin command has exactly one. The descriptor sits on the tool's input model as the x-tool extension, beside x-tool-payload, which names the payload contract; the generator lifts both into the tool registry. annotations are the MCP hints, and must agree with access: a read tool is read-only, not destructive and idempotent, and a write tool is not read-only */
@summary("benchhand tool descriptor, provisional")
@id("https://benchhand.dev/contracts/tool/descriptor.schema.json")
@extension("x-version", "0.4.0")
@extension("x-status", "provisional")
model ToolDescriptor {
  name: ToolName;

  /** A short human title */
  @minLength(1)
  title: string;

  /** What the tool does and its preconditions. It never says when to use the tool, which is the guide's job */
  @minLength(1)
  description: string;

  access: Access;
  stage_gate_class: StageGateClass;
  execution_mode: ExecutionMode;

  /** The input field that carries the idempotency key. The field must exist in the input contract */
  @minLength(1)
  idempotency_key?: string;

  /** The design-plan phase that delivers the tool */
  @minValue(0)
  @maxValue(7)
  phase: integer;

  /** The feature flag that gates the tool. It must name a flag in packages/benchhand/src/benchhand/flags.yaml, whose keys are lowercase words joined by hyphens, such as record-migration */
  @pattern("^[a-z][a-z0-9-]*$")
  flag?: string;

  /** The command line of an admin tool whose form is not `benchhand` and the words of its name, such as `benchhand <provider> <admin-cmd>` for provider.cli_admin. A word in angle brackets is one the user fills in. The refusal of the admin tool on another surface names it */
  @pattern("^benchhand [^ \\t\\n\\v\\f\\r]+( [^ \\t\\n\\v\\f\\r]+)*$")
  cli_command?: string;

  /** True when the tool's body works on the v8 project layout, a folder with benchhand.toml (design-v8.7 §1). benchhand mcp binds only a v8 project, so it lists and dispatches only the tools that set it, besides the admin tools it refuses. Absent means the tool works only on the old layout, or isn't built (design-v8.7 §14, M1.7) */
  v8_layout?: boolean;

  annotations: ToolAnnotations;
}

/** A tool's name, such as flow.guide: lowercase words of letters, digits and underscores, joined by dots. A next action names a tool by it */
@pattern("^[a-z][a-z0-9_]*(\\.[a-z][a-z0-9_]*)*$")
scalar ToolName extends string;

/** read changes nothing in the record, the sealed output or the flow state. write changes the record, the sealed output, the releases or the flow state. admin is a command only the user runs, from the command line, and is never an MCP tool */
union Access {
  "read",
  "write",
  "admin",
}

/** The stage gate the tool is checked against. Only seal, freeze and release are checked against the stage. A read tool, and a tool that builds or checks, is none */
union StageGateClass {
  "none",
  "seal",
  "freeze",
  "release",
}

/** sync: the result comes back in the call and is never pending. sync-or-job: the result comes back in the call, or as pending with a job handle when the tool estimates its work at over 30 s. job: the result is always pending with a job handle */
union ExecutionMode {
  "sync",
  "sync-or-job",
  "job",
}

/** The MCP tool annotations the descriptor declares. The hints guide the host and are not a security control */
model ToolAnnotations {
  /** The tool changes nothing */
  read_only: boolean;

  /** The tool may overwrite or delete what is there */
  destructive: boolean;

  /** A second call with the same arguments has no further effect */
  idempotent: boolean;

  /** The tool reaches beyond the project and the local machine */
  open_world: boolean;
}

/** The annotations of every read tool: read-only, not destructive, idempotent and not open-world. A read tool's descriptor names this const instead of writing the four hints */
const readOnlyAnnotations: ToolAnnotations = #{
  read_only: true,
  destructive: false,
  idempotent: true,
  open_world: false,
};

/** The input contract of a tool without arguments: only an empty object */
model NoArguments {}

/** The payload contract of a tool with no payload of its own: only an empty object */
model NoPayload {}

@@example(
  ToolDescriptor,
  #{
    name: "policy.get",
    title: "Read the gate policy",
    description: "Returns each gate's effective mode, the decision each relaxation cites, and the rigor. Without a policy file, every gate reads ask and the rigor standard.",
    access: "read",
    stage_gate_class: "none",
    execution_mode: "sync",
    phase: 3,
    annotations: #{
      read_only: true,
      destructive: false,
      idempotent: true,
      open_world: false,
    },
  }
);
@@example(
  ToolDescriptor,
  #{
    name: "version.seal",
    title: "Seal a version",
    description: "Seals the latest staged build and the authored record as a new version vN, carrying forward that build's check results. Needs a completed staged build whose recorded record inputs match the record, the main line, and no unresolved label collision.",
    access: "write",
    stage_gate_class: "seal",
    execution_mode: "sync-or-job",
    idempotency_key: "idempotency_key",
    phase: 3,
    annotations: #{
      read_only: false,
      destructive: false,
      idempotent: false,
      open_world: false,
    },
  }
);
@@example(
  ToolDescriptor,
  #{
    name: "policy.set",
    title: "Change the gate policy",
    description: "Sets one gate's mode, the default or the rigor, and records the decision that holds the change. Refuses auto on design_freeze and release.",
    access: "admin",
    stage_gate_class: "none",
    execution_mode: "sync",
    phase: 3,
    annotations: #{
      read_only: false,
      destructive: false,
      idempotent: false,
      open_world: false,
    },
  }
);
