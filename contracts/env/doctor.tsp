// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../provider/warm-state.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/env/doctor/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `env/doctor.schema.json` moves from 0.2.0 to 0.3.0.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `env/doctor.schema.json` 0.2.0 adds the optional `warm` to `DoctorCheck`, the warm-up state of a provider environment (spec 009, FR-024; ledger 009-M6; bead `bhn-84ii`). It is a `$ref` to `provider/warm-state.schema.json`'s `WarmState`, which spec 010 owns, and no field of it is copied here. Only an environment check (`provider.environment.<name>`) carries it. A check without `warm` is valid as before, so the schema accepts every instance that `0.1.0` accepted. This is an additive minor change. Migration note: none, because the field is optional and no reader of `0.1.0` needs it.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `env/doctor.schema.json` (version `0.1.0`) is provisional. Its root, `DoctorInput`, holds the arguments of `env.doctor`, which `benchhand doctor` and the MCP tool share (spec 009, FR-019 to FR-031). The root carries the `envDoctorTool` descriptor, and the payload is `DoctorReport`. The report's `status` is `pass`, `fail` or `unknown`, and it covers the required checks only (FR-022):
        
        - `fail` when a required check fails;
        - otherwise `unknown` when a required check is unknown, or when every required check is skipped;
        - otherwise `pass`. A required check that warns or is skipped counts toward `pass`.
        
        An optional check never changes the status, and FreeCAD's check is optional (FR-028). An aggregate that couldn't be assessed is `unknown`, the envelope's shared verdict, and never `not_assessed`. Each `DoctorCheck` has a status from `CheckStatus`. An `if` and `then` ask a `skip` or an `unknown` for its `reason`, and a second pair asks a `warn`, a `fail` or an `unknown` for its `fix`. A check's `id` follows the finding code's segments, so `doctor.<id>.<status>` is a finding code. The doctor service maps a provider name's hyphens to underscores. Version `0.1.0` holds no warm-up state, because spec 010's state model hadn't merged; `0.2.0` adds it. The generated Python model leaves out the conditionals. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Env.Doctor;

const envDoctorTool: Tool.Descriptor.ToolDescriptor = #{
  name: "env.doctor",
  title: "Check the machine",
  description: "Reports each prerequisite on this machine with its status, and the fix for each that isn't met: uv, `benchhand.toml`, the provider manifests and environments, Chromium and the viewer cache, FreeCAD against the supported list, and the registered hosts. In a project whose profile enables FEA, it also checks the solver. Installs, downloads and starts nothing.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

/** Provisional: the arguments of env.doctor, which benchhand doctor and the MCP tool share (spec 009, FR-019 to FR-031). The payload is DoctorReport, whose status covers the required checks only */
@summary("benchhand doctor arguments, provisional")
@id("https://benchhand.dev/contracts/env/doctor.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
@extension("x-tool", envDoctorTool)
@extension("x-tool-payload", DoctorReport)
model DoctorInput {
  /** Accept a FreeCAD that isn't on the supported list. The report then sets results_unknown (FR-029) */
  allow_unsupported?: boolean = false;
}

/** The doctor report. status covers the required checks only, folded as FR-022 says: fail when a required check fails; otherwise unknown when a required check is unknown, or when every required check is skipped; otherwise pass, when each required check passes, warns or is skipped and at least one isn't skipped. A required warn or skip counts toward pass. An optional check never changes status, whatever its own status, so an optional unknown or fail leaves a pass as it is; it still carries its fix. The FreeCAD check and the viewer's three.js check are optional (FR-028), so a FreeCAD that warns, or isn't found, leaves the report passing. An aggregate that couldn't be assessed is unknown, the shared unknown verdict of the envelope, and never not_assessed. The envelope's verdict is this status */
model DoctorReport {
  status: DoctorStatus;

  /** Every check, in the order of its source (research R7) */
  checks: DoctorCheck[];

  /** The run accepted a FreeCAD that isn't on the supported list: true only with allow_unsupported and an unlisted version (FR-029) */
  results_unknown: boolean;

  /** The running benchhand version */
  @minLength(1)
  benchhand_version: string;

  /** How long the run took, in milliseconds */
  @minValue(0)
  elapsed_ms: integer;
}

/** The report's status, folded from the required checks (FR-022). unknown is the envelope's verdict for an aggregate that couldn't be assessed */
union DoctorStatus {
  "pass",
  "fail",
  "unknown",
}

/** One check of one owner. A skip and an unknown say why in reason; a warn, a fail and an unknown carry the fix that resolves them, which never names mise (FR-010, FR-020, FR-021). An environment check (provider.environment.<name>) also holds the environment's warm-up state in warm (FR-024) */
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ status: #{ `enum`: #["skip", "unknown"] } } },
      then: #{ required: #["reason"] },
    },
    #{
      `if`: #{
        properties: #{ status: #{ `enum`: #["warn", "fail", "unknown"] } },
      },
      then: #{ required: #["fix"] },
    }
  ]
)
model DoctorCheck {
  /** The check's stable id, such as uv, freecad or provider.environment.kernel_cadquery. Its segments follow the finding code's, so doctor.<id>.<status> is a finding code. A provider name's hyphens become underscores, and the doctor service fails closed when two names map to one id */
  @pattern("^[a-z][a-z0-9_]*(\\.[a-z0-9_]+)*$")
  id: string;

  /** A short human name */
  @minLength(1)
  title: string;

  /** The component that owns the check, such as provider-runtime */
  @minLength(1)
  owner: string;

  /** Whether the check counts toward the report's status */
  required: boolean;

  status: CheckStatus;

  /** Why the check was skipped, or why it couldn't be assessed. Required for skip and unknown */
  @minLength(1)
  reason?: string;

  /** The step that resolves the check. Required for warn, fail and unknown */
  @minLength(1)
  fix?: string;

  /** What the check found, from the check's own list of named facts, such as the FreeCAD version, its location and the supported versions. A location under the home folder shows it as ~ (FR-028, FR-065) */
  facts?: DoctorFact[];

  /** The environment's warm-up state, for an environment check (FR-024). It is spec 010's WarmState, which owns its shape */
  warm?: Provider.Warm.WarmState;
}

