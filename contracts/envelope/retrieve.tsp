// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The input and the payload of result.retrieve, and its descriptor (spec 008, FR-039, FR-049, FR-053 and
// FR-054; data-model.md, "Retrieve request and retrieved part" and "The two tool descriptors"). The handle,
// the status, the verdict, the next action and the artifact are the envelope's and the provider protocol's,
// and the stamp is spec 011's; none is redefined here. The descriptor's values are spec 011 FR-058's, with the
// title, description and annotations of spec 008.

import "@typespec/json-schema";
import "./envelope.tsp";
import "../provider/protocol.tsp";
import "../tool/descriptor.tsp";
import "../tool/provenance.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/envelope/retrieve/")
namespace Envelope.Retrieve;

const resultRetrieveTool: Tool.Descriptor.ToolDescriptor = #{
  name: "result.retrieve",
  title: "Fetch the rest of a cut result",
  description: "Returns the next part of a result that was cut short, in the result's order, for the handle that the result carried. The handle is valid until the server session ends.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: #{
    read_only: true,
    destructive: false,
    idempotent: true,
    open_world: false,
  },
};

/** Provisional: the arguments of result.retrieve. The object is closed. The payload is RetrievedPart */
@summary("benchhand retrieve request, provisional")
@id("https://benchhand.github.io/benchhand/contracts/envelope/retrieve.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-tool", resultRetrieveTool)
@extension("x-tool-payload", RetrievedPart)
model RetrieveRequest {
  /** The handle from a truncated result's truncated.handle */
  handle: global.Envelope.Envelope.RetrieveHandle;
}

/** The payload of result.retrieve: the next part of a saved result. The retrieve envelope's own status is ok; whole_status and whole_verdict are the whole result's. The part's findings are the retrieve envelope's findings. After a fallback, the leading parts carry the saved whole's guidance, reason, next actions, artifacts and stamp, in that order, before any finding or payload slice (FR-054). A part that shows a stand-in for an item it can't hold sets lossy (FR-049) */
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ whole_status: #{ `const`: "ok" } } },
      `else`: #{ not: #{ required: #["whole_verdict"] } },
    },
    #{
      `if`: #{ properties: #{ whole_status: #{ `const`: "refused" } } },
      `else`: #{ not: #{ required: #["reason"] } },
    },
    #{ not: #{ required: #["payload", "metadata_continues"] } }
  ]
)
model RetrievedPart {
  /** The tool whose result this is a part of */
  tool: Tool.Descriptor.ToolName;

  /** The whole result's status, never the retrieve envelope's own ok */
  whole_status: global.Envelope.Envelope.EnvelopeStatus;

  /** The whole result's verdict, when it has one. Only on a whole result whose status is ok */
  whole_verdict?: global.Envelope.Envelope.Verdict;

  /** The part number. The part the original call showed is 1 */
  @minValue(2)
  part: integer;

  /** The next slice of the saved payload. It validates against the original tool's payload contract */
  payload?: unknown;

  /** The part holds a stand-in finding, envelope.part_unshowable, for an item it can't show. Only ever true */
  lossy?: true;

  /** The saved whole's guidance, or its next piece, in a leading part after a fallback */
  @minLength(1)
  guidance?: string;

  /** The saved whole's reason at its full length, or its next piece, in a leading part after a fallback of a refused result. Only on a whole result whose status is refused */
  @minLength(1)
  reason?: string;

  /** The next slice of the saved whole's next actions, in a leading part after a fallback */
  next_actions?: global.Envelope.Envelope.EnvelopeNextAction[];

  /** The next slice of the saved whole's artifacts, in a leading part after a fallback */
  artifacts?: Provider.Protocol.Artifact[];

  /** The saved whole's provenance stamp, whole, in a leading part after a fallback. The retrieve envelope's own provenance stamps the retrieve call. A stamp too large for an empty part is absent, and an envelope.part_unshowable stand-in with the subject /stamp takes its place */
  stamp?: Tool.Provenance.ProvenanceStamp;

  /** More of the saved metadata follows in the next part. Only ever true. A part that carries it carries no payload slice */
  metadata_continues?: true;
}

@@example(RetrieveRequest, #{ handle: "5d41402abc4b2a76b9719d911017c592" });

// The first example's tool and payload are hypothetical, as in the envelope's examples.
@@example(
  RetrievedPart,
  #{
    tool: "collision.check",
    whole_status: "ok",
    whole_verdict: "fail",
    part: 2,
    payload: #{ pairs: 30, interferences: 412 },
    lossy: true,
  }
);
@@example(
  RetrievedPart,
  #{
    tool: "version.seal",
    whole_status: "refused",
    part: 2,
    guidance: "Wait for the full check of the staged build, then seal again.",
    reason: "version.seal needs a completed staged build, and the full check of the staged build is still running",
    next_actions: #[
      #{
        tool: "jobs.status",
        arguments: #{ job_id: "3f9c1a7b02de" },
        reason: "the full check of the staged build is still running",
        needs_user: false,
      }
    ],
    artifacts: #[
      #{
        path: "/home/user/lamp/.benchhand/sealed/checks/v3/static/result.json",
        mediaType: "application/json",
        role: "check-result",
        bytes: 2048,
        sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
      }
    ],
    stamp: #{
      tool: "version.seal",
      benchhand_version: "0.3.0",
      contracts: #{
        input: #{
          id: "https://benchhand.github.io/benchhand/contracts/version/seal.schema.json",
          version: "0.3.0",
        },
        payload: #{
          id: "https://benchhand.github.io/benchhand/contracts/version/seal.schema.json#/$defs/VersionSealPayload",
          version: "0.3.0",
        },
      },
      arguments_sha256: "3f2a9c1e7b5d40868a1f6e2c9d3b7a5014e8c6f2a9d3b1e7c5f08a2d4b6e9c13",
      inputs: #[],
      providers: #[],
      cached: false,
    },
    metadata_continues: true,
  }
);
