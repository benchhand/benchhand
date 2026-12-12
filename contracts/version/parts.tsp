// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../record/common.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/version/parts/")
namespace Version.Parts;

const VersionPartsTool: Tool.Descriptor.ToolDescriptor = #{
  name: "version.parts",
  title: "Parts of a sealed version",
  description: "Lists the parts of a sealed version: each part's PN, `rev`, model source sha256 and the outputs built for it, then the assembly-wide outputs, with whether each output's bytes are present. Needs a sealed version. Without a `version` it reads the latest one, and it refuses while that label has an unresolved collision.",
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

/** Provisional: the arguments of version.parts, which reads a sealed version and writes nothing (spec 003, FR-054). Without version it reads the latest sealed version; with pn it reads that one part. The root carries the VersionPartsTool descriptor, and the payload is VersionPartsPayload */
@summary("version.parts arguments, provisional")
@id("https://benchhand.github.io/benchhand/contracts/version/parts.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension("x-tool", VersionPartsTool)
@extension("x-tool-payload", VersionPartsPayload)
model VersionPartsInput {
  /** The sealed version to read; absent reads the latest one */
  version?: Records.Common.version;

  /** The one part to read; absent reads every part and the assembly-wide outputs */
  pn?: Records.Common.pn;
}

/** The parts of a sealed version, each with the outputs built for it, then the outputs that no part lists. A prototype version, read where it lies under hw/versions/ with the record-migration flag on (FR-005), has no build digest, and its parts have empty outputs (FR-050). That each output is a files key of the version's manifest.json, that a part's outputs are its build.json outputs, that a prototype version's parts have empty outputs, and that assembly_outputs is absent exactly when the call gave a pn, are tool rules, not schema rules */
@extension(
  "if",
  #{
    properties: #{ path: #{ pattern: "^\\.benchhand/" } },
    required: #["path"],
  }
)
@extension("then", #{ required: #["build_digest"] })
@extension("else", #{ not: #{ required: #["build_digest"] } })
model VersionPartsPayload {
  /** The sealed version's label */
  version: Records.Common.version;

  /** The sealed version folder, project-relative: .benchhand/sealed/versions/<V>, or a prototype version's hw/versions/<V> */
  path: readable_version_folder;

  /** The version digest: the sha256 of the raw bytes of the version's manifest.json */
  manifest_sha256: Records.Common.sha256;

  /** The build digest of the staged build the version sealed; absent exactly for a prototype version, whose manifest names none */
  build_digest?: Records.Common.sha256;

  /** The version's parts, or the one part the call named; empty when the version has none */
  parts: sealed_part[];

  /** The outputs that no part lists; absent when the call gave a pn */
  assembly_outputs?: part_output[];
}

/** One part of a sealed version */
model sealed_part {
  pn: Records.Common.pn;

  /** The part's revision when the version was sealed */
  rev?: Records.Common.revision;

  /** sha256 of the model source the build read */
  source_sha256?: Records.Common.sha256;

  /** The outputs built for the part; empty for a prototype version's part */
  outputs: part_output[];
}

/** One output of a sealed version */
model part_output {
  /** The output's path within the version folder, under build/ */
  path: version_output_path;

  /** sha256 of the output's bytes, as the version's manifest.json records it */
  sha256: Records.Common.sha256;

  /** Whether the bytes are in this clone; false when the storage choice keeps them out of it */
  present: boolean;
}

/** A sealed version folder: .benchhand/sealed/versions/<V>. The folder a seal writes */
@pattern("^\\.benchhand/sealed/versions/v[1-9][0-9]*$")
scalar version_folder extends string;

/** A version folder version.parts reads: a sealed one, .benchhand/sealed/versions/<V>, or a prototype one read where it lies, hw/versions/<V> (FR-005) */
@pattern("^(\\.benchhand/sealed|hw)/versions/v[1-9][0-9]*$")
scalar readable_version_folder extends string;

/** A path within a version folder, under build/, with / separators, no NUL and no .. anywhere */
@pattern("^build/[^/\\\\\\u0000][^\\\\\\u0000]*$")
@extension("not", #{ pattern: "\\.\\." })
scalar version_output_path extends string;

@@example(VersionPartsInput, #{});
@@example(VersionPartsInput, #{ version: "v4", pn: "LMP-0001" });
@@example(
  VersionPartsPayload,
  #{
    version: "v4",
    path: ".benchhand/sealed/versions/v4",
    manifest_sha256: "9f2c4e1a7b3d5f6e8091a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f7",
    build_digest: "6b1d0e2f3a4c5b6d7e8f9a0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f7a8b9c0d",
    parts: #[
      #{
        pn: "LMP-0001",
        rev: "X2",
        source_sha256: "3333333333333333333333333333333333333333333333333333333333333333",
        outputs: #[
          #{
            path: "build/parts/LMP-0001.step",
            sha256: "4444444444444444444444444444444444444444444444444444444444444444",
            present: false,
          }
        ],
      }
    ],
    assembly_outputs: #[
      #{
        path: "build/assembly.step",
        sha256: "5555555555555555555555555555555555555555555555555555555555555555",
        present: true,
      }
    ],
  }
);
@@example(
  VersionPartsPayload,
  #{
    version: "v1",
    path: ".benchhand/sealed/versions/v1",
    manifest_sha256: "0a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f9",
    build_digest: "f9e8d7c6b5a40312f9e8d7c6b5a40312f9e8d7c6b5a40312f9e8d7c6b5a40312",
    parts: #[#{ pn: "LMP-0001", rev: "X1", outputs: #[] }],
  }
);
@@example(
  VersionPartsPayload,
  #{
    version: "v1",
    path: "hw/versions/v1",
    manifest_sha256: "1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f7a8b9c0d1e2f3a4b5c6d7e8f9a0b1c2d",
    parts: #[#{ pn: "LMP-0001", rev: "X1", outputs: #[] }],
  }
);
