// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The version manifest, .benchhand/version/manifest.json in every version commit (design-v8.7 §3, manifest.json, and
// §2, part revision; design-v4 §3, manifest.json, and §2, part revision is derived; bead bhn-gp6tx.5). Its bytes are
// RFC 8785 canonical JSON. It holds v4's fields plus project_id and inputs, and its previous and merged are line
// edges. M2.4 derives the parser, source, inputs, part revisions and entities_sha256; the machine snapshot (M2.5)
// gives machines, the suggester (M2.6) the bump, and the named save (M2.8) the rest.

import "@typespec/json-schema";
import "../jobs/job.tsp";
import "../project/shared.tsp";
import "../provider/protocol.tsp";
import "./location.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/manifest/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `store/manifest.schema.json` (version `0.1.0`) is provisional and new. Its root, `VersionManifest`, is a version's `.benchhand/version/manifest.json`, format `benchhand.version/2`, in RFC 8785 bytes (design-v8.7 §§2, 3, with design-v4 §§2, 3; bead `bhn-gp6tx.5`). It holds v4's fields plus v8's:
        
        - `version`: the semver without the tag prefix.
        - `line`: `main` or the variant.
        - `previous`, and `merged` on a merge version: line edges `{version, version_commit}`.
        - `bump {suggested, chosen, reasons}`: present exactly when `previous` is.
        - `message`.
        - `author`: `user` or `agent`.
        - `created_at`: in UTC.
        - `project`: the project folder's path in the repository.
        - `project_id`: the project's ULID.
        - `parser`: the TOML parser that read the source, `tomllib` and the interpreter's version.
        - `source`: every captured file's sha256.
        - `inputs`: every `[build.inputs]` entry with its path and sha256.
        - `parts`: each part's `{source_sha256, rev}`. `source_sha256` covers its files under `parts/<PN>/` and `lib/` and the inputs it binds. `rev` starts at `A`, keeps its letter while the hash matches that of `previous`, and advances when it changes (`Z` to `AA`).
        - `machines`: each machine snapshot's sha256.
        - `entities_sha256`: over every entity document's sha256.
        
        The object is closed. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.Manifest;

/** Provisional: the manifest of one version, benchhand.version/2. It binds the version to its project and its line, records how the save named it and who saved it, names the TOML parser that read the source, and gives the sha256 of every source file, every [build.inputs] file, every machine snapshot and the entity documents, so verify and the zip never rely on git's SHA-1. bump is there exactly when previous is: a line's first version has nothing to compare with. merged needs previous. The object is closed (design-v8.7 §3; design-v4 §3) */
@summary("VersionManifest")
@id("https://benchhand.dev/contracts/store/manifest.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension(
  "dependentRequired",
  #{ previous: #["bump"], bump: #["previous"], merged: #["previous"] }
)
model VersionManifest {
  format: "benchhand.version/2";

  /** The version's semver, without the tag prefix */
  version: ManifestSemver;

  /** The line the version is on: main for the mainline, else the variant's name, one semver identifier that isn't all digits */
  @pattern("^[0-9A-Za-z-]*[A-Za-z-][0-9A-Za-z-]*$")
  line: string;

  /** The version this one follows on its line; absent on the line's first version */
  previous?: LineEdge;

  /** The version a merge version joins into its line; absent on any other version */
  merged?: LineEdge;

  bump?: ManifestBump;

  /** The save's message, as the version commit's message carries it after benchhand: <pfx><semver>: */
  @minLength(1)
  message: string;

  /** Who asked for the save */
  author: ManifestAuthor;

  /** When the save made the version, in UTC */
  created_at: Jobs.Job.UtcTimestamp;

  /** The project folder's path in the repository, / separated, or . for its root */
  project: Store.Location.WorktreeRelativePath | ".";

  /** The project id, the ULID of benchhand.toml [project] id */
  @pattern("^[0-9A-HJKMNP-TV-Z]{26}$")
  project_id: string;

  parser: Parser;

  /** Every captured source file, by its project-relative path, with the sha256 of its bytes. An absent path has no entry */
  source: Record<Provider.Protocol.Sha256>;

  /** Every [build.inputs] entry of benchhand.toml, by input name, with the sha256 of its file's bytes */
  inputs: Record<VersionInput>;

  /** Every part, by PN, with its source hash and revision */
  parts: Record<PartRevision>;

  /** The sha256 of the bytes of each machine snapshot, .benchhand/version/machines/<process>.json, by process id */
  @extension("propertyNames", Project.Shared.ProjectProcessId)
  machines: Record<Provider.Protocol.Sha256>;

  /** The sha256 of the RFC 8785 bytes of {path: sha256}, one entry for each entity document, by its path below .benchhand/version/entities/ (requirement/REQ-001.json) with the sha256 of its bytes */
  entities_sha256: Provider.Protocol.Sha256;
}

