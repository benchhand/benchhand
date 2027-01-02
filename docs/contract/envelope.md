# Result envelope

Status: provisional, version `0.3.0`. Phase 2 builds the flow engine's `next_actions`, and Phase 3 builds the MCP tools that return this envelope. Decisions: [ADR-0011](../adr/0011-guidance-from-server.md), [ADR-0017](../adr/0017-contracts.md), [ADR-0018](../adr/0018-baseline-and-no-forms.md). Source: [`contracts/envelope/envelope.tsp`](../../contracts/envelope/envelope.tsp). Reference: [the generated envelope reference](generated/envelope/envelope.md).

Every benchhand MCP tool returns one envelope as its `structuredContent`. Each part of the envelope has a meaning and a status that it belongs to.

## Status and verdict

`status` is the outcome of the call. It doesn't judge the design.

| `status` | Meaning | Also required |
|---|---|---|
| `ok` | The call did the requested work. | nothing |
| `refused` | The call is out of order, for example a transition that skips a gate. The result says why and what comes first. | `reason`, and at least one entry in `next_actions` |
| `pending` | The work runs as a job. | `job`, the job handle from [`jobs/job`](generated/jobs/job.md) |
| `error` | The tool failed. | at least one entry in `findings` |

`verdict` is the outcome of a check: `pass`, `fail`, `unknown` when no provider or hook covers the check, or `not_assessed` when a part of the check wasn't assessed. Only a check-type tool sets it, and only on an `ok` result. A refused, pending or failed call has no verdict. This follows the prototype's `emit.py`, which takes the verdict from the producer's own result.

The verdict is never stronger than the check's weakest assessed part, in the order `fail`, `unknown`, `not_assessed`, `pass`. A check whose parts pass or weren't assessed gives `not_assessed`, never `pass`. A warning or information finding doesn't lower the verdict (spec 008, FR-004).

## Finding order

Every tool must order its findings by severity (spec 008, FR-008):

1. errors
2. warnings
3. information findings

Within a severity the findings keep the order their producer gave them. So the first finding is the result's first actionable one. The schema doesn't check the order. A tool applies it with `benchhand_core.envelope.order_findings`. The middleware chain doesn't call it yet. Until that wiring lands with bead `bhn-lplr`, a producer's own order passes through the chain unchanged.

The order doesn't change the verdict. A check whose parts all pass and whose findings are only warnings gives `pass`, with the warnings first in `findings`.

## Warm

Every result carries `warm`: whether its work ran on a warm path (spec 008, FR-002 and FR-003).

| Case | `warm` | `warm_reason` |
|---|---|---|
| No provider ran | `true` | `no provider ran` |
| Every provider the call used was already running | `true` | optional |
| Any provider the call used started cold | `false` | required: names the first cold provider and counts the others |

`warm_reason` has at most 200 characters, so a cut result has a fixed maximum for it. Phase 4's resident kernel providers fill the real values.

## The other parts

- `payload` is the tool's own result. Each tool's output schema narrows it.
- `findings` uses the [finding](generated/common/finding.md) shape, which the record service reports too. [Finding order](#finding-order) gives their order.
- `next_actions` lists the tool calls that make sense next, most useful first. Each entry names the tool by the descriptor's `ToolName` and holds the arguments that the server can fill in. The agent supplies the rest. `reason` says why the call helps. `needs_user` is true when the call has to wait for the user, such as recording a human-gate decision.

  Since every result carries `next_actions`, the agent rarely needs `flow.guide` again (plan section 9).
- `artifacts` reuses the provider protocol's `Artifact`:
  - an absolute path
  - a media type and a role
  - the size and the sha256

  The prototype's gate control requires an absolute path for every file a report names.
- `guidance` is text for the agent: what the result means and how to go on.
- `provenance` is spec 011's [provenance stamp](generated/tool/provenance.md): what the result was made from. Spec 011's provenance step fills it. It is optional, because a failed provenance step gives a warning finding instead.

## Truncation

A result on the MCP surface stays under one size bound, 20,000 bytes by default (spec 008, FR-037). The command line and `debug call` print the whole result and never cut it. Spec 011's chain calls `benchhand_core.envelope.bounded.bound(envelope, context, budget)` after its provenance step, with the bound less the chain's reserve as the `budget`. A result over the budget is saved whole in the session's result store and cut; one that fits is not touched.

A cut result keeps status, verdict, `warm`, `reason`, `guidance`, `next_actions`, `job`, `artifacts` and `provenance` whole, and the payload's unmarked fields. It shortens only:

1. the findings, after the [order](#finding-order) puts the first actionable one first: it keeps the longest prefix that fits;
2. each payload list that its contract marks `x-bounded`, once every finding is shown: it keeps the longest prefix of each, in the order the contract declares them.

A cut result then carries `truncated`. Its `left_out` counts the findings left out at each severity and gives the size of the payload left out in bytes, and its `handle` is the one `result.retrieve` takes. The `next_actions` end with that call, `needs_user` false, and the guidance says how many findings the part shows and how many errors it leaves out. The status and the verdict come from the whole result, never from the part shown.

Two cases don't fit one part:

- When the first finding of an `ok`, `refused` or `pending` result doesn't fit beside the parts kept whole, the part shows no findings. The guidance still names the first finding, and the first retrieved part starts with it.
- When the parts kept whole don't fit the budget, or an `error` result's first finding doesn't fit beside them, `bound()` saves the whole, issues the handle and reports that it doesn't fit. Spec 011's chain then sends its fallback, which carries one `chain.result.over_bound` finding. There is no `envelope.bound_exceeded` code.
- When a cut part would leave out an error to keep the payload's unmarked fields, the chain sends the fallback instead, since the payload goes first.

The fallback keeps no payload. It shows the whole result's leading errors, as many as fit, then as many of its next actions as fit, before the findings that steps added after the cut. Its `chain.result.over_bound` finding counts only the findings it leaves out, and the first retrieved part starts after the errors it shows, so none is returned twice (bead `bhn-x46xh`).

An item that no retrieved part can hold, a finding, a marked list item or an unmarked payload field, is replaced by an `envelope.part_unshowable` finding with `synthetic: true`. Its `subject` is the item's JSON Pointer into the saved whole and its message gives the item's RFC 8785 size and says that the command line prints it whole. The part that carries it sets `lossy`, and the next part goes on.

## Long calls

A `sync-or-job` call that the tool's body estimates at over 30 s of wall time returns `pending` with a job handle. The agent follows it with `jobs.status` and `jobs.result`. A `sync` call returns its result in the call, and a `job` call always returns `pending`. The envelope schema sets no threshold. The threshold is 30 s, measured from the start of the tool's body. The body makes its estimate before it starts its work (spec 011, FR-011; [declare a tool](tool-descriptor.md#sync-or-job-and-the-30-s-rule)).
