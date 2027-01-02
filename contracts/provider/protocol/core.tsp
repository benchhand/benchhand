// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The lifecycle messages, the hook declarations and the hook-base params and result. Part of provider/protocol: protocol.tsp imports it, in order.

import "@typespec/json-schema";
import "../../common/runtime.tsp";

using TypeSpec.JsonSchema;

namespace Provider.Protocol;

@minValue(1)
@maxValue(9007199254740991)
scalar RequestId extends integer;

@minValue(1)
scalar ProtocolVersion extends integer;

union HookKind {
  "kernel",
  "cad-app",
  "solver",
  "dynamics",
  "collision",
  "renderer",
  "viewer",
  "process-check",
  "store",
  "policy",
  "cli",
}

@pattern("^[a-z][a-z0-9-]{0,63}$")
scalar HookId extends string;

@pattern("^([a-z][a-z0-9-]*|x-[a-z0-9-]+)$")
scalar FeatureName extends string;

/** Absolute POSIX path. */
@pattern("^/")
@minLength(2)
@extension("x-keyword-order", #["pattern", "minLength"])
scalar AbsPath extends string;

/** A SHA-256 digest, 64 lowercase hex digits. The not refuses a final newline, which a pattern's $ admits in some engines */
@pattern("^[0-9a-f]{64}$")
@extension("not", #{ pattern: "[\\u0000-\\u001f\\u007f]" })
scalar Sha256 extends string;

/** A `cli` entry's name, which the manifest and `cli/run` share. */
@pattern("^[a-z][a-z0-9-]*$")
scalar CliCommandName extends string;

model HookDecl {
  kind: HookKind;
  id: HookId;

  /** The hook may run again, in a fresh process, after the process that ran it died without a reply (ADR-0028 decision 5, ADR-0036). Absent means false, so a hook that doesn't declare it is never replayed. The host takes a hook as idempotent only when the manifest and the initialize reply both declare it */
  idempotent?: boolean;
}

model ErrorObject {
  code: integer;
  message: string;
  data: {
    code:
      | "parse-error"
      | "invalid-request"
      | "method-not-found"
      | "invalid-params"
      | "internal-error"
      | "protocol-version-unsupported"
      | "required-feature-missing"
      | "not-initialized"
      | "message-too-large"
      | "request-cancelled"
      | "input-unsupported"
      | "external-missing";
    supported?: {
      min: ProtocolVersion;
      max: ProtocolVersion;
    };
    fix?: string;
    detail?: unknown;
  };
}

model Limits {
  @minValue(65536)
  @maxValue(16777216)
  maxMessageBytes?: integer;

  @minValue(1)
  @maxValue(16)
  maxInFlight?: integer;
}

model InitializeParams {
  protocolVersion: ProtocolVersion;
  minProtocolVersion?: ProtocolVersion;
  host: {
    name: "benchhand";
    version: string;
  };
  capabilities: {
    @uniqueItems
    hooks: HookKind[];

    @uniqueItems
    features: FeatureName[];
  };
  limits: Limits;
  projectRoot?: AbsPath;
}

model InitializeResult {
  protocolVersion: ProtocolVersion;
  provider: {
    name: string;
    version: string;

    /** The provider's code digest, computed once per process. The provider reports it and the host doesn't verify it. What it hashes: specs/010-provider-runtime/research.md, R14. */
    codeDigest?: Sha256;
  };

  @minItems(1)
  hooks: HookDecl[];

  features: {
    required: FeatureName[];
    optional: FeatureName[];
  };
  limits: Limits;
  needs: Needs;

  /** The runtime report of the provider's process, such as FreeCAD's version and each addon's commit, sent once per process. The provider reports it and the host doesn't verify it. The host keeps it for that process, and spec 011's provenance stamp carries it. Its one shape is common/runtime's RuntimeReport. */
  runtime?: Common.Runtime.RuntimeReport;
}

model Needs {
  freecad: boolean;
  chromium: boolean;
  network: boolean;
}

model CancelParams {
  id: RequestId;
}

model ProgressParams {
  id: RequestId;

  @minValue(0)
  @maxValue(1)
  fraction?: float64;

  @maxLength(500)
  message?: string;

  @maxLength(80)
  stage?: string;
}

model LogParams {
  level: "debug" | "info" | "warning" | "error";

  @maxLength(4000)
  message: string;

  data?: unknown;
}

model Artifact {
  path: AbsPath;
  mediaType: string;

  @pattern("^[a-z][a-z0-9-]*$")
  role: string;

  @minValue(0)
  bytes: integer;

  sha256: Sha256;
}

@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ status: #{ `const`: "unknown" } } },
      then: #{ required: #["reason"] },
    }
  ]
)
model Coverage {
  status: "pass" | "fail" | "unknown";
  reason?: string;
}

model HookParamsBase {
  projectRoot: AbsPath;
  outDir: AbsPath;
  input: {
    ...Record<unknown>;
  };

  /** The seconds left on the host's deadline for this request as its first byte went out: a slot wait has taken its share (ADR-0028 decision 5, ADR-0036). The host sends it only to a provider that lists the feature `deadline`, so a provider that doesn't list it gets none */
  @minValueExclusive(0)
  deadlineSeconds?: float64;
}