/** A semver 2.0.0 version without build metadata, which semver precedence ignores: a variant's version carries its pre-release suffix, <core>-<variant>.N */
@pattern("^(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)(-(0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)(\\.(0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*))*)?$")
scalar ManifestSemver extends string;

/** A line edge: a version by name and by the commit it is */
model LineEdge {
  version: ManifestSemver;
  version_commit: CommitId;
}

/** A git commit id: SHA-1 (40 hex digits) or SHA-256 (64) */
@pattern("^[0-9a-f]{40}([0-9a-f]{24})?$")
scalar CommitId extends string;

/** How the save named the version: the bump the entity diff against previous suggested, the bump the chosen version is, and the reasons for the suggestion */
model ManifestBump {
  suggested: ManifestBumpLevel;
  chosen: ManifestBumpLevel;
  reasons: ManifestBumpReason[];
}

/** A semver bump */
union ManifestBumpLevel {
  "major",
  "minor",
  "patch",
}

/** One change against previous and the bump it needs. ambiguous marks a case the agent asks the user about, such as semver.interface_part_touched */
model ManifestBumpReason {
  @pattern("^[a-z][a-z0-9_]*(\\.[a-z][a-z0-9_]*)+$")
  code: string;

  bump: ManifestBumpLevel;

  /** The entity the change is to, by its key */
  @minLength(1)
  subject?: string;

  ambiguous?: true;
}

/** Who asked for a save */
union ManifestAuthor {
  "user",
  "agent",
}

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

/** A part's source hash and revision. source_sha256 is the sha256 of the RFC 8785 bytes of {files, inputs}: files holds every captured file under parts/<PN>/ and lib/ by project-relative path, and inputs every [build.inputs] file the part binds in its [inputs] table by input name, each with the sha256 of its bytes. A binding to a name [build.inputs] lacks binds no file. rev is A for a part previous doesn't hold, previous's letter when source_sha256 equals previous's, and the next letter otherwise: B to Z, then AA, AB, and on (design-v8.7 §2; design-v4 §2) */
model PartRevision {
  source_sha256: Provider.Protocol.Sha256;

  @pattern("^[A-Z]+$")
  rev: string;
}

@@example(
  VersionManifest,
  #{
    format: "benchhand.version/2",
    version: "0.2.0",
    line: "main",
    previous: #{
      version: "0.1.0",
      version_commit: "4b825dc642cb6eb9a060e54bf8d69288fbee4904",
    },
    bump: #{
      suggested: "minor",
      chosen: "minor",
      reasons: #[
        #{ code: "semver.input_changed", bump: "minor", subject: "font" }
      ],
    },
    message: "New engraving font",
    author: "agent",
    created_at: "2026-12-22T20:43:39Z",
    project: "hw/lamp",
    project_id: "01JH0000000000000000000000",
    parser: #{ name: "tomllib", version: "3.12.8" },
    source: #{
      `assets/fonts/base-engraving.ttf`: "0854c321d7b5270dde084b908806a78f8f201ee929cf9316f75bf9a30ec8922a",
      `parts/LMP-0001/model.py`: "9a1f3c5e7b9d1f3a5c7e9b1d3f5a7c9e1b3d5f7a9c1e3b5d7f9a1c3e5b7d9f1a",
      `parts/LMP-0001/part.toml`: "3e2d1c0b9a8f7e6d5c4b3a291807f6e5d4c3b2a1908f7e6d5c4b3a2918070f6e",
    },
    inputs: #{
      font: #{
        path: "assets/fonts/base-engraving.ttf",
        sha256: "0854c321d7b5270dde084b908806a78f8f201ee929cf9316f75bf9a30ec8922a",
      },
    },
    parts: #{
      `LMP-0001`: #{
        source_sha256: "5d6b2c1f0a9e8d7c6b5a49382716f5e4d3c2b1a09f8e7d6c5b4a392817f6e5d4",
        rev: "B",
      },
    },
    machines: #{
      fdm: "7c9e1b3d5f7a9c1e3b5d7f9a1c3e5b7d9f1a3c5e7b9d1f3a5c7e9b1d3f5a7c9e",
    },
    entities_sha256: "1b3d5f7a9c1e3b5d7f9a1c3e5b7d9f1a3c5e7b9d1f3a5c7e9b1d3f5a7c9e1b3d",
  }
);

@@example(
  VersionManifest,
  #{
    format: "benchhand.version/2",
    version: "0.1.0",
    line: "main",
    message: "First version",
    author: "user",
    created_at: "2026-12-22T20:40:00Z",
    project: ".",
    project_id: "01JH0000000000000000000000",
    parser: #{ name: "tomllib", version: "3.12.8" },
    source: #{},
    inputs: #{},
    parts: #{},
    machines: #{},
    entities_sha256: "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a",
  }
);
