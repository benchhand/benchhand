// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../record/common.tsp";
import "../store/manifest.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/version/verify/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.1",
      note: """
        `version/verify.schema.json` 0.3.1 names no finding code that M5.7 slice f3 deleted as current behaviour (bead `bhn-am9yq`; PR #1672 review r1, r2). `version.file_changed`, `version.bytes_absent` and `version.symlink` went with the old layout's re-hash of a sealed version, and the published text still named them. The description of `bundle_verdict` no longer cites `version.bytes_absent` or `version.symlink`, the descriptions of the input and the payload mark the old layout's `version.not_sealed`, `version.label_collision` and `version.seal_incomplete` as historical, and the `@@example` of a failing payload is a v8 one, a `zip` check that fails with the `zip.changed` finding and an `entries` check that is `not_assessed` because the call stops at the hash mismatch before it reads the archive, in place of a bundle that failed with `version.file_changed` beside one that wasn't assessed with `version.bytes_absent`. No accepted instance changes and no field or constraint changes. Migration note: none.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `version/verify.schema.json` moves from 0.2.0 to 0.3.0 (design-v8.7 §5 Verify and Reproduce, §9 Binding; bead `bhn-hdcaj.7`, M4.7). `version.verify` gains its v8 body, so its descriptor sets `v8_layout`. Its arguments take a saved version's semver as `version`, beside a sealed label, and `recompose`, true to compose the release's zip again and compare it with the issued one. On a v8 project the payload is `version`, `version_commit`, `checks`, `zip` when the version has a release tag, `untagged` and `findings`; on the old layout it is `bundles` and `findings`, as before. So `bundles` is no longer required; that a payload holds one set or the other is a tool rule. A payload that holds no `bundles` is new, so the change is breaking ("What counts as breaking"), and a 0.x contract takes a minor bump. Migration note: a consumer of the old layout's payload reads it as before; one of a v8 project reads the new keys.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `version/verify.schema.json` (version `0.2.0`) is provisional. Its root, `VersionVerifyInput`, is the arguments of `version.verify`: an optional `version`, a `record/common` `version`, and no other key (spec 003, FR-009 to FR-011 and FR-020; ADR-0026, cut 7; owner decision 2026-12-14, bead bhn-dl6r7). The root carries the `VersionVerifyTool` descriptor: access `read`, stage-gate class `none`, mode `sync`, no key field, phase 3, no flag, and read-only annotations. Its `$defs` hold the payload, `VersionVerifyPayload`, which requires `bundles`, at least one, and `findings`, and refuses any other key. Each bundle requires `path`, a sealed bundle folder (`.benchhand/sealed/versions/<V>` or `.benchhand/sealed/<kind>/<V>/<S>`) or a prototype one where it lies (`hw/versions/<V>` or `hw/checks/<V>/<S>`), and `verdict`: `pass`, `not_assessed` when the storage choice keeps a listed binary's bytes out of the clone (`version.bytes_absent`) and nothing else is wrong, or `fail`. A version that isn't sealed is the envelope's error with `version.not_sealed`, never a payload. With no `version`, the tool verifies the latest sealed version alone, so the `sync` call stays bounded (spec 011, FR-011); a pass over the whole sealed history needs the job path. The order of `bundles`, how a verdict follows from the findings, and the `version.seal_incomplete` finding that fails a version whose label claim is missing are tool rules, not schema rules. Spec 003 owns it. Migration note: none, because no message of this shape existed before.\n
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `version/verify.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Version.Verify;

const VersionVerifyTool: Tool.Descriptor.ToolDescriptor = #{
  name: "version.verify",
  title: "Verify a version",
  description: "Verifies a saved version. On a project that benchhand.toml marks: its manifest against its tree, its machine snapshots, its kept build's identity and outputs, the key of each reused part, and its release: the release tag's build, the issued zip against the tag's zip_sha256 and each entry against the manifest; recompose composes the zip again. Lists every zip of exports/ that no release tag names. On the old layout, re-hashes a sealed version's bundles against their manifest.json. Without version, verifies the latest version only. Changes nothing.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

/** Provisional: the arguments of version.verify, which verifies one version, the named one or else the latest one, and writes nothing (spec 003, FR-009 to FR-011, FR-020; ADR-0026, cut 7; design-v8.7 §5 Verify). The root carries the VersionVerifyTool descriptor, and the payload is VersionVerifyPayload. A project with no version to verify is the envelope's error, never a payload: verify.version_unknown on a v8 project (the old layout's version.not_sealed is historical: no tool emits it since M5.7 slice f3) */
@summary("version.verify arguments, provisional")
@id("https://benchhand.dev/contracts/version/verify.schema.json")
@extension("x-version", "0.3.1")
@extension("x-status", "provisional")
@extension("x-tool", VersionVerifyTool)
@extension("x-tool-payload", VersionVerifyPayload)
model VersionVerifyInput {
  /** The version to verify: a saved version's semver on a v8 project, or a sealed label on the old layout. Absent verifies the latest version alone, which keeps the sync call bounded (spec 011, FR-011) */
  version?: Records.Common.version | Store.Manifest.ManifestSemver;

  /** True composes the release's zip again from its kept build and compares it with the issued zip (design-v8.7 §5 Reproduce); absent or false re-deflates nothing. The old layout has no release and ignores it */
  recompose?: boolean;
}

/** What version.verify found. On the old layout: each bundle it verified, with its verdict, and every finding. That bundles come by version, the version's own bundle first and then its check bundles in path order, that a bundle's verdict follows from its findings, and that the findings hold those of every bundle and those of no bundle, are tool rules, not schema rules (the old layout's version.label_collision and version.seal_incomplete are historical: no tool emits them since M5.7 slice f3). On a v8 project: the version, its commit, each check that applies with its verdict, the release's zip when a release tag names the version, the zips of exports/ that no release tag names, and every finding. That a payload holds the old layout's bundles or the v8 keys version, version_commit, checks and untagged, never both, is a tool rule */
model VersionVerifyPayload {
  /** The old layout: each bundle verified, at least the version's own */
  @minItems(1)
  bundles?: verified_bundle[];

  /** A v8 project: the version verified */
  version?: Store.Manifest.ManifestSemver;

  /** A v8 project: the commit its version tag names */
  version_commit?: Store.Manifest.CommitId;

  /** A v8 project: each check that applies, in this order: manifest and machines always, build and reuse when the version has a kept build ref, release_tag, zip and entries when a release tag names it, and recompose when the call asked for it and a release tag names it. That a check's verdict follows from its findings is a tool rule */
  @maxItems(8)
  checks?: verify_check[];

  /** A v8 project: the release's zip, when a release tag names the version */
  zip?: verify_zip;

  /** A v8 project: each regular file of exports/ named as this project's zips are, <project>-<tag>-<sha8>.zip, that no release tag names, such as a zip an older approval composed (design-v8.7 §5 Release), in name order */
  @maxItems(10000)
  untagged?: zip_name[];

  /** Every finding, in spec 008's order; empty when every bundle or check passes */
  findings: global.Common.Finding.Finding[];
}

/** One check of a v8 version and its verdict: pass; warn, such as zip.encoder_differs; not_assessed, when what it reads isn't in this clone, such as an issued zip that isn't in exports/; or fail, when a finding of error severity is its */
model verify_check {
  check: verify_check_id;
  verdict: verify_verdict;
}

/** What a v8 check verifies. manifest: the version tree's source, inputs and entity documents against its manifest. machines: each machine snapshot against the sha256 its manifest records. build: the kept build's identity and each output against its receipt. reuse: each receipt part row's key recomputed from the version tree and the row's key document. release_tag: the release tag targets the kept build and holds an approval of this version and build. zip: the issued zip in exports/ against the tag's zip_sha256, and its manifest.json against the approval. entries: each payload entry, in the kept build and the version tree and in the issued zip, against the manifest. recompose: the zip composed again against the issued one */
union verify_check_id {
  "manifest",
  "machines",
  "build",
  "reuse",
  "release_tag",
  "zip",
  "entries",
  "recompose",
}

/** A v8 check's verdict */
union verify_verdict {
  "pass",
  "warn",
  "not_assessed",
  "fail",
}

/** The release's zip as its release tag names it: its name in exports/, its sha256, whether this clone's exports/ holds a regular file of that name, and, when the call asked to recompose, the outcome: equal, the same bytes, or encoder_differs, every entry equal and only the deflate bytes differ (a warning). A recomposition that can't run, or whose entries differ, has no recomposed, and its check says why */
model verify_zip {
  name: zip_name;

  @pattern("^[0-9a-f]{64}$")
  sha256: string;

  present: boolean;
  recomposed?: "equal" | "encoder_differs";
}

/** A file name of exports/: one path segment ending in .zip, with no slash, backslash or NUL */
@maxLength(255)
@pattern("^[^/\\\\\\u0000]+\\.zip$")
scalar zip_name extends string;

/** One bundle version.verify hashed against its manifest.json */
model verified_bundle {
  /** The bundle folder, project-relative: .benchhand/sealed/versions/<V> or a check bundle .benchhand/sealed/<kind>/<V>/<S>, or with the record-migration flag on a prototype bundle where it lies, hw/versions/<V> or hw/checks/<V>/<S>. <S> is one path segment with no NUL */
  path:
    @pattern("^(\\.benchhand/sealed|hw)/(versions/v[1-9][0-9]*|[a-z]+/v[1-9][0-9]*/[^/\\\\\\u0000]+)$")
    scalar extends string;

  verdict: bundle_verdict;
}

/** A bundle's verdict: pass, every listed file was hashed and matched and nothing unlisted stands in it; not_assessed, its text matched but the storage choice keeps a listed binary's bytes out of the clone, so that binary wasn't assessed; fail, any other finding on the bundle */
union bundle_verdict {
  "pass",
  "not_assessed",
  "fail",
}

@@example(VersionVerifyInput, #{});
@@example(VersionVerifyInput, #{ version: "v4" });
@@example(VersionVerifyInput, #{ version: "0.1.0", recompose: true });
@@example(
  VersionVerifyPayload,
  #{
    version: "0.1.0",
    version_commit: "1e31bd6c0e3f5a1b2c4d6e8f0a1b3c5d7e9f1a2b",
    checks: #[
      #{ check: "manifest", verdict: "pass" },
      #{ check: "machines", verdict: "pass" },
      #{ check: "build", verdict: "pass" },
      #{ check: "reuse", verdict: "pass" },
      #{ check: "release_tag", verdict: "pass" },
      #{ check: "zip", verdict: "pass" },
      #{ check: "entries", verdict: "pass" },
      #{ check: "recompose", verdict: "warn" }
    ],
    zip: #{
      name: "lamp-fdm-v0.1.0-54d17ce0.zip",
      sha256: "54d17ce0a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c",
      present: true,
      recomposed: "encoder_differs",
    },
    untagged: #["lamp-fdm-v0.1.0-0b7c41aa.zip"],
    findings: #[
      #{
        code: "zip.encoder_differs",
        severity: "warning",
        subject: "0.1.0",
        path: "exports/lamp-fdm-v0.1.0-54d17ce0.zip",
        message: "The zip composed again holds every entry its manifest lists, and its deflate bytes differ from the issued zip's.",
        action: "Nothing to fix: the issued zip and its entries are verified; another zlib gave other deflate bytes.",
      }
    ],
  }
);
@@example(
  VersionVerifyPayload,
  #{
    bundles: #[
      #{ path: ".benchhand/sealed/versions/v4", verdict: "pass" },
      #{ path: ".benchhand/sealed/checks/v4/LMP-0001", verdict: "pass" }
    ],
    findings: #[],
  }
);
@@example(
  VersionVerifyPayload,
  #{
    version: "0.1.0",
    version_commit: "1e31bd6c0e3f5a1b2c4d6e8f0a1b3c5d7e9f1a2b",
    checks: #[
      #{ check: "manifest", verdict: "pass" },
      #{ check: "machines", verdict: "pass" },
      #{ check: "build", verdict: "pass" },
      #{ check: "reuse", verdict: "pass" },
      #{ check: "release_tag", verdict: "pass" },
      #{ check: "zip", verdict: "fail" },
      #{ check: "entries", verdict: "not_assessed" }
    ],
    zip: #{
      name: "lamp-fdm-v0.1.0-54d17ce0.zip",
      sha256: "54d17ce0a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c",
      present: true,
    },
    untagged: #[],
    findings: #[
      #{
        code: "zip.changed",
        severity: "error",
        subject: "0.1.0",
        path: "exports/lamp-fdm-v0.1.0-54d17ce0.zip",
        message: "The zip in exports/ isn't the bytes of the release tag's zip_sha256.",
        action: "Restore the zip from the copy that was issued, or compose the release again.",
      }
    ],
  }
);
