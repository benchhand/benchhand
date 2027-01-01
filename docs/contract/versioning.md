# Contract versioning and generated code

Decision: [ADR-0017](../adr/0017-contracts.md). The TypeSpec files under `contracts/` are the only source of message and record shapes. They compile to the published JSON Schema 2020-12 contracts, everything else is generated from those, and all of it is checked in CI.

## Generated outputs

`task contracts` compiles `contracts/main.tsp` with `tsp compile --warn-as-error` into one JSON Schema bundle, an unpublished intermediate. `tools/gen/contracts_gen/normalise.py` splits it into one published schema per contract and writes the emitter's idioms in plain form, for example `unevaluatedProperties` as `additionalProperties`. Every other output below is generated from the published schemas. A new `.tsp` file imported by `main.tsp` is picked up without a change to the generator. Everything is generated into a scratch directory first, and each output directory is then replaced as a whole, so the outputs of a deleted schema disappear too and a failed run leaves the previous outputs in place. Each generated file except the published schemas names its source and says that it must not be edited. A published schema carries only its `$id`, which names its source: `<dir>/<name>.schema.json` comes from `contracts/<dir>/<name>.tsp`.

| Output | Location | Tool |
|---|---|---|
| pydantic v2 models, one module per schema | `packages/benchhand-contracts/src/benchhand_contracts/models/` | datamodel-code-generator, pinned in `pyproject.toml` |
| Published schemas, also read by the runtime validator | `benchhand_contracts/schemas/<path>.schema.json` | `@typespec/json-schema` with sealed objects, then `tools/gen/contracts_gen/normalise.py` |
| Conformance fixtures | `benchhand_contracts/examples/<path>.examples.json` | `tools/gen/contracts_gen/examples.py` |
| Tool registry: each tool's `x-tool` descriptor and `x-tool-payload` contract, lifted out of its input schema, with the rule and examples of its `x-tool-result` in its bundled output schema | `benchhand_contracts/tools/registry.json` | `tools/gen/contracts_gen/tools.py` |
| Internal tool registry: each tool whose input schema also carries `x-tool-registry: internal`, with its bundled schemas, in a folder of its own that only the build coordinator's chain loads and no surface does (spec 016, FR-060) | `benchhand_contracts/internal_tools/registry.json` | `tools/gen/contracts_gen/tools.py` |
| TypeScript types, and the declarations of the Ajv validators | `ui/shared/contracts/<path>.ts` and `.validate.d.ts` | json-schema-to-typescript, pinned in `ui/shared/package.json` |
| Ajv standalone validators, not committed: the tests generate them when they first run one | `ui/shared/.validators/<path>.validate.js` (ignored by git) | Ajv, pinned in `ui/shared/package.json`, through `tools/gen/contracts_gen/validators.py` |
| Reference pages | `docs/contract/generated/` | `tools/gen/contracts_gen/docs.py` |

Only the tests use the Ajv validators, so they aren't committed. Every contract change rewrote many of the 161 bundles, and any two contract changes conflicted on them. Before a test runs one, `tests/ajv_support.py` generates them from the published schemas into `ui/shared/.validators/`, unless the stamp there matches the digest of the schemas, the node generator and the installed Ajv. A test session pays for one generation and a rerun pays for none. `task contracts-check` compiles them too, in its scratch directory, so a contract that Ajv can't compile fails there and not only in the tests. A test that runs a validator skips when node or the `ui/` packages are missing, but only outside CI. In CI it runs, and fails.

