// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The benchhand contracts (ADR-0017). Every message and record shape is declared here, and nowhere else.
// `task contracts` compiles this to one JSON Schema 2020-12 bundle and tools/gen/contracts_gen/normalise.py
// splits it into the published per-contract schemas, from which the models, types, validators, fixtures and
// docs are generated.
//
// Conventions:
// - One file is one published contract. Its namespace's @baseUri is ".../contracts/<dir>/<contract>/" and
//   holds the contract's $defs; the declaration whose @id is ".../contracts/<dir>/<contract>.schema.json" is
//   its root. A def-only contract (record/common, record/drawing) has `union <Name> { unknown }` as its root.
// - Objects are closed (`seal-object-schemas`); `...Record<unknown>` opens one.
// - The emitter keeps only one of two declarations with the same name, even in different namespaces, so
//   names are unique across all files. A def whose name another contract also uses gets a unique name and
//   an @id that carries the published one.
// - A TypeSpec form comes first: @minProperties on a property, a typed default (`mode?: Mode = Mode.fast`),
//   @@example (checked against the type, so an enum value is its member), and a type as an @extension
//   value where the value is one schema reference.
// - A scalar or enum used once is written where it is used, as a declaration expression
//   (`name: @minLength(1) scalar extends string`; tspconfig.yaml enables the experimental feature). One
//   used more than once, from another contract, by a member in an example or default, as a variant of a
//   union declaration, or as a template argument such as `Record<...>` (TypeSpec 1.18's checker fails
//   on a declaration expression there: ManifestTimeoutsValue, DrawingProductDrawingStandardsValue), and a
//   model or union that carries @extension values, is a declaration with `@extension("x-inline", true)`:
//   it is written in place of every reference to it.
// - JSON Schema that TypeSpec has no syntax for (if/then/else, not, dependentRequired, propertyNames on a
//   model, a oneOf of required sets, minProperties on a closed model, a schema without a type of its own
//   such as `union X { unknown }` plus keywords) is an @extension value. A $ref in one is written as it
//   is published, relative to the contract file; generation fails if it doesn't resolve.
// - Keyword order is the normaliser's KEYWORD_ORDER, which decides the first violation Python reports.
//   `@extension("x-keyword-order", #[...])` on a namespace or a schema, and "x-required-order" on a
//   model, keep an order the hand-written contracts had; the published schemas don't carry either.
// - Patterns use [0-9], never \d: tests/test_contracts.py holds them to the dialect ECMAScript and
//   pydantic's Rust regex engine read alike.

import "./cel/bundle.tsp";
import "./cel/profile.tsp";
import "./cel/scope.tsp";
import "./cel/settings.tsp";
import "./common/cel.tsp";
import "./common/check.tsp";
import "./common/finding.tsp";
import "./common/quantity.tsp";
import "./common/runtime.tsp";
import "./common/url.tsp";
import "./config/benchhand.tsp";
import "./config/limits.tsp";
import "./config/machine-library.tsp";
import "./env/doctor.tsp";
import "./env/freecad-install.tsp";
import "./env/freecad-probe.tsp";
import "./env/freecad-versions.tsp";
import "./env/setup.tsp";
import "./env/warm.tsp";
import "./envelope/envelope.tsp";
import "./envelope/retrieve.tsp";
import "./flow/activation.tsp";
import "./flow/flow.tsp";
import "./flow/gate-state.tsp";
import "./flow/guide.tsp";
import "./flow/impact.tsp";
import "./flow/migration.tsp";
import "./flow/rules.tsp";
import "./flow/view.tsp";
import "./jobs/job.tsp";
import "./jobs/tools.tsp";
import "./kernel/build-jobs.tsp";
import "./kernel/settings.tsp";
import "./model/build.tsp";
import "./model/diff.tsp";
import "./model/export.tsp";
import "./model/inspect.tsp";
import "./policy/contribution.tsp";
import "./process/check-result.tsp";
import "./process/fdm.tsp";
import "./project/assembly.tsp";
import "./project/decision.tsp";
import "./project/flow.tsp";
import "./project/interfaces.tsp";
import "./project/machines.tsp";
import "./project/materials.tsp";
import "./project/part.tsp";
import "./project/profile.tsp";
import "./project/requirements.tsp";
import "./project/shared.tsp";
import "./provider/cli.tsp";
import "./provider/environment-record.tsp";
import "./provider/freecad-job.tsp";
import "./provider/manifest.tsp";
import "./provider/protocol.tsp";
import "./provider/settings.tsp";
import "./provider/warm-state.tsp";
import "./recheck/stamp.tsp";
import "./recheck/verify.tsp";
import "./record/annotations.tsp";
import "./record/assembly.tsp";
import "./record/bom-row.tsp";
import "./record/bundle-manifest.tsp";
import "./record/change-impact.tsp";
import "./record/common.tsp";
import "./record/decision.tsp";
import "./record/drawing.tsp";
import "./record/evidence-assessment.tsp";
import "./record/interfaces.tsp";
import "./record/label-claim.tsp";
import "./record/manufacturing-capabilities.tsp";
import "./record/manufacturing-check-result.tsp";
import "./record/manufacturing-evidence.tsp";
import "./record/manufacturing-findings.tsp";
import "./record/manufacturing-guideline.tsp";
import "./record/manufacturing-materials.tsp";
import "./record/manufacturing-selection.tsp";
import "./record/part-build.tsp";
import "./record/part.tsp";
import "./record/policy.tsp";
import "./record/product.tsp";
import "./record/read.tsp";
import "./record/recheck-stamp.tsp";
import "./record/requirements.tsp";
import "./record/seal-intent.tsp";
import "./record/selection-assessment.tsp";
import "./record/service-scope.tsp";
import "./record/staged-build.tsp";
import "./record/trial.tsp";
import "./record/verification-row.tsp";
import "./record/write-decision.tsp";
import "./report/report.tsp";
import "./rules/compile.tsp";
import "./sdk/describe.tsp";
import "./selection/assess.tsp";
import "./server/contracts-describe.tsp";
import "./server/machine-tools.tsp";
import "./server/project-open.tsp";
import "./solver/analysis.tsp";
import "./store/entities.tsp";
import "./store/features.tsp";
import "./store/intent.tsp";
import "./store/location.tsp";
import "./store/machine-snapshot.tsp";
import "./store/manifest.tsp";
import "./store/one-path-plan.tsp";
import "./store/recovered.tsp";
import "./store/result.tsp";
import "./store/slot-check.tsp";
import "./store/slot.tsp";
import "./tool/audit.tsp";
import "./tool/descriptor.tsp";
import "./tool/provenance.tsp";
import "./tool/registry.tsp";
import "./validation/tools.tsp";
import "./version/parts.tsp";
import "./version/seal.tsp";
import "./version/verify.tsp";
