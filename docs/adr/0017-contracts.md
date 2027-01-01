# ADR-0017: Contracts are generated from one TypeSpec source and enforced

Status: accepted, revised 2026-11-25: the source moved from hand-written JSON Schema to TypeSpec. Source: [the approved plan](../design-plan.md), and the TypeSpec spike and format comparison in `~/personal/dev/typespec-spike` (`REPORT.md`, `research/`, and one branch per candidate).

## Context

The prototype's schemas, CLI outputs and prose drifted apart. The first fix, JSON Schema written by hand under `contracts/`, used three different generators. Writing tagged unions and reusable shapes by hand was verbose.

A spike measured TypeSpec against 29 conformance fixtures, with Ajv 2020 as the reference. Protobuf, quicktype, Smithy and Typical were then measured by the same rule (a schema, then one established generator per language) on the same fixtures and scorer. No candidate beat TypeSpec for any target:

- Smithy ties only after 8 OpenAPI overrides outside its IDL, which `smithy diff` can't see.
- Protobuf's JSON mapping can't carry a `kind`-tagged union or a key that is present but null, and its published JSON Schema doesn't compile in Ajv.
- quicktype enforces types, not value constraints.
- Typical has no JSON format.

## Decision

TypeSpec under `contracts/` is the only source of shapes. `tsp compile` emits one JSON Schema 2020-12 bundle with sealed objects. The bundle is an unpublished intermediate: a small, tested normaliser splits it into one published schema per contract, with the `$id` values and file-relative `$ref` layout of the hand-written contracts. The published schemas are committed, and every generator and validator reads them. No OpenAPI document is emitted.

Generated from the published schemas, never edited by hand:

| Target | Route |
|---|---|
| Pydantic v2 models | `datamodel-code-generator` |
| TypeScript types and validators (UIs) | `json-schema-to-typescript` types, Ajv standalone validators |
| Conformance fixtures and reference docs | `tools/gen` |
| MCP tool schemas and CEL type declarations | the published JSON Schema |

OpenAPI 3.2.0, `@hey-api/openapi-ts` for TypeScript and Zod, and a Redocly lint gate arrive with the first HTTP or Zod consumer.

CI fails on any of these:
- `tsp format --check`, or a compile warning (`--warn-as-error`);
- a schema that fails the Sourcemeta `jsonschema metaschema` check, the bundle or a published one, or a published schema that fails `jsonschema lint`;
- drift after regenerating;
- a conformance fixture that fails;
- a breaking change without a major version bump.

Every boundary validates at runtime, in both directions.

The spike's scores, of 29 fixtures, are the evidence for the routes, now and later:

| Target | Route measured | Score |
|---|---|---|
| Pydantic v2 | normalised JSON Schema to `datamodel-code-generator` | 28 |
| TypeScript and Zod | OpenAPI 3.1 to `@hey-api/openapi-ts`, configured | 28 |
| Rust | typify with a `jsonschema` crate pass | 29 |
| Go | ogen with `x-ogen-time-format` | 28 |

## Known issues and how they are handled

- **Unicode `\d`:** Pydantic's Rust regex engine treats `\d` as Unicode digits. Patterns use `[0-9]`, and a pattern lint enforces it.
- **Lowercase `t` and `z` in date-times:** the Zod route rejects them, while Ajv accepts them. The job contract's `Timestamp` has a pattern that takes an RFC 3339-shaped date-time with an uppercase `T` and an explicit offset, `Z` or numeric, and tests pin it in Python and Ajv. The pattern doesn't check calendar dates.
- **Dropped descriptions:** datamodel-code-generator, and hey-api when it arrives, drop some field descriptions. The reference docs come from the published JSON Schema, and a test fails when a description is on no page.
- **Schema normaliser:** it rewrites `unevaluatedProperties` to `additionalProperties` where that is exact, bundle refs to file-relative ones, and the emitter's keyword order to a fixed one. Python reports the first of two violations at one place in keyword order, so the order is part of the diagnostic.
- **No validating root:** each published document schema validates its document at the root. The TypeSpec bundle is an unpublished intermediate, which the normaliser splits into one file per contract, and it refuses a contract without a root.

## Consequences

- Hand-written copies of message shapes are not allowed.
- The hand-written JSON Schema moved to TypeSpec in Phase 1 without a shape change, apart from the `Timestamp` pattern. The generated models kept their public names, so the record service and tests didn't change. `tools/equiv/` holds the evidence: a decoded comparison with the hand-written schemas, and a replay of the tests' instances, the fixtures and their mutations in Python and Ajv.
- The record additions of plan sections 12a and 12b are Phase 2 work, in the design plan's Phase 2 list. They are not deferred past it.
- Rust and Go have no consumer in benchhand yet. If one appears, the spike's routes above are where to start.

## Amendment, 2026-12-21

Owner-decided, 2026-12-21 (bead `bhn-vtytl`), before 0.3.0 stable. It supersedes the owner decision of 2026-11-27 that kept the `$id`s at the prototype's host.

- Every published schema's `$id` is `https://benchhand.dev/contracts/<name>`, on a domain the project owns. `contracts/id-prefix.tsp` holds the prefix once in the hand-written sources (bead `bhn-bimk1`): each contract's `@id` and `@baseUri` are string templates over its `ID_PREFIX`, and `ID_PREFIX_PATTERN` is the same prefix as an ECMAScript pattern, which generation checks against it (a hyphen is written as it is, since Ajv's Unicode-mode patterns refuse `\-`). The generator reads the prefix from the contracts directory it compiles, not from the checkout it runs in, and every later step takes it from the published schemas' `$id`. Shipped consumers don't spell it: the generator writes it into `benchhand_contracts.models._id_prefix` (read as `benchhand_contracts.schema_ids.contract_id` and `ID_PREFIX`, for the Python packages, the providers and the tools) and into the Go package as `contracts.SchemaBase` (for `tools/celcheck`). The site's `schemaIdPrefix` (`site/site-url.mjs`) and `tools/equiv/replay.mjs` read the `.tsp` line. `tests/test_contracts_id_prefix.py` generates a second tree with another prefix and reads every CEL profile through the Python runtime and the Go tool without editing either.
- The old `$id` is a published name that disappears, so `docs/contract/versioning.md` counts the move as a breaking change: each released contract took a major bump from 1.0 and a minor bump at 0.x, recorded under "Version bumps". `x-protocol-version` stays. An instance that carries no schema id is unaffected. A field that carries one (the contracts-describe response, the CEL scope, the tool registry) now takes only the new prefix and refuses an id at the old host. A caller with stored ids must rewrite the prefix.
- Known gaps (bead `bhn-bimk1`): the prefix is still spelled in places that are data, not code, so it has one source for generation and the shipped consumers but not for these. `contracts/cel/scopes.yaml` names each variable's schema by its full `$id`; a move rewrites that file by hand. `tools/catalogue/capability_catalogue/capabilities.schema.json` holds `$ref`s to `tool/descriptor.schema.json` (a hand-written JSON Schema can't compute one). The tests pin the published value on purpose (`tests/test_contracts.py`), the recorded fixtures under `tools/eval/tests/fixtures/` keep the ids they were recorded with, and prose in the docs and the site names the host. A move also needs the version bumps `docs/contract/versioning.md` requires, which generation does not make.
- History: from 2026-11-27 to 2026-12-21 the prefix was `https://benchhand.github.io/benchhand/contracts/`. Those URLs redirect to `https://benchhand.dev/`.
