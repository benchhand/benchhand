// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The body of every serve read API route that doesn't answer with its own body (design-v8.8-m6 §M6.1; bead
// bhn-bn3w.9.31): a path that names no route, version, part or build, a version with no kept build, a record the
// server can't read, and a client past the cap. The findings are common/finding's, never a copy.

import "@typespec/json-schema";
import "../common/finding.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/serve/error/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `serve/error.schema.json` (version `0.1.0`) is provisional and new (design-v8.8-m6 §M6.1; bead `bhn-bn3w.9.31`). Its root, `ServeError`, is the body of any `/api/` route that answers with an error status: `status`, the HTTP status, one of 400, 404, 405, 500 and 503, and `findings`, one to 16 `common/finding` findings that say why. 500 is an internal read failure, such as a record of the version that doesn't parse or a reader that fails, so no failure is left without a defined body. `GET /api/model/<V>` answers with the build's `viewer/product.glb` as `model/gltf-binary`, which has no JSON schema, and with this body when it can't. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Serve.Error;

/** Provisional: the body of any /api/ route that answers with an error status (design-v8.8-m6 §M6.1): 400 for a malformed path, 404 for a route, version, part or build that doesn't exist, such as a version with no kept build, 405 for a method other than GET, 500 for an internal read failure, such as a record of the version that doesn't parse or a reader that fails, and 503 for a client past the event stream's cap. GET /api/model/<V> answers with the kept build's viewer/product.glb as model/gltf-binary, which has no JSON schema, and with this body when it can't. The findings say why, and a body never stands in for a route's own: a route that can't answer gives this, never an empty or partial body of its own */
@summary("ServeError")
@id("https://benchhand.dev/contracts/serve/error.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-route", "any /api/ route, status 400, 404, 405, 500 or 503")
model ServeError {
  status: ServeErrorStatus;

  @minItems(1)
  @maxItems(16)
  findings: Common.Finding.Finding[];
}

/** The HTTP status: 400, 404, 405, 500 or 503 */
union ServeErrorStatus {
  400,
  404,
  405,
  500,
  503,
}

@@example(
  ServeError,
  #{
    status: 404,
    findings: #[
      #{
        code: "serve.not_built",
        severity: "error",
        message: "version 0.3.0 has no kept build",
        subject: "0.3.0",
      }
    ],
  }
);
@@example(
  ServeError,
  #{
    status: 503,
    findings: #[
      #{
        code: "serve.busy",
        severity: "error",
        message: "8 event clients are connected, the most serve takes",
        subject: "events",
      }
    ],
  }
);
@@example(
  ServeError,
  #{
    status: 500,
    findings: #[
      #{
        code: "serve.read_failed",
        severity: "error",
        message: "version 0.2.0's requirements.toml could not be read",
        subject: "0.2.0",
      }
    ],
  }
);
