// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../common/url.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}provider/manifest/")
@extension(
  "x-keyword-order",
  #[
    "properties",
    "required",
    "additionalProperties",
    "items",
    "minItems",
    "uniqueItems"
  ]
)
@extension(
  "x-history",
  #[
    #{
      version: "2.1.0",
      note: """
        `provider/manifest.schema.json` 2.1.0 lets a hook of `hooks` declare `idempotent` (provider protocol 2.41.0; ADR-0028 decision 5, ADR-0036; bead `bhn-u2v0i`): the hook may run again in a fresh process after the process that ran it died without a reply. The field is optional, so the change is additive and raises the minor version.\n
        Migration note: every 2.0.0 manifest validates unchanged, and a hook without `idempotent` isn't idempotent: nothing replays it. The host takes a hook as idempotent only when the manifest and the provider's `initialize` reply both declare it. In `benchhand_contracts.models.provider.manifest_schema`, `HookDecl` gains `idempotent`.
        """,
    },
    #{
      version: "2.0.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `provider/manifest.schema.json` moves from 1.2.2 to 2.0.0.
        """,
    },
    #{
      version: "1.2.2",
      note: """
        `provider/manifest.schema.json` 1.2.2 changes only the description of the `freecad` environment's `lock` (spec 015, FR-046; lead ruling D1). The lock holds the packages FreeCAD's Python needs, the addons' and the provider's own, compiled wheels such as `pydantic-core` included, for FreeCAD's bundled Python, `cp311` for FreeCAD 1.1.4, and one entry for each addon's commit archive. Each entry has a hash. It no longer says the lock holds only the addons' pure-Python dependencies. The schema accepts the same instances as before, so the patch version goes up. Migration note: none.
        """,
    },
    #{
      version: "1.2.1",
      note: """
        `provider/manifest.schema.json` 1.2.1 makes `HttpsUrl` a bare `$ref` to `common/url`'s `https_url`. The published name stays, and the pattern and the `not` are unchanged, so the manifest accepts the same instances. The alias rule reads the move as unchanged, and the breaking-change check against `main` reports nothing. The patch version goes up. Migration note: none. In `benchhand_contracts.models.provider.manifest_schema`, a url field keeps the same pattern.
        """,
    },
    #{
      version: "1.2.0",
      note: """
        `provider/manifest.schema.json` 1.2.0 makes these changes for spec 010 (FR-051, FR-053, FR-062 and FR-071; lead decision 010-Q2):\n
        - The new scalar `ProviderName` holds the pattern that `name` had inline, `^[a-z][a-z0-9-]{1,63}$`.
        - `cli[].name` refers to `Provider.Protocol.CliCommandName`, which holds the pattern that the field had inline.
        - `cli[].access` is optional, `read` or `admin`, and an absent `access` means `read` (A-15). A `read` entry runs diagnostics. An `admin` entry administers the provider's own environment. Neither writes the design record.
        - The `uv` and `freecad` branches of `environment` gain the optional `files`, with at least one `PinnedFile`. A `PinnedFile` holds a `name`, a `url` and a `sha256`. The `name` is a `PinnedFileName`: one path segment of up to 128 letters, digits, `.`, `_` and `-`, starting with a letter or a digit. A `not` refuses a control character in it, as on `GitCommitId`. The `url` is an `HttpsUrl`, and the `sha256` is a `Provider.Protocol.Sha256` of exactly the file's bytes.
        - The `uv` branch gains the optional `lock`, a `$ref` to the `EnvironmentLock` of 1.1.0, not a copy of it.\n
        The schema can't say that two pinned files have different names, so the manifest check refuses a repeated name (spec 010, FR-001). The new fields are optional, and the `environment` branches stay disjoint by their `kind` constant, so the change is additive and raises the minor version. The breaking-change check against `main` reports no breaking change.\n
        With `lock` and `files` in more than one `environment` branch, a bad lock or file fails each of those branches at the same depth, and the `best_match` of jsonschema stops at the `oneOf`. `benchhand_contracts.violations` now descends into the branch that the instance's tags pick. A tag is a property that every branch pins with a `const`, such as `kind`, in the branch itself or behind the branch's `$ref`, as in `record/common`'s `fact_open`. Tags compare by JSON Schema equality, so `1` equals `1.0`. When the tags the instance gives leave exactly one branch, the report names the failing keyword in that branch. A `oneOf` without tags, or one whose tags leave no branch or more than one, is still reported at the `oneOf`.\n
        `benchhand_contracts.violations` and `validate` now use ECMAScript patterns past a `$ref` to a contract's root, as Ajv does. Before this change, the root's `$schema` made jsonschema switch to its stock validator, so a whole-document check used Python's `re`, whose `$` matches before a final newline. The manifest then accepted the name `"solver-calculix\\n"` and the `cli` name `"probe\\n"`, which Ajv and the checks of their definitions refuse. A whole-document check of any contract may now refuse a final newline that it accepted before. A `not` on a scalar still refuses a control character for a stock validator, and its `pattern` is now reported first.\n
        Migration note: none. Every 1.1.0 manifest validates unchanged, and a `cli` entry without `access` is `read`. In `benchhand_contracts.models.provider.manifest_schema`, `CliItem` gains `access`, an `Access` enum that defaults to `Access.read`, and the new `PinnedFile` is a model. The generated model drops the `not` of `PinnedFileName` and `HttpsUrl`, and admits a `null` for `files` and `lock`. `benchhand_contracts.ProviderManifest` refuses each of them.
        """,
    },
    #{
      version: "1.1.0",
      note: """
        `provider/manifest.schema.json` 1.1.0 lets a FreeCAD provider pin its addons and the Python lock they need (spec 005, FR-031 to FR-033, FR-082; CAD-libraries decision D-45). The `freecad` branch of `environment` gains two optional fields:\n
        - `addons`, at least one and each listed once. A `FreecadAddon` holds a `url`, an `HttpsUrl`, and a `commit`, a `GitCommitId`. That is a full 40-hex commit id, never a branch, a tag or an abbreviated id.
        - `lock`, the named `EnvironmentLock`, so that spec 010's `uv` branch can refer to the same definition. It holds a `path` and a `sha256`, and needs both. The `path` is a `Common.Finding.ProjectPath`, with no leading `/`, no `..` segment and no drive letter. Here it is relative to the provider package, not the project root. The `sha256` is a `Provider.Protocol.Sha256` of exactly the file's bytes.\n
        The new scalar `HttpsUrl` is https with a nonempty host and an optional port. It refuses userinfo, so an addon url can't carry credentials. It also refuses a backslash anywhere, since a URL parser reads `https:\\/token@host` as `https://token@host`. `Records.Common.public_url` (spec 005, FR-082) must use the same pattern. A `not` on `GitCommitId` refuses a control character, as on `Sha256`, so a stock Python validator refuses a final newline too. The `not` on `HttpsUrl` also covers the C1 controls, up to U+009F. The `environment` branches differ by their `kind` constant, so they stay disjoint, and a new optional property in one branch adds to the schema. The change is additive, so it raises the minor version.\n
        The schema checks only the shape. The environment builder (spec 010, and the FreeCAD runtime, spec 28) checks the lock's bytes against its `sha256` and each addon's commit after checkout.\n
        Migration note: none. A manifest without `addons` or `lock` validates unchanged. The generated model drops the `not` rules and the `uniqueItems` of `addons`, and admits a `null` for both new fields. `benchhand_contracts.ProviderManifest` runs the published schema on the wire-form manifest before it builds one, and raises `benchhand_contracts.ContractRefusal` on a break. A reader of raw TOML validates it with `benchhand_contracts.violations`.
        """,
    }
  ]
)
namespace Provider.Manifest;

/** A provider's manifest, benchhand-provider.toml: its name and version, the protocol version and kinds it serves, its hooks, how to start it (command, environment, timeouts), what it needs, and its CLI. */
@summary("benchhand-provider.toml")
@id("${ID_PREFIX}provider/manifest.schema.json")
@extension("x-version", "2.1.0")
@extension("x-keyword-order", #["additionalProperties", "required"])
model Manifest {
  name: ProviderName;
  version: string;
  summary?: string;
  protocol: {
    @minValue(1)
    min: integer;

    @minValue(1)
    max: integer;
  };

  @minItems(1)
  @uniqueItems
  kinds: Protocol.HookKind[];

  @minItems(1)
  hooks: Protocol.HookDecl[];

  resident?: boolean = false;

  @minItems(1)
  command: @minLength(1) scalar extends string[];

  @doc("Seconds per hook method, e.g. {\"solver/solve\": 3600}.")
  timeouts?: Record<ManifestTimeoutsValue>;

  @oneOf
  environment:
    | {
        kind: "uv";
        `requires-python`: string;
        dependencies: string[];

        /** The hashed lock of the resolved dependency set, so a rebuild installs the same versions */
        lock?: EnvironmentLock;

        /** The pinned upstream files the provider needs */
        @minItems(1)
        files?: PinnedFile[];
      }
    | {
        kind: "freecad";

        /** The FreeCAD addons the provider needs, each pinned to a full commit id */
        @minItems(1)
        @uniqueItems
        addons?: FreecadAddon[];

        /** The hashed lock of the packages FreeCAD's Python needs, the addons' and the provider's own, compiled wheels included, for FreeCAD's bundled Python (cp311 for FreeCAD 1.1.4), and of each addon's commit archive: a requirements file with a hash for every entry */
        lock?: EnvironmentLock;

        /** The pinned upstream files the provider needs */
        @minItems(1)
        files?: PinnedFile[];
      }
    | {
        kind: "system";
      };

  needs: Protocol.Needs;
  cli?: {
    name: Protocol.CliCommandName;
    summary: string;

    /** What the subcommand may do: read runs diagnostics, admin administers the provider's own environment. Neither writes the design record. An absent access is read */
    access?: "read" | "admin" = "read";
  }[];
}

/** A provider's name, which its `cli` entries are mounted under */
@pattern("^[a-z][a-z0-9-]{1,63}$")
scalar ProviderName extends string;

@extension("x-inline", true)
@minValue(1)
scalar ManifestTimeoutsValue extends integer;

// The https URL shape is defined once, in common/url (Common.Url.https_url). HttpsUrl keeps its published name
// as a bare $ref to it, with no description, so the alias rule reads it as unchanged (docs/contract/versioning.md).
union HttpsUrl {
  Common.Url.https_url,
}

/** A full git commit id, 40 lowercase hex digits. The not refuses a final newline, which a pattern's $ admits in some engines */
@pattern("^[0-9a-f]{40}$")
@extension("not", #{ pattern: "[\\u0000-\\u001f\\u007f]" })
scalar GitCommitId extends string;

/** A FreeCAD addon pinned to one commit of its repository */
model FreecadAddon {
  /** The addon's git repository */
  url: HttpsUrl;

  /** The full commit id, never a branch, a tag or an abbreviated id */
  commit: GitCommitId;
}

/** A lock file in the provider package and the sha256 of its bytes. The environment builder checks the bytes against sha256 before it installs */
model EnvironmentLock {
  /** The lock file, relative to the provider package root, not the project root: / separators, no leading /, no .. segment and no drive letter */
  path: Common.Finding.ProjectPath;

  /** The SHA-256 of exactly the lock file's bytes */
  sha256: Protocol.Sha256;
}

/** A file's name in the environment's files folder: one path segment that starts with a letter or digit. The not refuses a final newline, which a pattern's $ admits in some engines */
@pattern("^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
@extension("not", #{ pattern: "[\\u0000-\\u001f\\u007f]" })
scalar PinnedFileName extends string;

/** An upstream file the environment builder downloads into the environment's files folder. It keeps the file only when the sha256 of its bytes matches, and benchhand never rehosts it */
model PinnedFile {
  /** The file's name in the files folder, unique in the list */
  name: PinnedFileName;

  /** Where the builder downloads the file */
  url: HttpsUrl;

  /** The SHA-256 of exactly the file's bytes */
  sha256: Protocol.Sha256;
}

@@example(
  PinnedFile,
  #{
    name: "ccx_2.21.src.tar.bz2",
    url: "https://www.dhondt.de/ccx_2.21.src.tar.bz2",
    sha256: "3770188f2b2afb697c0c5238caca76ea9483d244170012cf614925b476f22a7d",
  }
);

@@example(
  Manifest,
  #{
    name: "kernel-build123d",
    version: "1.0.0",
    protocol: #{ min: 1, max: 1 },
    kinds: #["kernel"],
    hooks: #[
      #{ kind: "kernel", id: "build" },
      #{ kind: "kernel", id: "export" },
      #{ kind: "kernel", id: "inspect" }
    ],
    resident: false,
    command: #["python", "-m", "benchhand_kernel_build123d"],
    environment: #{
      kind: "uv",
      `requires-python`: ">=3.12,<3.13",
      dependencies: #[
        "build123d==0.13.0",
        "cadquery-ocp-novtk==8.0.1.1.0",
        "bd_warehouse==0.4.0",
        "benchhand-provider"
      ],
    },
    needs: #{ freecad: false, chromium: false, network: false },
    cli: #[#{ name: "probe", summary: "Check the build123d environment." }],
  }
);

@@example(
  Manifest,
  #{
    name: "cad-app-freecad",
    version: "1.0.0",
    protocol: #{ min: 1, max: 1 },
    kinds: #["cad-app"],
    hooks: #[
      #{ kind: "cad-app", id: "drawing" },
      #{ kind: "cad-app", id: "unfold" }
    ],
    command: #[
      "freecadcmd",
      "-c",
      "import benchhand_cad_app_freecad; benchhand_cad_app_freecad.main()"
    ],
    environment: #{
      kind: "freecad",
      addons: #[
        #{
          url: "https://github.com/shaise/FreeCAD_SheetMetal",
          commit: "5c2a6d3e9f0b1a4c7d8e2f3a6b9c0d1e4f5a7b8c",
        },
        #{
          url: "https://github.com/shaise/FreeCAD_FastenersWB",
          commit: "e1f0d9c8b7a6958473625140f9e8d7c6b5a49382",
        }
      ],
      lock: #{
        path: "locks/addons.requirements.txt",
        sha256: "9f2b6c1e8a4d7035b2e9c6f1a8d4b7e0c3f6a9d2b5e8c1f4a7d0b3e6c9f2a5d8",
      },
    },
    needs: #{ freecad: true, chromium: false, network: false },
  }
);

@@example(
  Manifest,
  #{
    name: "solver-calculix",
    version: "0.1.0",
    summary: "Linear static FEA with CalculiX, run as a separate process.",
    protocol: #{ min: 1, max: 1 },
    kinds: #["solver"],
    hooks: #[#{ kind: "solver", id: "fea-static" }],
    command: #["python", "-m", "benchhand_solver_calculix"],
    environment: #{
      kind: "uv",
      `requires-python`: ">=3.12,<3.13",
      dependencies: #["meshio==5.3.5", "benchhand-provider"],
      lock: #{
        path: "locks/requirements.txt",
        sha256: "f6ecd9378144c1b5525ac1aa5a91292284d0445d89ed8607d5bce52e97f852cc",
      },
      files: #[
        #{
          name: "ccx_2.21.src.tar.bz2",
          url: "https://www.dhondt.de/ccx_2.21.src.tar.bz2",
          sha256: "3770188f2b2afb697c0c5238caca76ea9483d244170012cf614925b476f22a7d",
        },
        #{
          name: "ccx_2.21.htm.tar.bz2",
          url: "https://www.dhondt.de/ccx_2.21.htm.tar.bz2",
          sha256: "bb619198d37780b31d836255beb46f31e79296ed9974f12e174662cbad3f0bc7",
        }
      ],
    },
    needs: #{ freecad: false, chromium: false, network: false },
    cli: #[
      #{
        name: "probe",
        summary: "Check that the CalculiX build runs. Needs a built environment.",
        access: "read",
      },
      #{
        name: "rebuild",
        summary: "Delete and rebuild this provider's environment, pinned files included. Needs network access.",
        access: "admin",
      }
    ],
  }
);
