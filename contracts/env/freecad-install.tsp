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
@baseUri("https://benchhand.github.io/benchhand/contracts/env/freecad-install/")
namespace Env.FreecadInstall;

/** Provisional: what the managed download installed (spec 015, FR-013 to FR-019; ADR-0005), kept as install.json in the install folder. It is written last, so a folder without a valid record is not an install. The lookup checks no ownership or ancestry of the folder (ADR-0026) */
@summary("benchhand managed FreeCAD install record, provisional")
@id("https://benchhand.github.io/benchhand/contracts/env/freecad-install.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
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

  /** When the install was published */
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