/** A check's status. unknown never counts as a pass (FR-020) */
union CheckStatus {
  "pass",
  "warn",
  "fail",
  "skip",
  "unknown",
}

/** One named fact a check found, as text */
model DoctorFact {
  @minLength(1)
  name: string;

  value: string;
}

@@example(DoctorInput, #{ allow_unsupported: false });
@@example(DoctorInput, #{ allow_unsupported: true });
@@example(
  DoctorReport,
  #{
    status: "pass",
    checks: #[
      #{
        id: "uv",
        title: "uv",
        owner: "cli",
        required: true,
        status: "pass",
        facts: #[#{ name: "version", value: "0.9.7" }],
      },
      #{
        id: "config",
        title: "benchhand.toml",
        owner: "cli",
        required: true,
        status: "pass",
      },
      #{
        id: "freecad",
        title: "FreeCAD",
        owner: "freecad-runtime",
        required: false,
        status: "warn",
        fix: "Run benchhand setup to download FreeCAD. Drawings, assemblies and FEA stay unavailable without it.",
        facts: #[#{ name: "supported_versions", value: "1.0, 1.1" }],
      },
      #{
        id: "fea.solver",
        title: "FEA solver",
        owner: "solver-provider",
        required: true,
        status: "skip",
        reason: "The project's profile doesn't enable FEA.",
      }
    ],
    results_unknown: false,
    benchhand_version: "0.1.0",
    elapsed_ms: 412,
  }
);
@@example(
  DoctorReport,
  #{
    status: "fail",
    checks: #[
      #{ id: "uv", title: "uv", owner: "cli", required: true, status: "pass" },
      #{
        id: "config",
        title: "benchhand.toml",
        owner: "cli",
        required: true,
        status: "fail",
        fix: "Remove the unknown key from ~/.config/benchhand/benchhand.toml.",
      },
      #{
        id: "freecad",
        title: "FreeCAD",
        owner: "freecad-runtime",
        required: false,
        status: "fail",
        fix: "Install a supported FreeCAD, or run benchhand doctor --allow-unsupported.",
        facts: #[
          #{ name: "version", value: "0.21" },
          #{ name: "location", value: "~/Applications/FreeCAD.app" },
          #{ name: "supported_versions", value: "1.0, 1.1" }
        ],
      }
    ],
    results_unknown: false,
    benchhand_version: "0.1.0",
    elapsed_ms: 95,
  }
);
@@example(
  DoctorReport,
  #{
    status: "unknown",
    checks: #[
      #{ id: "uv", title: "uv", owner: "cli", required: true, status: "pass" },
      #{
        id: "provider.environment.kernel_cadquery",
        title: "kernel-cadquery environment",
        owner: "provider-runtime",
        required: true,
        status: "unknown",
        reason: "The provider runtime isn't installed.",
        fix: "Upgrade benchhand to a version with the provider runtime.",
      }
    ],
    results_unknown: false,
    benchhand_version: "0.1.0",
    elapsed_ms: 38,
  }
);
