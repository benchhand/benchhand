// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../common/url.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/provider/manifest/")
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
namespace Provider.Manifest;

/** A provider's manifest, benchhand-provider.toml: its name and version, the protocol version and kinds it serves, its hooks, how to start it (command, environment, timeouts), what it needs, and its CLI. */
@summary("benchhand-provider.toml")
@id("https://benchhand.github.io/benchhand/contracts/provider/manifest.schema.json")
@extension("x-version", "1.2.2")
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
