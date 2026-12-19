// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../common/url.tsp";
import "../provider/protocol.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/env/freecad-versions/")
@extension(
  "x-keyword-order",
  #["properties", "required", "additionalProperties", "items", "minItems"]
)
namespace Env.FreecadVersions;

/** Provisional: freecad-versions.toml (spec 015, FR-001 to FR-004; ADR-0005), every FreeCAD version benchhand knows, with its status and the download of each platform. Each version appears once in the list; the loader checks that, because a schema can't (data-model.md, Supported-version list) */
@summary("benchhand freecad-versions.toml, provisional")
@id("https://benchhand.github.io/benchhand/contracts/env/freecad-versions.schema.json")
@extension("x-version", "0.1.0")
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

  /** The release's published checksum asset. A change to a platform's url or sha256 is checked against it (FR-063); setup never fetches it */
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
        checksums_url: "https://github.com/FreeCAD/FreeCAD/releases/download/1.1.4/FreeCAD_1.1.4-SHA256.txt",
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
            sha256: "3b8e0f6d2c4a19e7f5d3b1a0c9e8f7d6b5a4c3e2f1d0b9a8c7e6f5d4c3b2a190",
          }
        ],
      },
      #{
        version: "1.0.2",
        status: "deprecated",
        release_url: "https://github.com/FreeCAD/FreeCAD/releases/tag/1.0.2",
        checksums_url: "https://github.com/FreeCAD/FreeCAD/releases/download/1.0.2/FreeCAD_1.0.2-SHA256.txt",
        platforms: #[
          #{
            name: "linux-x86_64",
            kind: "appimage",
            url: "https://github.com/FreeCAD/FreeCAD/releases/download/1.0.2/FreeCAD_1.0.2-conda-Linux-x86_64-py311.AppImage",
            sha256: "a3c1f0e29b8d47c6a5e2d1b0938f7e6c5d4a3b2c1e0f9a8b7c6d5e4f3a2b1c0d",
          }
        ],
      }
    ],
  }
);
