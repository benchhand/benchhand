// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../record/common.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/version/verify/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `version/verify.schema.json` (version `0.2.0`) is provisional. Its root, `VersionVerifyInput`, is the arguments of `version.verify`: an optional `version`, a `record/common` `version`, and no other key (spec 003, FR-009 to FR-011 and FR-020; ADR-0026, cut 7; owner decision 2026-12-14, bead bhn-dl6r7). The root carries the `VersionVerifyTool` descriptor: access `read`, stage-gate class `none`, mode `sync`, no key field, phase 3, no flag, and read-only annotations. Its `$defs` hold the payload, `VersionVerifyPayload`, which requires `bundles`, at least one, and `findings`, and refuses any other key. Each bundle requires `path`, a sealed bundle folder (`.benchhand/sealed/versions/<V>` or `.benchhand/sealed/<kind>/<V>/<S>`) or a prototype one where it lies (`hw/versions/<V>` or `hw/checks/<V>/<S>`), and `verdict`: `pass`, `not_assessed` when the storage choice keeps a listed binary's bytes out of the clone (`version.bytes_absent`) and nothing else is wrong, or `fail`. A version that isn't sealed is the envelope's error with `version.not_sealed`, never a payload. With no `version`, the tool verifies the latest sealed version alone, so the `sync` call stays bounded (spec 011, FR-011); a pass over the whole sealed history needs the job path. The order of `bundles`, how a verdict follows from the findings, and the `version.seal_incomplete` finding that fails a version whose label claim is missing are tool rules, not schema rules. Spec 003 owns it. Migration note: none, because no message of this shape existed before.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `version/verify.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Version.Verify;

const VersionVerifyTool: Tool.Descriptor.ToolDescriptor = #{
  name: "version.verify",
  title: "Verify sealed versions",
  description: "Re-hashes every file of a sealed version's bundles, its check bundles among them, against each bundle's manifest.json, and returns each bundle's verdict and the findings. Without `version`, verifies the latest sealed version only, so the call stays synchronous; name each older version to verify it. A version whose label claim is missing fails. Needs a sealed version. Changes nothing.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

/** Provisional: the arguments of version.verify, which re-hashes the sealed bundles of one version, the named one or else the latest sealed one, and writes nothing (spec 003, FR-009 to FR-011, FR-020; ADR-0026, cut 7). The root carries the VersionVerifyTool descriptor, and the payload is VersionVerifyPayload. A project with no version to verify, or a version that isn't sealed, is the envelope's error with the finding version.not_sealed, never a payload */
@summary("version.verify arguments, provisional")
@id("https://benchhand.dev/contracts/version/verify.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension("x-tool", VersionVerifyTool)
@extension("x-tool-payload", VersionVerifyPayload)
model VersionVerifyInput {
  /** The sealed version to verify; absent verifies the latest sealed version alone, which keeps the sync call bounded (spec 011, FR-011) */
  version?: Records.Common.version;
}

/** What version.verify found: each bundle it verified, with its verdict, and every finding. That bundles come by version, the version's own bundle first and then its check bundles in path order, that a bundle's verdict follows from its findings, and that the findings hold those of every bundle and those of no bundle, such as a version.label_collision or the version.seal_incomplete of a version whose label claim is missing, are tool rules, not schema rules */
model VersionVerifyPayload {
  /** Each bundle verified, at least the version's own */
  @minItems(1)
  bundles: verified_bundle[];

  /** Every finding, in spec 008's order; empty when every bundle passes */
  findings: global.Common.Finding.Finding[];
}

/** One bundle version.verify hashed against its manifest.json */
model verified_bundle {
  /** The bundle folder, project-relative: .benchhand/sealed/versions/<V> or a check bundle .benchhand/sealed/<kind>/<V>/<S>, or with the record-migration flag on a prototype bundle where it lies, hw/versions/<V> or hw/checks/<V>/<S>. <S> is one path segment with no NUL */
  path:
    @pattern("^(\\.benchhand/sealed|hw)/(versions/v[1-9][0-9]*|[a-z]+/v[1-9][0-9]*/[^/\\\\\\u0000]+)$")
    scalar extends string;

  verdict: bundle_verdict;
}

/** A bundle's verdict: pass, every listed file was hashed and matched and nothing unlisted stands in it; not_assessed, its text matched but the storage choice keeps a listed binary's bytes out of the clone (version.bytes_absent), so that binary wasn't assessed; fail, any other finding on the bundle, version.symlink among them when the bundle folder is reached through a link */
union bundle_verdict {
  "pass",
  "not_assessed",
  "fail",
}

@@example(VersionVerifyInput, #{});
@@example(VersionVerifyInput, #{ version: "v4" });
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
    bundles: #[
      #{ path: ".benchhand/sealed/versions/v4", verdict: "fail" },
      #{ path: ".benchhand/sealed/versions/v5", verdict: "not_assessed" }
    ],
    findings: #[
      #{
        code: "version.file_changed",
        severity: "error",
        subject: ".benchhand/sealed/versions/v4",
        path: ".benchhand/sealed/versions/v4/build/metrics.json",
        message: "build/metrics.json changed after it was sealed.",
        action: "Restore the bundle from a copy or a Git checkout.",
      },
      #{
        code: "version.bytes_absent",
        severity: "info",
        subject: ".benchhand/sealed/versions/v5",
        path: ".benchhand/sealed/versions/v5/build/arm.step",
        message: "build/arm.step is a binary this clone doesn't hold, so it wasn't assessed.",
        action: "Fetch the binaries, or build the version again.",
      }
    ],
  }
);
