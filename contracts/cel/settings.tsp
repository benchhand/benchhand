// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../provider/protocol.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/cel/settings/")
namespace Cel.Settings;

/** Provisional: spec 002's CEL settings: the development build of the compile tool. The pipeline's bounds are fixed constants. The host stops a compile tool that runs past its time and refuses with cel.compile.timeout. It stops one whose output passes its bound and refuses with cel.limit.exceeded. In both cases it evaluates no bundle from that compile. The host cuts the error stream at its bound and drops it, and the compile goes on. Any other bound refuses with cel.limit.exceeded. config/benchhand composes no part of this model into benchhand.toml, so neither the user's nor the project's benchhand.toml can set celcheck_path */
@summary("benchhand CEL settings, provisional")
@id("https://benchhand.github.io/benchhand/contracts/cel/settings.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
model CelSettings {
  /** A development build of the compile tool, an absolute path. The supported way to select a development build is the environment variable BENCHHAND_CELCHECK, and no benchhand.toml composes this field. It has no default */
  celcheck_path?: Provider.Protocol.AbsPath;
}

@@example(CelSettings, #{});
@@example(
  CelSettings,
  #{ celcheck_path: "/home/dev/benchhand/tools/celcheck/benchhand-celcheck" }
);
