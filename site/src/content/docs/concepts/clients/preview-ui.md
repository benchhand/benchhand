---
title: The preview UI
description: The companion page, the builds index and the viewer that benchhand serve shows in your browser.
sidebar:
  order: 2
---

## Open the preview

`benchhand serve` is a small preview host for one project.
It listens on `127.0.0.1` only, on a free port unless you pass `--port`, and prints its URL:

```sh
benchhand serve --project . --open
```

The agent can start the same host from its session with `serve.start`, which returns the URL.
`serve.status` says whether it runs, and `serve.stop` stops it.
It runs inside the MCP server, so it also stops when the session ends.

Everything is local: the pages are served from your machine, to your machine.
The preview reads the project's saved versions, their kept builds and the record.
It writes nothing to the project, and it saves, builds and approves nothing.
An approval is always given in the conversation, as [Approvals](/concepts/process/approvals/) describes.

## The pages

| Page | What it shows |
|---|---|
| The companion, at `/` | One page for the saved versions. For each version it shows the record and its files, the model in 3D, the parts, the check results, the decisions, the requirements and the explorations. It shows the flow's stages under their phases, and it can compare two versions. It updates as the agent saves, builds and releases. |
| The builds index, at `/builds` | Each saved version, newest first, with its kept build, and links to that build's viewer and report. |
| A build's files, at `/v/<version>/<role>` | One output of a kept build, such as its viewer page or its report, checked against the build's receipt as it is served. |

The companion reads the read API under `/api/`, whose answers are the [serve contracts](/reference/contracts/serve/project/), and the live stream `/api/events`.
Only a version with a kept build has a model or check results to show.

## The viewer

Each build writes its viewer as a file, `viewer/index.html` with `viewer/product.glb`, so it opens without the preview host too.
A release zip carries it as `viewer.html`.
The companion shows the same model of the version you pick.
In it, a click picks the part under the cursor, and a click again on the same spot steps to the part behind it.
Customer equipment is drawn translucent around the product's own parts.
