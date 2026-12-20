# Declare a tool

Status: `tool/descriptor` and `tool/registry` are provisional, version `0.1.0`. Built: the two contracts, the generator's lift, `registry.json`, each tool's bundled input and output schema, the descriptor checks, and the chain that runs a tool's body. Planned: the chain's steps and the server ([what is built](#what-is-built-and-what-is-planned)). Decisions: [ADR-0003](../adr/0003-gates-guide.md), [ADR-0017](../adr/0017-contracts.md), [ADR-0018](../adr/0018-baseline-and-no-forms.md). Sources: [`contracts/tool/descriptor.tsp`](../../contracts/tool/descriptor.tsp) and [`contracts/tool/registry.tsp`](../../contracts/tool/registry.tsp). Reference: [the generated descriptor reference](generated/tool/descriptor.md) and [the generated registry reference](generated/tool/registry.md).

A spec that owns a tool declares it as a descriptor. Spec 011 gives the chain that every tool call passes the job of validation, stage check, audit, provenance, caching and telemetry, driven by the descriptor. The tool's spec therefore specifies none of them (FR-057). The author writes three things: the descriptor, the contracts for the arguments and the payload, and the body.

## What is built and what is planned

Built:

- the descriptor contract with `NoArguments` and `NoPayload`, and the registry contract
- the generator's lift of `x-tool` and `x-tool-payload`, which writes `registry.json` and the bundled schemas
- the descriptor checks
- `BoundTool` and `Chain`, which run a tool's body, and `open_input`, which the body reads input files through

Planned, so nothing in the code does it yet:

- the chain's steps: argument validation, the policy and stage check, the audit, provenance, the cache and telemetry
- the server, which registers MCP tools from the registry and leaves out a tool whose flag is off
- the host receiving the bundled schemas

Each of the six step positions of `Chain` passes the call through. Dispatch comes first. It refuses an `admin` descriptor on the MCP and debug surfaces with a next action that names its command line: `cli_command` when the descriptor sets it, or else `benchhand` and the words of the tool's name. It also refuses a name the chain doesn't know and arguments that fail to parse. The sections below mark each planned behaviour.

## What the author writes

1. A TypeSpec `const` typed by `Tool.Descriptor.ToolDescriptor`, in the contract file of the tool's input and payload models. The compiler checks that each union member and property exists. An unknown union member fails as `unassignable`, and an extra property fails as `unexpected-property`.
2. The input model, which validates the whole arguments object. It carries two extensions:
   - `@extension("x-tool", <the const>)` attaches the descriptor.
   - `@extension("x-tool-payload", <payload model>)` names the payload contract, which narrows the envelope's `payload`.
   - Optionally, `@extension("x-tool-result", #{ ... })` is a schema that the tool's whole result must also match, such as a rule that ties the envelope's `verdict` to the payload's (`project.check_profile`). Its `examples` are examples of the tool's result. The bundled output schema adds the rule to the envelope's `allOf` and carries the examples, and generation fails on an example the bundled output schema refuses. The shared envelope and every other tool's output schema stay as they are.
3. The payload model, in the same file or another contract.
4. The body, a Python function that reads the arguments and returns the [result envelope](envelope.md).

The input model must be a contract's root or one of its definitions.

## The descriptor

| Field | Meaning |
|---|---|
| `name` | Dot-separated segments. Each segment starts with a lowercase letter and holds lowercase letters, digits and underscores, such as `policy.get`. A next action names a tool by it. |
| `title`, `description` | A short title, and what the tool does with its preconditions. The description never says when to use the tool. That is the guide's job. |
| `access` | `read` changes nothing in the record, the sealed output or the flow state. `write` changes the record, the sealed output, the releases or the flow state. `admin` is a command only the user runs, from the command line, and is never an MCP tool. |
| `stage_gate_class` | `none`, `seal`, `freeze` or `release`. Only the last three are checked against the stage. A read tool, and a tool that builds or checks, is `none`. |
| `execution_mode` | `sync`, `sync-or-job` or `job`. See [the 30 s rule](#sync-or-job-and-the-30-s-rule). |
| `idempotency_key` | Optional. The input field that carries the key. |
| `phase` | The design-plan phase that delivers the tool, 0 to 7. |
| `flag` | Optional. A feature flag key from `packages/benchhand/src/benchhand/flags.yaml`. The check refuses a flag that file doesn't define. The planned server leaves out a tool whose flag is off. |
| `cli_command` | Optional. The command line of an admin tool whose form isn't `benchhand` followed by the words of its name, such as `benchhand <provider> <admin-cmd>` for `provider.cli_admin`. The admin refusal names it. |
| `annotations` | The MCP hints `read_only`, `destructive`, `idempotent` and `open_world`. They guide the host and are not a security control. |

## Worked example

This file declares `part.summary`, a read tool with one argument and its own payload. The tool, its fields and its payload are illustrative.

```typespec
import "@typespec/json-schema";
import "../tool/descriptor.tsp";
import "../record/common.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/part/summary/")
namespace Part.Summary;

const partSummary: Tool.Descriptor.ToolDescriptor = #{
  name: "part.summary",
  title: "Summarise a part",
  description: "Returns the part's title and revision. Needs the part to exist in the record.",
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
};

/** The arguments of part.summary */
@summary("part.summary arguments")
@id("https://benchhand.github.io/benchhand/contracts/part/summary.schema.json")
@extension("x-version", "0.1.0")
@extension("x-tool", partSummary)
@extension("x-tool-payload", PartSummaryPayload)
model PartSummaryArguments {
  /** The part number */
  part_number: Records.Common.pn;
}

/** What part.summary returns in the envelope's payload */
model PartSummaryPayload {
  title: string;
  rev: Records.Common.revision;
}
```

Import the file from `contracts/main.tsp`, as every contract is. `Records.Common.pn` and `Records.Common.revision` are the record's own part-number and revision types. A tool that takes or returns one reuses the shared type and doesn't copy its pattern (FR-003).

### A tool without arguments

`NoArguments` and `NoPayload` are closed empty objects: they accept only `{}`. The extensions sit on the tool's own input model, and one shared `NoArguments` can't carry every tool's descriptor. A tool without arguments therefore declares its own model with `is Tool.Descriptor.NoArguments`. A tool without a payload of its own names `Tool.Descriptor.NoPayload` in `x-tool-payload`. This file, with the header of the example above and the namespace `Part.List`, declares `part.list`:

```typespec
const partList: Tool.Descriptor.ToolDescriptor = #{
  name: "part.list",
  title: "List the parts",
  description: "Returns the part numbers in the record.",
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
};

/** The arguments of part.list: none */
@summary("part.list arguments")
@id("https://benchhand.github.io/benchhand/contracts/part/list.schema.json")
@extension("x-version", "0.1.0")
@extension("x-tool", partList)
@extension("x-tool-payload", PartListPayload)
model PartListArguments is Tool.Descriptor.NoArguments;

/** What part.list returns in the envelope's payload */
model PartListPayload {
  part_numbers: Records.Common.pn[];
}
```

### A write tool

A write tool is not read-only. The idempotency key names a field of the input model, so the model declares that field. This file, with the header of the first example and the namespace `Part.Rename`, declares `part.rename`:

```typespec
const partRename: Tool.Descriptor.ToolDescriptor = #{
  name: "part.rename",
  title: "Rename a part",
  description: "Changes the part's title in the record. Needs the part to exist.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "sync",
  idempotency_key: "idempotency_key",
  phase: 3,
  annotations: #{
    read_only: false,
    destructive: true,
    idempotent: false,
    open_world: false,
  },
};

/** The arguments of part.rename */
@summary("part.rename arguments")
@id("https://benchhand.github.io/benchhand/contracts/part/rename.schema.json")
@extension("x-version", "0.1.0")
@extension("x-tool", partRename)
@extension("x-tool-payload", PartRenamePayload)
model PartRenameArguments {
  /** The part number */
  part_number: Records.Common.pn;

  /** The new title */
  @minLength(1)
  title: string;

  /** Identifies this change, so that a repeated call has no further effect */
  @minLength(1)
  idempotency_key: string;
}

/** What part.rename returns in the envelope's payload */
model PartRenamePayload {
  title: string;
}
```

## Regenerate and find the entry

`just contracts` runs the generator. It compiles the contracts and lifts `x-tool`, `x-tool-payload`, `x-tool-registry` and `x-tool-result` off each input model, so that no published schema carries them. It checks every descriptor, then writes `registry.json` and the bundled schemas of each tool into `packages/benchhand-contracts/src/benchhand_contracts/tools/`. `just contracts-drift` fails when any file there differs from a fresh run.

The registry holds one entry per tool, sorted by name. The entry for `part.summary` reads:

```json
{
  "descriptor": {
    "name": "part.summary",
    "title": "Summarise a part",
    "description": "Returns the part's title and revision. Needs the part to exist in the record.",
    "access": "read",
    "stage_gate_class": "none",
    "execution_mode": "sync",
    "phase": 3,
    "annotations": {
      "read_only": true,
      "destructive": false,
      "idempotent": true,
      "open_world": false
    }
  },
  "input": {
    "id": "https://benchhand.github.io/benchhand/contracts/part/summary.schema.json",
    "version": "0.1.0"
  },
  "payload": {
    "id": "https://benchhand.github.io/benchhand/contracts/part/summary.schema.json#/$defs/PartSummaryPayload",
    "version": "0.1.0"
  },
  "input_schema": "part.summary.input.schema.json",
  "output_schema": "part.summary.output.schema.json"
}
```

`input` and `payload` name a contract, or a definition in one, by its `$id` and `x-version`. `input_schema` and `output_schema` name the two bundled schemas, which sit beside `registry.json`. Each bundle is one self-contained document: the generator inlines every `$ref` into the bundle's own `$defs`.

- The input schema is the input contract.
- The output schema is the result envelope with `payload` narrowed to the payload contract. `payload` stays optional, because a refused or failed result carries none.
- `x-contract` names the published contract that a bundle comes from. The output schema's `x-payload` names the payload contract.

No component reads the bundles yet. The server that hands them to a host is planned.

The generator's tests run the same steps on a scratch contract with two tools: [`tests/test_contracts_gen_tools.py`](../../tests/test_contracts_gen_tools.py) for the registry and [`tests/test_contracts_gen_bundles.py`](../../tests/test_contracts_gen_bundles.py) for the bundles.

## What fails generation

The generator refuses to write anything when a tool fails one of these checks. The findings of the descriptor checks name the tool and the file that declares it. The other errors name the file, and for a schema error the pointer to the value.

| Failure | Caught by |
|---|---|
| An unknown union member or an extra property in the descriptor const | The TypeSpec compiler, as `unassignable` or `unexpected-property` |
| A descriptor value that breaks the `tool/descriptor` schema of the same run, such as a name outside its pattern or an empty title | The generator |
| `x-tool`, `x-tool-payload`, `x-tool-registry` or `x-tool-result` on anything but a contract's root or one of its definitions, any of the last three without a descriptor, a payload that isn't a `$ref`, or a result that isn't a schema object | The generator's lift |
| An `x-tool-result` example that the tool's bundled output schema refuses | The generator's bundler |
| `tool.name_duplicate`: two descriptors share a name | The descriptor checks |
| `tool.admin_name_is_mcp`: an admin command has the name of an MCP tool | The descriptor checks |
| `tool.read_not_read_only`, `tool.read_destructive`, `tool.read_not_idempotent`: a read tool's hints disagree with its access | The descriptor checks |
| `tool.read_class_not_none`: a read tool has a stage-gate class other than `none` | The descriptor checks |
| `tool.write_read_only`: a write tool is read-only | The descriptor checks |
| `tool.key_field_missing`: the idempotency key isn't a property of the input model | The descriptor checks |
| `tool.flag_unknown`: the flag isn't a key in `flags.yaml` | The descriptor checks |
| `tool.kernel_flag_missing`: a `model.*` tool doesn't carry the flag `kernel-tools`, which gates spec 016's kernel tools until their end-to-end build passes; the check goes with the flag | The descriptor checks |
| `tool.payload_missing`: the tool names no payload contract | The descriptor checks |
| A registry that doesn't validate against `tool/registry` | The generator |
| A `$ref` that names no published contract, or a bundle that refers outside itself or isn't a valid schema | The generator's bundler |

The checks live in [`benchhand_core.middleware.descriptors`](../../packages/benchhand-core/src/benchhand_core/middleware/descriptors.py). The generator runs them on the model it generated in the same run, so a change to the descriptor contract takes effect at once.

## The body

A body is a function from the call to an envelope. It reads `call.arguments`, which the chain sets before it runs the body and types as optional. The chain passes the arguments as given. The planned validation step will check them against the input contract first. A body reads a reported input file only through `call.report.open_input(path)` (FR-065), and reads the record through the repo's record reader, `document_from_text`. It checks the text against the part's published schema, then builds the generated model:

```python
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.middleware import CallState, Envelope
from benchhand_core.record import documents, store
from benchhand_core.record.model import Part


def part_summary(call: CallState) -> Envelope:
    if call.arguments is None:
        raise RuntimeError("a body runs only after validation has set the arguments")
    part_number = call.arguments["part_number"]
    spec = documents.part(part_number)
    with call.report.open_input(spec.path) as handle:
        text = handle.read().decode("utf-8")
    part: Part = store.document_from_text(spec, text)
    payload = {"title": part.title, "rev": part.rev}
    return Envelope(status=EnvelopeStatus.ok, payload=payload, findings=[], next_actions=[])
```

A part record that breaks its schema, such as `mass_target: "12"`, raises `RecordSchemaError` before any model exists. The chain reports that as the error finding `chain.tool.failed`.

`open_input` works in three steps:

1. It resolves the path with links followed, and requires the result to lie inside an allowed root. A link inside a root is allowed.
2. It checks by `stat` that the resolved path is a regular file, before it opens it. A FIFO is refused without an open that would wait for a writer.
3. It opens the file, hashes what the body reads, and returns a read-only handle.

The sha256 of the handle's bytes goes into `call.report.inputs`. The planned provenance step reads it into the stamp. A path outside every root, or a file that isn't regular, raises `InputOutsideRoots` and keeps the finding `chain.provenance.input_outside_roots` in `call.report.refusals`. No step places that finding yet, and an uncaught `InputOutsideRoots` becomes the error finding `chain.tool.failed`. The body mustn't open the same path another way.

A caller that already holds the digest a file must have, such as one recorded at sealing, reads it with `call.report.read_input_matching(path, expected_sha256)`. It runs the same containment checks, reads the whole file and returns its bytes, and registers the input only when they hash to `expected_sha256`. On a mismatch it registers nothing and raises `InputDigestMismatch`, so the stamp never names a replacement file's digest. Core gives that exception no finding code: the caller maps it to its own refusal. An `expected_sha256` that isn't 64 lowercase hex digits raises `ValueError` before the file is opened.

`BoundTool(descriptor, body)` binds the body to the descriptor, and `Chain` runs it:

```python
from benchhand_core.middleware import BoundTool, Chain
from benchhand_core.middleware.descriptors import ToolDescriptor

tool = BoundTool(ToolDescriptor.model_validate(entry["descriptor"]), part_summary)
result = Chain({"part.summary": tool}).call("part.summary", {"part_number": "LMP-0011"}, context)
```

Here `entry` is the tool's entry in `registry.json`, and `context` is a `CallContext` that edge code builds. The chain copies the arguments, the descriptor and the envelope at each boundary, so the body can't change an object the caller keeps. The containment tests cover `open_input`: [`test_containment.py`](../../packages/benchhand-core/tests/middleware/test_containment.py). The chain tests cover binding and running a body: [`test_chain.py`](../../packages/benchhand-core/tests/middleware/test_chain.py).

## Sync-or-job and the 30 s rule

- `sync`: the result comes back in the call and is never `pending`. The work stays under 30 s.
- `sync-or-job`: the result comes back in the call, or as `pending` with a job handle.
- `job`: the result is always `pending` with a job handle.

The threshold is 30 s of wall time, measured from the start of the tool's body to the end of its work (FR-011). It is ADR-0018's figure, and it leaves a margin under the 60 s host timeouts. A `sync-or-job` body estimates its work before it starts it. Over 30 s, the body returns `pending`. Otherwise the result comes back in the call. The chain doesn't time a call and doesn't turn a slow one into a job.

## What the chain will do for the author

Each of these is planned and belongs to the chain, not to the tool's spec (FR-057). A tool's spec doesn't specify them:

- argument validation against the input contract
- the policy and stage check
- the audit entry
- provenance, the stamp of the contract versions and input digests
- caching
- telemetry

## Two limits

Both limits are in the spec for steps that are planned. They bind those steps when they land.

- **The audit will be best-effort local history.** It will not be tamper-evident. Anyone who can write the user's folder can change it (FR-068).
- **The admin refusal will guide the agent and prove no human presence.** The chain will refuse an `admin` descriptor on the MCP and debug surfaces, and the refusal will name the command to run. A process that runs as the user can run the command line itself (FR-064, ADR-0003).
