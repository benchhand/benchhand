// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The provider protocol, one published contract written over the files in protocol/, one per hook family
// (bhn-3y56y). This file holds the namespace and the root; each part declares its family's definitions
// and their @@examples. The order of the imports is the order of the published $defs
// (scripts/declarations.mjs), so a new part's import goes after those it follows, and a reordering
// changes the schema. Only this file imports a part. A new definition goes in its family's part, after
// the definitions of the operation it sits beside, and its @@example after that operation's examples:
// two changes to different operations then touch different lines.

import "@typespec/json-schema";
import "./protocol/core.tsp";
import "./protocol/kernel/common.tsp";
import "./protocol/kernel/build.tsp";
import "./protocol/kernel/export.tsp";
import "./protocol/kernel/inspect.tsp";
import "./protocol/cad-app/hooks.tsp";
import "./protocol/cad-app/unfold.tsp";
import "./protocol/cad-app/document-export.tsp";
import "./protocol/solver/hooks.tsp";
import "./protocol/solver/mesh.tsp";
import "./protocol/solver/density.tsp";
import "./protocol/hooks.tsp";
import "./protocol/cli/run.tsp";
import "./protocol/messages.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/provider/protocol/")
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
namespace Provider.Protocol;

/** Message shapes of the benchhand provider protocol. Prose rules: docs/contract/provider-protocol.md. */
@summary("benchhand provider protocol")
@id("https://benchhand.dev/contracts/provider/protocol.schema.json")
@oneOf
@extension("x-version", "2.1.0")
@extension("x-protocol-version", 1)
union Protocol {
  Request,
  Notification,
  SuccessResponse,
  ErrorResponse,
}

@@example(
  Protocol,
  #{
    jsonrpc: "2.0",
    id: 1,
    method: "initialize",
    params: #{
      protocolVersion: 1,
      minProtocolVersion: 1,
      host: #{ name: "benchhand", version: "0.1.0" },
      capabilities: #{
        hooks: #["kernel"],
        features: #["progress", "artifacts", "cancel"],
      },
      limits: #{ maxMessageBytes: 16777216, maxInFlight: 16 },
      projectRoot: "/work/lamp",
    },
  }
);

@@example(
  Protocol,
  #{
    jsonrpc: "2.0",
    method: "$/progress",
    params: #{ id: 2, fraction: 0.5, message: "LMP-0003 built" },
  }
);

@@example(
  Protocol,
  #{
    jsonrpc: "2.0",
    id: 3,
    error: #{
      code: -32007,
      message: "FreeCAD 1.0.2 is not a supported version",
      data: #{
        code: "external-missing",
        fix: "Run `benchhand setup` to install FreeCAD 1.1.4.",
      },
    },
  }
);
