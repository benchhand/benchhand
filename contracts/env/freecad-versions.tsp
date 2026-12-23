// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../common/url.tsp";
import "../provider/protocol.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/env/freecad-versions/")
@extension(
  "x-keyword-order",
  #["properties", "required", "additionalProperties", "items", "minItems"]
)
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `env/freecad-versions.schema.json` (version `0.2.0`) is provisional and new. Its root, `FreecadVersions`, is the shape of `freecad-versions.toml`, every FreeCAD version benchhand knows (spec 015, FR-001 to FR-004, FR-054 and FR-063; ADR-0005). Each `FreecadVersion` holds a three-part `version`, a `status` of `candidate`, `supported`, `deprecated` or `removed`, an https `release_url`, an https `checksums_url`, where the release publishes each download's sha256, and at least one `FreecadPlatform`. The `checksums_url` is a checksum asset of sha256 and file name lines, or, ending in `/`, the release's download folder, where FreeCAD publishes `<file>-SHA256.txt` beside each download, as it does for 1.1.4. A `candidate` is never offered for the managed download, and the lookup treats it as unlisted. A platform has a `name` of `macos-arm64`, `linux-x86_64` or `linux-aarch64`, a `kind` of `dmg` or `appimage`, an https `url` and a lowercase `sha256`. An `allOf` of `contains` with `maxContains: 1` refuses a platform named twice in one entry, and an `if` makes `macos-arm64` a `dmg` and each Linux platform an `appimage`. Windows, the Intel Mac and the `7z` and `zip` kinds of the prior branch aren't ported. A version named twice in the list is the loader's refusal, because a schema can't see it. Spec 015 owns it. Migration note: none, because the contract is new.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `env/freecad-versions.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Env.FreecadVersions;

/** Provisional: freecad-versions.toml (spec 015, FR-001 to FR-004; ADR-0005), every FreeCAD version benchhand knows, with its status and the download of each platform. Each version appears once in the list; the loader checks that, because a schema can't (data-model.md, Supported-version list) */
@summary("benchhand freecad-versions.toml, provisional")
@id("https://benchhand.dev/contracts/env/freecad-versions.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
model FreecadVersions {
  @minItems(1)
  versions: FreecadVersion[];
}

/** A version's status (FR-003, FR-054). candidate: under qualification, never offered for the managed download, and treated as unlisted by the lookup. supported: offered for the managed download and accepted on the host. deprecated: accepted with a warning and not offered. removed: listed so it can be named, and refused */
union FreecadVersionStatus {
  "candidate",
  "supported",
  "deprecated",
  "removed",
}

/** An operating system and CPU architecture, named as the OS names the architecture: arm64 on macOS, aarch64 on Linux. These three are the only platforms (FR-004) */
union FreecadPlatformName {
  "macos-arm64",
  "linux-x86_64",
  "linux-aarch64",
}

/** What the download is, and so how it is unpacked: a dmg is mounted and its .app copied, an appimage is extracted (FR-016) */
union FreecadArchiveKind {
  "dmg",
  "appimage",
}

/** A three-part FreeCAD version, as FreeCADCmd reports it, such as 1.1.4. The not refuses a final newline, which a pattern's $ admits in some engines */
@pattern("^[0-9]+\\.[0-9]+\\.[0-9]+$")
@extension("not", #{ pattern: "[\\u0000-\\u001f\\u007f]" })
scalar FreecadVersionNumber extends string;

/** One FreeCAD release. Each platform appears at most once in platforms (FR-001) */
model FreecadVersion {
  version: FreecadVersionNumber;
  status: FreecadVersionStatus;

  /** The page of the release the downloads come from */
  release_url: Common.Url.https_url;

  /** Where the release publishes the sha256 of each download: a checksum asset of lines of a sha256 and a file name, or, ending in /, the release's download folder, where FreeCAD publishes <file>-SHA256.txt beside each download. A change to a platform's url or sha256 is checked against it (FR-063); setup never fetches it */
  checksums_url: Common.Url.https_url;

  /** One entry for each platform the release has a download for, with no platform twice */
  @minItems(1)
  @extension(
    "allOf",
    #[
      #{
        contains: #{ properties: #{ name: #{ `const`: "macos-arm64" } } },
        minContains: 0,
        maxContains: 1,
      },
      #{
        contains: #{ properties: #{ name: #{ `const`: "linux-x86_64" } } },
        minContains: 0,
        maxContains: 1,
      },
      #{
        contains: #{ properties: #{ name: #{ `const`: "linux-aarch64" } } },
        minContains: 0,
        maxContains: 1,
      }
    ]
  )
  platforms: FreecadPlatform[];
}

/** One platform's download. macos-arm64 is a dmg, and each Linux platform an appimage */
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ name: #{ `const`: "macos-arm64" } } },
      then: #{ properties: #{ kind: #{ `const`: "dmg" } } },
      `else`: #{ properties: #{ kind: #{ `const`: "appimage" } } },
    }
  ]
)
model FreecadPlatform {
  name: FreecadPlatformName;
  kind: FreecadArchiveKind;

  /** Where the file is downloaded from. The sha256 is what makes the download trustworthy, and it is checked before anything is unpacked */
  url: Common.Url.https_url;

  /** The sha256 of the downloaded file, from the release's published checksum asset: 64 lowercase hex digits */
  sha256: Provider.Protocol.Sha256;
}

@@example(
  FreecadVersions,
  #{
    versions: #[
      #{
        version: "1.1.4",
        status: "candidate",
        release_url: "https://github.com/FreeCAD/FreeCAD/releases/tag/1.1.4",
        checksums_url: "https://github.com/FreeCAD/FreeCAD/releases/download/1.1.4/",
        platforms: #[
          #{
            name: "macos-arm64",
            kind: "dmg",
            url: "https://github.com/FreeCAD/FreeCAD/releases/download/1.1.4/FreeCAD_1.1.4-macOS-arm64-py311.dmg",
            sha256: "071343b4abb70492b75c973f41eaf1d2528f9b9c7ea018d22a4f46ae14d27ac0",
          },
          #{
            name: "linux-x86_64",
            kind: "appimage",
            url: "https://github.com/FreeCAD/FreeCAD/releases/download/1.1.4/FreeCAD_1.1.4-Linux-x86_64-py311.AppImage",
            sha256: "f6dc6ba676e5ac96a565ebc8d657232f94c6158e85b4352141bd1a46f6b43434",
          },
          #{
            name: "linux-aarch64",
            kind: "appimage",
            url: "https://github.com/FreeCAD/FreeCAD/releases/download/1.1.4/FreeCAD_1.1.4-Linux-aarch64-py311.AppImage",
            sha256: "675d1a4295b2183e0e1d816a4b5557dcb63aeced4e60aaa28d6c3686f4c71dc9",
          }
        ],
      },
      #{
        version: "1.0.2",
        status: "deprecated",
        release_url: "https://github.com/FreeCAD/FreeCAD/releases/tag/1.0.2",
        checksums_url: "https://github.com/FreeCAD/FreeCAD/releases/download/1.0.2/",
        platforms: #[
          #{
            name: "linux-x86_64",
            kind: "appimage",
            url: "https://github.com/FreeCAD/FreeCAD/releases/download/1.0.2/FreeCAD_1.0.2-conda-Linux-x86_64-py311.AppImage",
            sha256: "e00be00ad9fdb12b05c5002bfd1aa2ea8126f2c1d4e2fb603eb7423b72904f61",
          }
        ],
      }
    ],
  }
);