/** Whether a hook's job ran on a warm process (ADR-0028 decision 7, ADR-0036). `reason`, required when `warm` is false, says why the job ran cold. The list of reasons is open. A result without `warm` reads as cold: the host credits no warm run that the provider didn't report */
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ warm: #{ `const`: false } } },
      then: #{ required: #["reason"] },
    }
  ]
)
model HookWarm {
  warm: boolean;

  @minLength(1)
  @maxLength(200)
  reason?: string;
}

model HookResultBase {
  coverage: Coverage;
  artifacts: Artifact[];
  nondeterministic?: boolean;
  output?: {
    ...Record<unknown>;
  };

  /** Whether the job ran on a warm process, and why not when it didn't. Absent reads as cold */
  warm?: HookWarm;
}

@@example(HookDecl, #{ kind: "kernel", id: "build123d" });

@@example(HookDecl, #{ kind: "kernel", id: "inspect", idempotent: true });

@@example(
  ErrorObject,
  #{
    code: -32602,
    message: "params.input.parts is missing",
    data: #{ code: "invalid-params" },
  }
);

@@example(Limits, #{ maxMessageBytes: 16777216, maxInFlight: 4 });

@@example(
  InitializeParams,
  #{
    protocolVersion: 1,
    host: #{ name: "benchhand", version: "0.1.0" },
    capabilities: #{ hooks: #["kernel"], features: #["progress", "cancel"] },
    limits: #{ maxMessageBytes: 16777216, maxInFlight: 16 },
    projectRoot: "/work/lamp",
  }
);

@@example(
  InitializeResult,
  #{
    protocolVersion: 1,
    provider: #{ name: "benchhand-build123d", version: "0.1.0" },
    hooks: #[#{ kind: "kernel", id: "build123d" }],
    features: #{ required: #[], optional: #["progress"] },
    limits: #{ maxInFlight: 4 },
    needs: #{ freecad: false, chromium: false, network: false },
  }
);

@@example(
  InitializeResult,
  #{
    protocolVersion: 1,
    provider: #{
      name: "benchhand-build123d",
      version: "0.1.0",
      codeDigest: "0854c321d7b5270dde084b908806a78f8f201ee929cf9316f75bf9a30ec8922a",
    },
    hooks: #[#{ kind: "kernel", id: "build123d" }],
    features: #{ required: #[], optional: #["progress"] },
    limits: #{ maxInFlight: 4 },
    needs: #{ freecad: false, chromium: false, network: false },
  }
);

@@example(
  InitializeResult,
  #{
    protocolVersion: 1,
    provider: #{
      name: "benchhand-freecad",
      version: "0.1.0",
      codeDigest: "0854c321d7b5270dde084b908806a78f8f201ee929cf9316f75bf9a30ec8922a",
    },
    hooks: #[#{ kind: "cad-app", id: "freecad" }],
    features: #{ required: #[], optional: #["progress"] },
    limits: #{ maxInFlight: 4 },
    needs: #{ freecad: true, chromium: false, network: false },
    runtime: #{
      name: "freecad",
      version: "1.0.2",
      addons: #[
        #{
          url: "https://github.com/shaise/FreeCAD_FastenersWB",
          commit: "e1f0d9c8b7a6958473625140f9e8d7c6b5a49382",
        }
      ],
    },
  }
);

@@example(Needs, #{ freecad: true, chromium: false, network: false });

@@example(CancelParams, #{ id: 7 });

@@example(
  ProgressParams,
  #{ id: 7, fraction: 0.25, message: "LMP-0003 built", stage: "build" }
);

@@example(
  LogParams,
  #{
    level: "warning",
    message: "fillet radius clamped to 0.4 mm",
    data: #{ pn: "LMP-0003" },
  }
);

@@example(
  Artifact,
  #{
    path: "/work/lamp/out/LMP-0003.step",
    mediaType: "model/step",
    role: "step",
    bytes: 48213,
    sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
  }
);

@@example(Coverage, #{ status: "pass" });

@@example(Coverage, #{ status: "unknown", reason: "no mesh for LMP-0004" });

@@example(
  HookParamsBase,
  #{
    projectRoot: "/work/lamp",
    outDir: "/work/lamp/out",
    input: #{ parts: #["LMP-0003"] },
  }
);

@@example(HookWarm, #{ warm: true });

@@example(HookWarm, #{ warm: false, reason: "no fork on the platform" });

@@example(
  HookResultBase,
  #{
    coverage: #{ status: "pass" },
    artifacts: #[
      #{
        path: "/work/lamp/out/LMP-0003.step",
        mediaType: "model/step",
        role: "step",
        bytes: 48213,
        sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
      }
    ],
    output: #{},
  }
);

@@example(
  HookResultBase,
  #{
    coverage: #{ status: "pass" },
    artifacts: #[],
    output: #{},
    warm: #{ warm: false, reason: "forced cold run" },
  }
);
