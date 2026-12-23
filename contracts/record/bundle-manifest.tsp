// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../common/check.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/bundle-manifest/")
@extension(
  "x-history",
  #[
    #{
      version: "3.0.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/bundle-manifest.schema.json` moves from 2.1.0 to 3.0.0.
        """,
    },
    #{
      version: "2.1.0",
      note: """
        `record/bundle-manifest.schema.json` 2.1.0 adds the optional `carried` (bhn-grlr9; owner decision, 2026-12-14; spec 003, FR-060 and FR-009). It is a version manifest's list of the check bundles the seal carried into the version, each a `carried_bundle` of `kind` (never `versions`) and `subject`. The list is durable: the seal intent that listed them is removed by the seal's cleanup, so before this field nothing recorded which check bundles a completed version held, and `version.verify` could not report a check folder that was removed. The field is optional, so the change is additive and raises the minor version. Migration note: none for stored manifests; a version sealed before it lists none, and `version.verify` verifies the check folders that stand under it, as before.
        """,
    },
    #{
      version: "2.0.0",
      note: """
        `record/bundle-manifest.schema.json` 2.0.0 lets `version_manifest_sha256` be `null` on a manifest without `kind` (bhn-ypzt). The prototype's publisher writes `null` for a bundle bound to no version: `_version_sha` returns `None` when the layout params carry no `V` (cad-agent 412b5d9, `skills/cad-record/scripts/layout.py:982-984`, written at `:1071`), and the only such layout is `concept.screenshot`, at `hw/concept/screenshots/{SCENE_SHA}/{CAPTURE_SHA}`. 1.2.1 refused that manifest, so the evidence reader refused a prototype project's concept screenshot bundle. The property is now an `anyOf` of the same `sha256` `$ref` and `null`, and the `then` of the existing `if` on `kind` adds `version_manifest_sha256: {"type": "string"}`, so a manifest that names its `kind` is still refused `null`. The field stays optional, as before, because a version manifest and a staged result carry none.
        
        The change only widens what 1.2.1 accepted, so it is a minor change in fact, and the major version announces a false positive. The breaking-change check against `main` reports `/properties/version_manifest_sha256/anyOf/0` as `schema-constrained`, because it compares the old bare `$ref` with the first `anyOf` branch as if that branch were new. A plain widening to `sha256 | null` with no `then` property gets the same report, which was tried first and dropped. Lead ruling (this bead) takes a major version instead of a checker allowance, as for `calibration` below. Migration note: none for stored manifests. The generated `BenchhandSealedBundleManifestManifestJson.version_manifest_sha256` is now `str | None`, so a consumer that reads it must take `null`.
        """,
    },
    #{
      version: "1.2.1",
      note: """
        `record/bundle-manifest.schema.json` 1.2.1 also keeps the `path` of a manifest without `kind` to what it accepted before. That arm referred to `Common.project_path`, which now accepts `design/`, but a manifest without `kind` is a prototype bundle, and benchhand writes no bundle under `design/` (spec 003, FR-001). The arm now refers to its own `legacy_bundle_path`, with the pattern `^hw/[^\\\\]+$` and the `not` on a `.` or `..` segment: the rule `Common.project_path` had in 1.4.0. The breaking-change check against `main` reports `/properties/path/anyOf/1/$ref` as `ref-changed`, because it reports any changed `$ref` target. The set of accepted paths is unchanged, so only the patch version goes up. Migration note: none.
        
        The record folder rename from `hw/` to `design/` (spec 003, FR-001) changed the descriptions, summaries and `@@example` values that named `hw/`, in every other contract that did. Each of these files raised its patch version once: `common/finding`, `env/setup`, `envelope/envelope`, `flow/activation`, `flow/migration`, `flow/view`, `provider/protocol`, `tool/audit`, `tool/provenance`, and under `record/` the `assembly`, `bom-row`, `bundle-manifest`, `decision`, `drawing`, `evidence-assessment`, `interfaces`, `manufacturing-capabilities`, `manufacturing-check-result`, `manufacturing-evidence`, `manufacturing-findings`, `manufacturing-guideline`, `manufacturing-materials`, `manufacturing-selection`, `part`, `policy`, `product`, `requirements`, `trial` and `verification-row` contracts. No accepted instance changed. The generated Python models take their class names from the summaries, so `BenchhandProductRecordHwProductYaml` is now `BenchhandProductRecordDesignProductYaml`, and the same holds for every record document model. An example that shows a prototype value keeps `hw/`. These are a sealed bundle or a producer bundle in a prototype project (`decision`, `evidence-assessment` and `manufacturing-findings`), and the descriptions that name a legacy `hw/` path (`bundle-manifest`, `manufacturing-findings` and `trial`). A sealed path in a description moved to `.benchhand/sealed/` (`evidence-assessment`, `manufacturing-check-result` and `envelope`). Migration note: none for instances. Code that imports a generated record model by its class name takes the new name.
        """,
    },
    #{
      version: "1.2.0",
      note: """
        `record/bundle-manifest.schema.json` 1.2.0 adds the optional `check`, the check id that the bundle's run ran as (spec 001, FR-017 and FR-072). It refers to `common/check`'s `check_id`. The engine writes it when the check runs. It decides between checks whose pinned identities the bundle matches, such as `fea.all_cases` and `fea.stale_cases`. A bundle without it that matches several checks is attributed to none, so its failure fails closed. The field is optional, so the change is additive and raises the minor version. The breaking-change check against `main` reports no breaking change. Migration note: none.
        """,
    },
    #{
      version: "1.1.0",
      note: """
        `record/bundle-manifest.schema.json` 1.1.0 adds the optional boolean `expected_when_run` (spec 001, FR-017 as amended on 2026-11-30 (H-4), and FR-072). The field is optional, so the change is additive and raises the minor version. Migration note: none.
        
        - `true` means that the pinned check list expected the bundle's check for the version, under the profile in force when the check ran. The engine writes the field at run time, never at read time, so a later profile change can't clear the failure.
        - `false` marks a diagnostic that no check expected when it ran, so its failure doesn't make the version ineligible for good. If the profile in force later expects a check that the bundle matches, the bundle's result still counts toward that check.
        - An absent value means expected. A bundle sealed before 1.1.0 has no record, and reading it as a diagnostic would let a missing field clear a failure. Read as expected, its failed applicable result keeps the version ineligible, which fails closed.
        """,
    },
    #{
      version: "1.0.0",
      note: """
        `record/bundle-manifest.schema.json` 1.0.0 completes the sealed bundle manifest (spec 003, FR-006, FR-007, FR-015, FR-054 and FR-055). The contract is complete, so its version is `1.0.0`. The breaking-change check against `main` reports no unannounced breaking change. It does flag two changes: `/if` as `constraint-added` and `/then` as `schema-constrained`, the rule that a manifest naming its `kind` uses a `.benchhand/sealed/` path. The major bump to `1.0.0` announces them. That report proves no compatibility for the new fields: the 0.1.0 object accepted any other key, and the check doesn't compare a new optional property of such an object. Two tests stand in for the proof: a prototype version manifest from `reference/`, and a bundle manifest built the way the prototype's publisher writes one, each validate. It gains these optional fields:
        
        - `path`, the bundle's own path. A manifest that names its `kind` is a new bundle, and its path must be under `.benchhand/sealed/`. A manifest without `kind` is a prototype manifest, and its path may also be the `hw/` path the prototype's publisher wrote, such as `hw/renders/v1/assembly`. The schema states this as a union of the two path forms and an `if` on `kind`.
        - `kind`, the union `BundleKind` of FR-006's nine kinds
        - `version`, `build_digest`, `inputs` and `binaries`
        - Each part's `rev` and `outputs`. An output is a path relative to `build/`. An output that no part lists belongs to the whole assembly.
        
        The descriptions keep two digests apart (FR-059). The version digest is the sha256 of the raw bytes of a version's `manifest.json`, which `version_manifest_sha256` holds. The build digest is the sha256 of the staged build's `build.json` in RFC 8785 canonical JSON, which `build_digest` holds. That each `binaries` entry and each part's output names a file of the bundle is a tool rule, not a schema rule.
        
        A `not` refuses an output that starts with `build/` or holds `..` anywhere, as a segment or inside a name such as `parts/gear..rev.step`. The published schema and the Ajv validator carry it, and the generated Python model carries only the pattern, so a reader checks a manifest with `benchhand_contracts.violations`. The root Python model's name follows the new title: `BenchhandSealedBundleManifestManifestJson`, where it was `BenchhandSealedDirectoryManifestManifestJsonProvisional`. No code in this repository used the old name. Every consumer validates the raw document with `benchhand_contracts.violations` at each read and write boundary (ADR-0017), and the staged build manifest follows the same rule. Migration note: none. A prototype manifest under `hw/` validates unchanged.
        """,
    }
  ]
)
namespace Records.BundleManifest;

/** The manifest.json of a sealed bundle under .benchhand/sealed/<kind>/, a version (.benchhand/sealed/versions/<V>/) or a version-bound bundle such as .benchhand/sealed/checks/<V>/<S>/, and of a staged result beside a staged build. A version is identified by its version digest, the sha256 of the raw bytes of this file. That digest is a different value from the build digest, the sha256 of the staged build's build.json in RFC 8785 canonical JSON, even for the copy of build.json a version holds. Every key apart from files is optional, and every other key is accepted unread, so a prototype manifest under hw/ still validates. kind tells the two apart: a manifest that names its kind is a new bundle, and its path must be under .benchhand/sealed/. A manifest without kind is a prototype manifest, and its path may be the hw/ path the prototype's publisher wrote, and only such a path, and only such a manifest may carry a null version_manifest_sha256. That each binaries entry and each part's output names a file of the bundle is a tool rule, not a schema rule */
@summary("benchhand sealed bundle manifest (manifest.json)")
@id("https://benchhand.dev/contracts/record/bundle-manifest.schema.json")
@extension("x-version", "3.0.0")
@extension("if", #{ required: #["kind"] })
@extension(
  "then",
  #{
    properties: #{
      path: #{ $ref: "#/$defs/sealed_bundle_path" },
      version_manifest_sha256: #{ type: "string" },
    },
  }
)
model BundleManifest {
  /** sha256 of every file the bundle holds apart from manifest.json, by its path relative to the bundle */
  files: Record<Common.sha256>;

  /** The bundle's own project-relative path: under .benchhand/sealed/, such as .benchhand/sealed/checks/v4/LMP-0001, or the hw/ path of a prototype manifest, such as hw/renders/v1/assembly. A manifest that names its kind must use the .benchhand/sealed/ form. Every new bundle names its path; only a prototype version manifest and a staged result omit it */
  path?: sealed_bundle_path | legacy_bundle_path;

  /** The bundle's kind: the directory under .benchhand/sealed/ that holds it */
  kind?: BundleKind;

  /** The version label the bundle belongs to */
  version?: Common.version;

  /** The build digest of the staged build the bundle sealed or ran against: the sha256 of its build.json in RFC 8785 canonical JSON. It is never the version digest */
  build_digest?: Common.sha256;

  /** sha256 of each other input a check or analysis read, by its project-relative path */
  inputs?: Record<Common.sha256>;

  /** The keys of files that are generated object-store binaries, which a clone may lack. Each must be a key of files and never a path under record/: a tool rule, not a schema rule */
  @uniqueItems
  binaries?: string[];

  /** A version-bound bundle's binding to its version: the version digest, the sha256 of the raw bytes of .benchhand/sealed/versions/<V>/manifest.json. It is never the build digest. The prototype's publisher wrote null for a bundle bound to no version, such as a concept screenshot, so the schema accepts null; a manifest that names its kind never carries null */
  version_manifest_sha256?: Common.sha256 | null;

  /** A version's parts, by PN */
  parts?: Record<version_part>;

  /** A version manifest's list of the check bundles the seal carried into the version, each by kind and subject, sealed as .benchhand/sealed/<kind>/<V>/<S>/. It is the durable list that `version.verify` checks against, so a check folder removed from a completed version is reported. The seal writes it when it assembles the version, and the version digest covers it. Absent on a prototype manifest and on any manifest of another kind than versions; empty when the seal carried none. That it is sorted by kind, then subject, names each pair once, and only a versions manifest carries it, is a tool rule, not a schema rule */
  @uniqueItems
  carried?: carried_bundle[];

  /** A version-bound bundle's record of whether the check that produced it was expected for the version when it ran: true when the pinned check list selected it under the profile in force, false for a diagnostic that no freeze or issue expected. The engine writes it when the check runs and never at read time. An absent value counts as expected, so a failure of a bundle that predates the field keeps its version ineligible (spec 001, FR-017 and FR-072) */
  expected_when_run?: boolean;

  /** A version-bound bundle's record of the check id the run ran as. It decides between checks whose pinned identities the bundle matches, such as fea.all_cases and fea.stale_cases. The engine writes it when the check runs. A bundle without it that matches several checks is attributed to none of them, so its failure fails closed (spec 001, FR-017 and FR-072) */
  check?: global.Common.Check.check_id;

  ...Record<unknown>;
}

/** One check bundle a version carries, by the kind and subject of its sealed path .benchhand/sealed/<kind>/<V>/<S> */
model carried_bundle {
  /** The check's bundle kind. A version is never a carried check, so the kind is never versions */
  @extension("not", #{ `const`: "versions" })
  kind: BundleKind;

  /** The check's subject, the <S> folder of its sealed path, such as LMP-0001 */
  subject: bundle_subject;
}

/** One path segment: no /, \ or NUL, and never . or .. */
@minLength(1)
@pattern("^[^/\\\\\\u0000]+$")
@extension("not", #{ pattern: "^\\.{1,2}$" })
scalar bundle_subject extends string;

/** The directory under .benchhand/sealed/ that holds a kind of bundle */
union BundleKind {
  "versions",
  "checks",
  "analysis",
  "motion",
  "drawings",
  "renders",
  "captures",
  "concept",
  "docsets",
}

/** A new bundle's project-relative path, under .benchhand/sealed/, with no . or .. segment */
@pattern("^\\.benchhand/sealed/[^\\\\]+$")
@extension("not", #{ pattern: "/\\.{1,2}(/|$)" })
scalar sealed_bundle_path extends string;

/** A prototype bundle's project-relative path, under the prototype's hw/ folder, with no . or .. segment. It is the rule Common.project_path had before the record folder became design/, so a manifest without kind never names a design/ path: benchhand writes no bundle there (spec 003, FR-001, FR-005) */
@pattern("^hw/[^\\\\]+$")
@extension("not", #{ pattern: "/\\.{1,2}(/|$)" })
scalar legacy_bundle_path extends string;

/** A path relative to build/, with / separators and no .. anywhere, as a segment or inside a name. It never starts with build/: in a version's manifest.json, the files key of the output build/parts/LMP-0001.step is build/ followed by the path parts/LMP-0001.step */
@minLength(1)
@pattern("^[^/\\\\][^\\\\]*$")
@extension("not", #{ pattern: "\\.\\.|^build/" })
scalar build_output_path extends string;

/** One built part of a version or a staged build */
model version_part {
  /** sha256 of the model source the build read */
  source_sha256?: Common.sha256;

  /** The part's revision when the version was sealed */
  rev?: Common.revision;

  /** The outputs that belong to the part, by path relative to build/. In a version's manifest.json each is the files key under build/, and in build.json each is a key of outputs. An output that no part lists is assembly-wide */
  @uniqueItems
  outputs?: build_output_path[];

  ...Record<unknown>;
}

@@example(
  BundleManifest,
  #{
    files: #{
      `result.json`: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    },
    version_manifest_sha256: "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  }
);
@@example(
  BundleManifest,
  #{
    files: #{
      `record/product.yaml`: "1111111111111111111111111111111111111111111111111111111111111111",
      `record/parts/LMP-0001/part.yaml`: "2222222222222222222222222222222222222222222222222222222222222222",
      `record/parts/LMP-0001/model.py`: "3333333333333333333333333333333333333333333333333333333333333333",
      `build/parts/LMP-0001.step`: "4444444444444444444444444444444444444444444444444444444444444444",
      `build/assembly.step`: "5555555555555555555555555555555555555555555555555555555555555555",
      `build.json`: "6666666666666666666666666666666666666666666666666666666666666666",
    },
    path: ".benchhand/sealed/versions/v4",
    kind: "versions",
    version: "v4",
    build_digest: "7777777777777777777777777777777777777777777777777777777777777777",
    binaries: #["build/parts/LMP-0001.step", "build/assembly.step"],
    parts: #{
      `LMP-0001`: #{
        source_sha256: "3333333333333333333333333333333333333333333333333333333333333333",
        rev: "X2",
        outputs: #["parts/LMP-0001.step"],
      },
    },
    carried: #[
      #{ kind: "analysis", subject: "assembly" },
      #{ kind: "checks", subject: "LMP-0001" }
    ],
  }
);
@@example(
  BundleManifest,
  #{
    files: #{
      `result.json`: "8888888888888888888888888888888888888888888888888888888888888888",
    },
    path: ".benchhand/sealed/checks/v4/LMP-0001",
    kind: "checks",
    version: "v4",
    build_digest: "7777777777777777777777777777777777777777777777777777777777777777",
    inputs: #{
      `design/manufacturing/capabilities.yaml`: "9999999999999999999999999999999999999999999999999999999999999999",
    },
    version_manifest_sha256: "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc",
    expected_when_run: true,
    check: "static.changed_only",
  }
);
