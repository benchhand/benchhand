// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The JSON-RPC messages: the methods, a request, a notification, the two responses and the error codes. Part of provider/protocol: protocol.tsp imports it, in order.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

namespace Provider.Protocol;

union Method {
  "initialize",
  "initialized",
  "shutdown",
  "exit",
  "$/cancelRequest",
  "$/progress",
  "$/log",
  "kernel/build",
  "kernel/export",
  "kernel/inspect",
  "cad-app/drawing",
  "cad-app/assembly",
  "cad-app/fem",
  "cad-app/unfold",
  "cad-app/document-export",
  "solver/solve",
  "solver/mesh",
  "solver/render",
  "solver/density",
  "dynamics/hold",
  "collision/check",
  "collision/sweep",
  "renderer/render",
  "renderer/snapshot",
  "viewer/show",
  "viewer/compare",
  "viewer/capture",
  "process-check/check",
  "store/put",
  "store/get",
  "store/list",
  "policy/evaluate",
  "cli/run",
}

model Request {
  jsonrpc: "2.0";
  id: RequestId;
  method: Method;
  params?: unknown;
}

model Notification {
  jsonrpc: "2.0";
  method: Method;
  params?: unknown;
}

model SuccessResponse {
  jsonrpc: "2.0";
  id: RequestId;
  result: unknown;
}

model ErrorResponse {
  jsonrpc: "2.0";

  @oneOf
  id: RequestId | null;

  error: ErrorObject;
}

/** Numeric code for each data.code. */
@extension(
  "const",
  #{
    `parse-error`: -32700,
    `invalid-request`: -32600,
    `method-not-found`: -32601,
    `invalid-params`: -32602,
    `internal-error`: -32603,
    `protocol-version-unsupported`: -32001,
    `required-feature-missing`: -32002,
    `not-initialized`: -32003,
    `message-too-large`: -32004,
    `request-cancelled`: -32005,
    `input-unsupported`: -32006,
    `external-missing`: -32007,
  }
)
union ErrorCodes {
  unknown,
}

@@example(
  Request,
  #{
    jsonrpc: "2.0",
    id: 7,
    method: "kernel/build",
    params: #{
      projectRoot: "/work/lamp",
      outDir: "/work/lamp/out",
      input: #{},
    },
  }
);

@@example(
  Request,
  #{
    jsonrpc: "2.0",
    id: 8,
    method: "cli/run",
    params: #{
      projectRoot: "/work/lamp",
      outDir: "/work/lamp/out",
      input: #{ command: "probe", args: #[] },
    },
  }
);

@@example(
  Notification,
  #{ jsonrpc: "2.0", method: "$/cancelRequest", params: #{ id: 7 } }
);

@@example(
  SuccessResponse,
  #{
    jsonrpc: "2.0",
    id: 7,
    result: #{ coverage: #{ status: "pass" }, artifacts: #[] },
  }
);

@@example(
  ErrorResponse,
  #{
    jsonrpc: "2.0",
    id: null,
    error: #{
      code: -32700,
      message: "invalid JSON",
      data: #{ code: "parse-error" },
    },
  }
);
