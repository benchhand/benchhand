// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The version manifest, .benchhand/version/manifest.json in every version commit (design-v8.7 §3, manifest.json;
// §2, part revision; bead bhn-gp6tx.5). Its bytes are RFC 8785 canonical JSON. M2.4 derives the parser, the inputs
// and the part revisions; the named save (M2.8) fills the version and its line edges.

import "@typespec/json-schema";
import "../provider/protocol.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/manifest/")
namespace Store.Manifest;

/** Provisional: the manifest of one version, benchhand.version/2. It binds the version to its project, names the TOML parser that read the source, gives the sha256 of every [build.inputs] file, and gives each part's revision. The object is closed (design-v8.7 §3) */
@summary("VersionManifest")
@id("https://benchhand.dev/contracts/store/manifest.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model VersionManifest {
  format: "benchhand.version/2";

  /** The project id, the ULID of benchhand.toml [project] id */
  @pattern("^[0-9A-HJKMNP-TV-Z]{26}$")
  project_id: string;

  /** The version's semver, without the tag prefix */
  version: string;

  /** The version this one follows on its line; absent on a line's first version */
  previous?: LineEdge;

  /** The version a merge version joins into its line; absent on any other version */
  merged?: LineEdge;

  parser: Parser;

  /** Every [build.inputs] entry of benchhand.toml, by input name, with the sha256 of its file's bytes */
  inputs: Record<VersionInput>;

  /** Every part, by PN, with its revision */
  parts: Record<PartRevision>;
}

/** A line edge: a version by name and by the commit it is */
model LineEdge {
  version: string;
  version_commit: CommitId;
}

/** A git commit id: SHA-1 (40 hex digits) or SHA-256 (64) */
@pattern("^[0-9a-f]{40}([0-9a-f]{24})?$")
scalar CommitId extends string;

/** The TOML parser that read the version's source. tomllib is part of Python, so its version is the interpreter's */
model Parser {
  name: "tomllib";
  version: string;
}

/** One [build.inputs] file: its project-relative path and the sha256 of its bytes */
model VersionInput {
  path: string;
  sha256: Provider.Protocol.Sha256;
}

/** A part's revision: the sha256 of the RFC 8785 bytes of {files, inputs}. files holds every source file under parts/<PN>/ and lib/ by project-relative path, and inputs every [build.inputs] file the part binds in its [inputs] table, by input name, each with the sha256 of its bytes. A binding to a name that [build.inputs] lacks binds no file (design-v8.7 §2) */
model PartRevision {
  revision: Provider.Protocol.Sha256;
  files: Record<Provider.Protocol.Sha256>;
  inputs: Record<Provider.Protocol.Sha256>;
}

@@example(
  VersionManifest,
  #{
    format: "benchhand.version/2",
    project_id: "01JH0000000000000000000000",
    version: "0.2.0",
    previous: #{
      version: "0.1.0",
      version_commit: "4b825dc642cb6eb9a060e54bf8d69288fbee4904",
    },
    parser: #{ name: "tomllib", version: "3.12.8" },
    inputs: #{
      font: #{
        path: "assets/fonts/base-engraving.ttf",
        sha256: "0854c321d7b5270dde084b908806a78f8f201ee929cf9316f75bf9a30ec8922a",
      },
    },
    parts: #{
      `LMP-0001`: #{
        revision: "5d6b2c1f0a9e8d7c6b5a49382716f5e4d3c2b1a09f8e7d6c5b4a392817f6e5d4",
        files: #{
          `parts/LMP-0001/model.py`: "9a1f3c5e7b9d1f3a5c7e9b1d3f5a7c9e1b3d5f7a9c1e3b5d7f9a1c3e5b7d9f1a",
          `parts/LMP-0001/part.toml`: "3e2d1c0b9a8f7e6d5c4b3a291807f6e5d4c3b2a1908f7e6d5c4b3a2918070f6e",
        },
        inputs: #{
          font: "0854c321d7b5270dde084b908806a78f8f201ee929cf9316f75bf9a30ec8922a",
        },
      },
    },
  }
);