The Python runtime validator is `benchhand_contracts.validate(schema_id, instance)`. The schema id is a contract's `$id`, or a `$id` with a JSON pointer fragment such as `#/$defs/InitializeParams`. A mismatch raises `ContractViolation`, which carries `pointer` (the JSON pointer to the bad value) and `schema_path` (where the failing keyword is, after every `$ref`: the `$id` of the contract that holds it and a JSON pointer, such as `…/record/common.schema.json#/$defs/revision/pattern`). `benchhand_contracts.violations(schema_id, instance)` returns every `ContractViolation` instead, the one `validate` raises first. An unknown id raises `UnknownSchemaError`. The Python and the TypeScript validators agree on every instance: `format` is an annotation on both sides, `pattern` is an ECMAScript regular expression on both sides (Python uses `regress`, so `$` never matches before a trailing newline), and NaN and Infinity are rejected wherever they appear. So is a string or an object key that holds a lone surrogate, in every contract, because I-JSON (RFC 7493) forbids one. That refusal alone doesn't promise a canonical form. RFC 8785 also refuses an integer outside the range a double holds exactly, and a contract with an open value, such as `ReRunCall.arguments`, can hold one. The canonical form is promised for `JobHandle` only, whose field bounds leave no such value ([the job contract](jobs.md#the-handles-budget)). No schema keyword states the rule: pydantic's Rust regex engine can't read a surrogate in a pattern, so the portable dialect can't refuse one. It is a rule of the validation boundary instead. `violations` reports it as the only violation, with an empty `schema_path` and the message `i-json`, and a wrapper's `ContractRefusal` names the rule `i-json`. Each generated Ajv validator checks it before Ajv runs, and reports the keyword `i-json` at the same `instancePath`, under the caller's `instancePath` when Ajv is given one. Both scans keep their own stack, so a valid instance of any depth can't exhaust the call stack. The rule changes no schema, so no contract's version moves. Before it, the Python validator raised `UnicodeEncodeError` on such a string in a patterned field, and Ajv accepted one.

The models of the published `<dir>/<name>.schema.json` (source `contracts/<dir>/<name>.tsp`) are in `benchhand_contracts.models.<dir>.<name>_schema`, with `-` in a path becoming `_`, for example `benchhand_contracts.models.provider.protocol_schema`. A root's Python class and TypeScript type are named after its TypeSpec declaration, not its title: `envelope/envelope`'s root `Envelope` is `envelope_schema.Envelope` and the TypeScript `Envelope`, though its title is prose. So a root keeps its class name when it leaves provisional status or its title changes, and its `x-status` stays the only status marker. The generator titles the root with the name only in the copies it gives datamodel-code-generator and json-schema-to-typescript, so the published schemas, the Ajv validators and the reference pages keep the prose title. Each generated root model's `model_json_schema()` keeps it too: an object root's `model_config` carries it, and a `RootModel`'s root field. It refuses a root whose name would name the same class as one of its `$defs`, and a root whose generated class or type doesn't take the name, as when the generator numbers it against a class of another file (`record/decision`'s root `Decision` came out `Decision4`); rename the root declaration, as `common/quantity`'s `QuantityTable` and `record/decision`'s `DecisionFrontMatter` are. `benchhand_contracts.Finding` is the model of `common/finding.schema.json`. The schemas and fixtures are package data, so an installed `benchhand-contracts` wheel validates without a checkout of this repository.

Rules for contract authors (`contracts/main.tsp` lists the TypeSpec conventions):

- Each `.tsp` file is one published contract. Its root declaration has the contract's `@id`, for example `…/contracts/record/part.schema.json`, and an `x-version` (semver). The namespace's `@baseUri`, `…/contracts/record/part/`, holds its `$defs`. The normaliser refuses a contract without a root, so each published document schema validates its document at the root. `record/common` and `record/drawing` are libraries of `$defs`, with a root that accepts anything.
- A published `$ref` to another file is relative to the referring file, for example `protocol.schema.json#/$defs/HookKind`. A `$ref` written by hand in an `@extension` value takes that form too, and generation fails if it doesn't resolve. The generator refuses absolute `$ref` URIs, because the tools would fetch them over the network.
- Every `examples` entry must validate against its schema, wherever the `examples` block is: at the root, in a `$defs` entry or in a nested subschema. The generator fails on one that doesn't.
- Every object shape in `provider/protocol.schema.json` has `examples`, so each message shape has conformance fixtures. A test enforces it.
- A `pattern` (and a `patternProperties` key) is written in the portable dialect, which means the same in ECMAScript with the `u` flag (Ajv) and in the Rust regex engine that the Python validator (jsonschema-rs) and pydantic's generated models use. The dialect is literal characters, `^`, `$`, `|`, groups `( )` and `(?: )`, the quantifiers `*`, `+`, `?` and `{n}`, `{n,}`, `{n,m}`, bracket classes with ranges, and the escapes `\n`, `\r`, `\t`, `\f`, `\v`, `\uXXXX` and a backslash before one of `^$\.*+?()[]{}|/` (or `-` inside a class). Anything else is refused, because the engines read it differently: `\d`, `\w`, `\s` and `\b` and their negations differ on non-ASCII text, `.` stops at different line breaks, and a lookaround makes pydantic check that model's patterns with Python's `re`, whose `$` also matches before a trailing newline. Write a class out instead, such as ECMAScript's whitespace set for `\s`, and state a rule that needs a lookahead as a sibling `not: {"pattern": ...}`. The generated models leave `not` out, so they never refuse a value the schema accepts. `tests/test_contracts.py` enforces the dialect.

## Conformance fixtures

Each `examples` block at a schema root or in a `$defs` entry becomes one case in the fixture file. The case's `schema_id` is the contract `$id`, with `#/$defs/<name>` for a definition. `valid` holds the examples as written. `invalid` holds variants of them, each with one mutation applied:

- `remove-property`: the first top-level property whose removal the schema rejects.
- `add-unknown-property`: an extra `x-conformance-unknown` property, when the schema rejects it.
- `wrong-type`: the first top-level value, or else the whole instance, replaced by a value of another JSON type.

A variant is kept only if the schema rejects it, so every `invalid` entry is known to be invalid. Each entry records the index of its source example, the mutation and the JSON pointer of the changed location. A case whose schema has a validation keyword must get at least one `invalid` entry; the generator fails when none of the mutations is rejected, and the fix is an example that a mutation can break. Nested `examples` blocks are validated but don't become cases, because only the root and the `$defs` entries have a TypeScript validator of their own.

## Drift check

`task contracts-check` runs these checks. CI runs it as a step of the `lint` job, with full history so that the release tags are there.

1. **Format.** `tsp format --check` on every `.tsp` file.
2. **Schemas.** The Sourcemeta `jsonschema metaschema` on the bundle and the published schemas, and `jsonschema lint` on the published schemas. The `contracts-lint` task in `Taskfile.yml` lists each rule it leaves out, and why. The `required_properties_in_properties` findings that stay are listed by location in `tools/gen/contracts_gen/lint.py`, and any other finding fails.
3. **Drift.** The generator writes every output into a temporary directory, and the check fails if any file there is missing from the tree, differs from it, or is absent while the tree has it. Fix it with `task contracts` and commit the result.
4. **Breaking changes.** Each published schema is compared with its version at the release tag, which is the nearest `v*` tag reachable from `HEAD`. With no such tag, the check prints that it is skipping and passes. `python -m contracts_gen breaking --base <rev>` compares with another revision.

5. **Version bumps.** `python -m contracts_gen bump` compares each published schema with its version at the merge base of the base branch and `HEAD`. The base is `origin/$GITHUB_BASE_REF` in a pull request run and `origin/main` otherwise; `--base <rev>` names another. It uses the classification of the breaking-change check (step 4), and reports each of these by contract, with the bump it needs:
   - The schema changed, annotations included, but `x-version` did not, and a release tag contains that version. A version that no reachable `v*` or `rc/v*` tag holds is unreleased, so a branch may edit it in place. The gate needs the tags only for such an edit, and with none visible it fails and says to run `git fetch --tags`.
   - The bump is lower than the change needs, or the version went down. A change that the classifier proves equivalent (a description, the order of a `required` list, or an equivalent `$ref` alias) needs a patch bump, an additive change a minor bump, and a breaking change a major bump from 1.0. While the contract is at 0.x, a breaking change needs a minor bump (semver §4; ADR-0026, cut 13). Superseded by bhn-3muc.3.
     - History: A description-only change needs a patch bump, an additive change a minor bump, and a breaking change a major bump from 1.0.
   - A contract on the base is gone, a release tag contains its version, and a stable release tag is reachable (see [Removing a contract](#removing-a-contract)). A rename counts as a removal plus an addition, so it fails the same way. Removing a contract whose version no tag holds passes.
     - History: the bullet used to read "A contract on the base is gone, and a release tag contains its version." Lead decision D23 (bead `bhn-dvcjf.7`) added the stable-tag condition.
   - A bumped contract, or a new one, has no `x-history` entry for its new version (see [Version history](#version-history)).

CI also runs `task contracts-drift`: it regenerates in place and fails if `git status --porcelain` lists a generated file, then runs the version-bump gate. The `lint` job runs the gate through `task contracts-check`.

The tools are pinned: TypeSpec (`@typespec/compiler` and `@typespec/json-schema` 1.18.0) and the Sourcemeta JSON Schema CLI (`@sourcemeta/jsonschema` 17.3.3) in `contracts/package.json`, and the Python and UI generators as listed above.

## What counts as breaking

A change is breaking when the new schema can reject an instance that the old schema accepted, or when a published name disappears. The check is conservative: it accepts a change only when it can show that the change widens the schema, and reports every other change to a validation keyword. Annotations (`title`, `description`, `$comment`, `examples`, `default`, `deprecated`, `readOnly`, `writeOnly`, `format` and `x-*`) never count.

The check walks the old and new schema in parallel through `properties`, `$defs`, `allOf`, `anyOf`, `items`, `additionalProperties`, `unevaluatedProperties`, `unevaluatedItems`, `propertyNames` and `then`/`else`. An absent subschema there counts as `true`, so adding `else: {"required": ["reason"]}` to a conditional is a `schema-constrained` change. It reports these rules at each location:

| Rule | Breaking when |
|---|---|
| `schema-removed` | A schema file is deleted. |
| `definition-removed` | A `$defs` entry is removed. |
| `property-removed` | A property is removed from `properties`. |
| `required-added` | A name is added to `required` or to a `dependentRequired` list. |
| `type-narrowed` | `type` drops a type that it allowed before. `integer` to `number` is a widening. |
| `enum-added`, `enum-value-removed` | An `enum` is added, or loses a value. |
| `ref-changed`, `const-changed`, `pattern-changed`, `multipleOf-changed`, `contentMediaType-changed`, `contentEncoding-changed` | The keyword is added or its value changes. A `$ref` to a different target counts, even if the targets look alike. |
| `bound-tightened` | A `minimum`, `minLength`, `minItems` or other lower bound is added or raised (an absent `minContains` is 1); an upper bound is added or lowered; `uniqueItems` becomes `true`. |
| `schema-constrained` | A subschema that accepted everything, or was absent, gets constraints, for example a new `allOf` branch, `then`, `else` or `additionalProperties` schema. |
| `schema-closed` | A schema becomes `false`, for example `additionalProperties: false` is added. |
| `branches-reduced` | `anyOf` loses a branch, or is added where there was none. |
| `constraint-added` | `oneOf`, `not`, `if` or `contains` is added, or a `dependentSchemas` entry is, with the exception below. |
| `evaluation-dropped` | A keyword or `allOf` branch that marks properties or items as evaluated is removed, while an `unevaluatedProperties` or `unevaluatedItems` other than `true` exists in the schema or in any other contract. See below. |
| `unproven-change` | Anything else changes, as described below. |

`oneOf`, `not`, `if`, `contains` and `dependentSchemas` are strict keywords. Removing one widens the schema, with one exception: `evaluation-dropped` (below). Any other change to it is `unproven-change`, even a wider subschema:

- a wider `oneOf` branch can overlap another, so an instance that matched one branch now matches two;
- `not` and `if` invert their subschema;
- `contains` is bounded by `maxContains`.

`dependentSchemas` is compared entry by entry. A removed or changed entry is `unproven-change`: once an entry is gone, the properties its subschema evaluated are unevaluated, and `unevaluatedProperties` can refuse them. Removing the whole `dependentSchemas` map is `evaluation-dropped` instead, because the map is a keyword that evaluates properties; removing one entry while the map remains is `unproven-change`. A new entry is `constraint-added`, unless it asks only for some of what the old `dependentRequired` list of its property asked for, alone or as one branch of an `anyOf`. Such an entry is a widening.

Superseded by bhn-8y77, `evaluation-dropped`: `unevaluatedProperties` and `unevaluatedItems` refuse what no keyword in the schema evaluated, and `$ref`, `allOf`, `anyOf`, `oneOf`, `if`, `then`, `else`, `contains`, `items`, `additionalProperties` and a nested `unevaluated*` count as evaluating. Removing one of them, or an `allOf` branch, can turn a property or item that an old instance carried into one that nothing evaluates. The check reports the removal when an `unevaluated*` keyword with a schema other than `true` exists anywhere in the new contracts, because it doesn't follow which contract references which. Without such a keyword the removal is a widening. `not` never evaluates anything, so removing it is always a widening. A property dropped from a branch is `property-removed`, as anywhere else.

History: the paragraph above used to say that removing a strict keyword widens the schema in every case, and the check didn't look at `unevaluated*`.

A `$defs` entry referenced from under a strict keyword, and every entry it references in turn, must stay the same apart from annotations. The exception is a `oneOf` whose branches are provably disjoint: their types don't overlap, or one branch is an object that requires a property the other can't have, because the other forbids it with `additionalProperties: false` or gives it a different `const` or `enum`. Such a `oneOf` is compared like `anyOf`. The protocol envelopes are disjoint this way, so a new `Method` value is a minor change. A keyword without a rule, such as `prefixItems` or `patternProperties`, is `unproven-change` on any change.

Additive changes are minor: a new schema file, a new `$defs` entry, a new optional property, a new `enum` value, a wider type or a looser bound. A new optional property counts as additive even when the object accepted unknown properties before, unless `additionalProperties` gave those a schema. This matches the compatibility rule of the [provider protocol](provider-protocol.md#9-compatibility): a new hook, feature, optional field or error code is a minor change.

The check doesn't follow `$ref`s into other definitions outside strict keywords, so a change inside a definition is reported where the definition is, not where it is used. A change it reports may be harmless in context; announce it with a major bump anyway, or argue it in review.

One rule follows a `$ref`: the alias rule (spec 005, lead decision 005-Q2). A schema replaced by a bare `$ref`, a schema whose only validation keyword is the `$ref`, is unchanged when the schema it ends at equals the old one apart from annotations. The rule holds for a `$defs` entry and for an inline schema such as a property. The `$ref` resolves as a full JSON Pointer, with `~1` and `~0` unescaped, so it may name a property inside a definition. The `$ref`s inside both are compared by the schema they end at. A target that differs in any keyword is reported as usual, and a `$ref` that names no schema is `ref-unresolved`. This is how `record/common` moved `quantity` and `units` to `common/quantity` and kept both names.

Values compare by JSON type, here and in every other rule: `true` is not `1`, and `1` is not `1.0`. A `const` or `enum` value that changes type is reported.

## Version bumps

Before the first release nothing is published, so a narrowing keeps its version. `jobs/job.schema.json` 1.0.0 narrowed `Timestamp` this way when the contracts moved to TypeSpec: a `pattern` now refuses a lowercase `t` or `z` and a space for the `T` (ADR-0017), where `format: date-time` alone was an annotation that accepted any string. `task contracts-equivalence` shows that this is the only change in what the contracts accept. With the pattern taken out, the published schemas give the hand-written verdict on each of the 186,516 instances, 522 replayed and 185,994 mutants: the same list of violations in Python, and the same validity and first error in Ajv. The results are in `tools/equiv/results/`. The task is migration evidence against the hand-written contracts at `41598c2`, so it runs on demand and is not a CI gate: a later contract change rightly differs from them.

- A breaking change needs a higher major `x-version` than the schema had at the release tag, for example `1.4.0` to `2.0.0`. The check passes a schema whose major version went up, whatever else changed.
- A 0.x schema announces a breaking change with a higher minor version, for example `0.2.0` to `0.3.0` (semver §4; ADR-0026, cut 13). No contract moves to `1.0.0` while benchhand is pre-release. The check passes a 0.x schema whose minor version went up, and a patch bump doesn't announce a break.
- An additive change raises the minor version. A fix that changes no accepted instance, for example a description, raises the patch version. The version-bump gate (Drift check, step 5) enforces both.

Superseded by bhn-3muc.3 (the last sentence of the bullet above).

History: the bullet used to end "The check doesn't enforce minor and patch bumps."

### Version history

A contract's history is the `x-history` on its namespace, in its own `.tsp` file beside its `x-version`. Each entry is `#{ version: "1.2.0", note: """...""" }`, newest first. The note is markdown and holds the migration note, and its links are relative to the generated page. A paragraph break is a `\n` at the end of the line before it, because `tsp format` indents a blank line in the string and the whitespace hook strips the indent again. `task contracts` checks that the versions are `MAJOR.MINOR.PATCH`, newest first with none twice, and that the newest is the contract's `x-version`. It then writes one page per contract, such as [`generated/versions/provider/protocol.md`](generated/versions/provider/protocol.md), and [the index](generated/versions.md). The emitter writes no namespace extension, so the history never reaches a published schema.

A change that bumps a contract adds its entry first in the list. The version-bump gate fails a new `x-version` with no entry. The entry belongs on the namespace that declares the contract's root: the generator refuses an `x-history` (or `x-keyword-order`) on another namespace with the same `@baseUri`, and an `x-history` on a model, scalar, enum, union or property, where it would be published. A removed contract has no `.tsp` left, so its page stays hand-written under `versions/<area>/<contract>.md`, and the index lists it as not published. The version-bump gate fails a removal whose generated page isn't kept there, with a `## <version>` heading for each version the page had: copy the generated page there in the change that removes the contract. When a reachable release tag held the contract, the page also needs a removal entry: a `## Removed` section that names the bead and the last release tag that held the contract, in backticks, such as `` `rc/v0.3.0-rc.10` ``. The gate fails a removal without one.

### Removing a contract

While every reachable release tag is a prerelease (`rc/v*`, or a `v*` tag with a `-` suffix), a released contract may be removed. Benchhand is pre-release, no stable consumer reads a contract yet, and a 0.x contract may break on a minor bump (ADR-0026, cut 13), so removing a dead one costs nobody a migration. The removal archives the history page with its removal entry, as above. `0.3.0` final is the first stable tag. Once any stable `v*` tag is reachable, a removal of a released contract fails again, unchanged. Lead decision D23 (bead `bhn-dvcjf.7`) set this rule.

History: before D23 the gate refused the removal of any released contract, prerelease tags included.

## Provisional contracts

A provisional contract says so in its history: an `x-history` entry names it provisional, with its version.

## The acceptance digest

Historical: the v3 acceptance digest (`evidence_sha256` of the removed `record/evidence-assessment`, [archived](versions/record/evidence-assessment.md)) covered every source artifact the record named. It also covered the files the prototype's digest covers: the ledgers, `verification.csv`, cited artifacts and bundle manifests, the sealed packet manifests, and every file under `hw/manufacturing/sources/`. The prototype's digest covered only the artifacts that its source readers collected, so a bought part's procurement specification fell outside it. A v3 digest was therefore not byte-compatible with a prototype digest. That was safe: migrate refused a frozen record whose digest inputs changed, and a v3 freeze recorded a new digest.
