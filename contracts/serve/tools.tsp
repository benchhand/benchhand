// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// serve.start, serve.status and serve.stop: the agent's handle on `benchhand serve` for the project the session is
// bound to (design-v8.8-m6 §M6.1, serve from MCP; bead bhn-bn3w.9.4). The serve a tool starts is M5.10's host with
// the read API, in the MCP server's own process, bound to 127.0.0.1 on a free port, and it ends with the server.

import "@typespec/json-schema";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/serve/tools/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `serve/tools.schema.json` (version `0.1.0`) is provisional and new (design-v8.8-m6 §M6.1; bead `bhn-bn3w.9.4`). It holds the arguments and payloads of three tools on the project the session is bound to, none of which takes an argument. `serve.start` starts `benchhand serve` for the project and gives its `url`, with `started` false when one was running already: there is one per project in a server. `serve.status` gives whether it runs and its `url`, null when it doesn't. `serve.stop` stops it and gives `stopped`, false when none was running. A `url` is `http://127.0.0.1:<port>/`, loopback only. Migration note: none, the contract is new.
        """,
    }
  ]
)
namespace Serve.Tools;

const serveStartTool: Tool.Descriptor.ToolDescriptor = #{
  name: "serve.start",
  title: "Start serve",
  description: "Starts benchhand serve for the project the session is bound to, inside this server, on 127.0.0.1 and a free port, and returns its URL: the index of the kept builds and the read API. One serve runs per project: a second call returns the URL of the one running and starts nothing. It reads the record and writes nothing of it, and it stops when this server ends or with serve.stop.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

const serveStatusTool: Tool.Descriptor.ToolDescriptor = #{
  name: "serve.status",
  title: "Serve status",
  description: "Returns whether benchhand serve runs for the project the session is bound to, and its URL when it does.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

const serveStopTool: Tool.Descriptor.ToolDescriptor = #{
  name: "serve.stop",
  title: "Stop serve",
  description: "Stops the benchhand serve running for the project the session is bound to, so its URL no longer answers, and says whether one was running.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

/** Provisional: the arguments and payloads of serve.start, serve.status and serve.stop (design-v8.8-m6 §M6.1). The root is serve.start's arguments, none; its payload is ServeStarted */
@summary("benchhand serve.start arguments, provisional")
@id("https://benchhand.dev/contracts/serve/tools.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-tool", serveStartTool)
@extension("x-tool-payload", ServeStarted)
model ServeStartInput {}

/** The arguments of serve.status, none; its payload is ServeStatus */
@extension("x-tool", serveStatusTool)
@extension("x-tool-payload", ServeStatus)
model ServeStatusInput {}

/** The arguments of serve.stop, none; its payload is ServeStopped */
@extension("x-tool", serveStopTool)
@extension("x-tool-payload", ServeStopped)
model ServeStopInput {}

/** The URL of a running serve: its index on 127.0.0.1 and the port it bound */
@pattern("^http://127\\.0\\.0\\.1:[1-9][0-9]{0,4}/$")
@maxLength(32)
scalar ServeUrl extends string;

/** What serve.start returns: the URL of the project's serve, and started, false when one was running already and nothing was started */
model ServeStarted {
  url: ServeUrl;
  started: boolean;
}

/** What serve.status returns: whether the project's serve runs, and its URL, null when it doesn't */
model ServeStatus {
  running: boolean;
  url: ServeUrl | null;
}

/** What serve.stop returns: stopped, false when no serve of the project was running */
model ServeStopped {
  stopped: boolean;
}

@@example(ServeStartInput, #{});
@@example(ServeStatusInput, #{});
@@example(ServeStopInput, #{});
@@example(ServeStarted, #{ url: "http://127.0.0.1:8123/", started: true });
@@example(ServeStatus, #{ running: true, url: "http://127.0.0.1:8123/" });
@@example(ServeStatus, #{ running: false, url: null });
@@example(ServeStopped, #{ stopped: true });
