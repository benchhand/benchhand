// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../common/url.tsp";
import "../jobs/job.tsp";
import "../provider/protocol.tsp";
import "./freecad-versions.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/env/freecad-install/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `env/freecad-install.schema.json` (version `0.2.0`) is provisional and new. Its root, `FreecadInstall`, is the `install.json` record of a managed FreeCAD install (spec 015, FR-013 to FR-019 and FR-065). The download step writes it in staging, once the tree is complete and before the one rename that publishes the folder, so a published install always holds it and a folder without a valid record is not an install. It holds the `version`, `platform`, `kind`, `url` and `sha256` of the list entry it came from, `freecadcmd`, the executable's path relative to the install folder with `/` separators, no drive and no `..` segment, and `installed_at`, a `jobs/job` `Timestamp`, the time the record was written in staging. An `if` pairs the platform and the kind as `env/freecad-versions` does: `macos-arm64` is a `dmg`, and each Linux platform an `appimage`. It sets no ownership or ancestry rule (FR-012 removed, ADR-0026). Spec 015 owns it. Migration note: none, because the contract is new.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `env/freecad-install.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Env.FreecadInstall;

/** Provisional: what the managed download installed (spec 015, FR-013 to FR-019, FR-065; ADR-0005), kept as install.json in the install folder. The download step completes the tree and this record in staging, before the one rename that publishes the folder, so a published install always holds it and a folder without a valid record is not an install. The platform and kind fit together as in env/freecad-versions: macos-arm64 is a dmg, and each Linux platform an appimage. The examples are the compatibility suite's installs of the 1.1.4 candidate (FR-054). The lookup checks no ownership or ancestry of the folder (ADR-0026) */
@summary("benchhand managed FreeCAD install record, provisional")
@id("https://benchhand.dev/contracts/env/freecad-install.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ platform: #{ `const`: "macos-arm64" } } },
      then: #{ properties: #{ kind: #{ `const`: "dmg" } } },
      `else`: #{ properties: #{ kind: #{ `const`: "appimage" } } },
    }
  ]
)
model FreecadInstall {
  /** The version, as in the list entry the install came from */
  version: Env.FreecadVersions.FreecadVersionNumber;

  platform: Env.FreecadVersions.FreecadPlatformName;
  kind: Env.FreecadVersions.FreecadArchiveKind;

  /** Where the file was downloaded from, as in the list entry */
  url: Common.Url.https_url;

  /** The sha256 the downloaded file had before it was unpacked, as in the list entry */
  sha256: Provider.Protocol.Sha256;

  /** FreeCADCmd inside the install folder, relative to it, with / separators. It names no drive and no .. segment */
  @minLength(1)
  @pattern("^[^/\\\\:][^\\\\:]*$")
  @extension("not", #{ pattern: "(^|/)\\.\\.(/|$)|[\\u0000-\\u001f\\u007f]" })
  freecadcmd: string;

  /** When the record was written in staging, just before the folder was published */
  installed_at: Jobs.Job.Timestamp;
}

@@example(
  FreecadInstall,
  #{
    version: "1.1.4",
    platform: "macos-arm64",
    kind: "dmg",
    url: "https://github.com/FreeCAD/FreeCAD/releases/download/1.1.4/FreeCAD_1.1.4-macOS-arm64-py311.dmg",
    sha256: "071343b4abb70492b75c973f41eaf1d2528f9b9c7ea018d22a4f46ae14d27ac0",
    freecadcmd: "FreeCAD.app/Contents/Resources/bin/freecadcmd",
    installed_at: "2026-11-30T09:12:44Z",
  }
);
@@example(
  FreecadInstall,
  #{
    version: "1.1.4",
    platform: "linux-x86_64",
    kind: "appimage",
    url: "https://github.com/FreeCAD/FreeCAD/releases/download/1.1.4/FreeCAD_1.1.4-Linux-x86_64-py311.AppImage",
    sha256: "f6dc6ba676e5ac96a565ebc8d657232f94c6158e85b4352141bd1a46f6b43434",
    freecadcmd: "squashfs-root/usr/bin/freecadcmd",
    installed_at: "2026-11-30T09:14:02Z",
  }
);
