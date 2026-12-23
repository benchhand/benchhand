// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../common/url.tsp";
import "../provider/protocol.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/env/setup/")
namespace Env.Setup;

const envSetupTool: Tool.Descriptor.ToolDescriptor = #{
  name: "env.setup",
  title: "Set up the machine",
  description: "Plans the steps that would install what is missing, and runs them when consent is given. Downloads FreeCAD only with its own consent. A step that needs FreeCAD is skipped when the download is declined or fails. Registers no host.",
  access: "admin",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: #{
    read_only: false,
    destructive: false,
    idempotent: true,
    open_world: true,
  },
};

/** Provisional: the arguments of env.setup, which benchhand setup runs (spec 009, FR-032 to FR-039, FR-067). Without apply the call returns the plan and changes nothing. An apply carries back the plan_sha256 of the plan the user reviewed; the body recomputes the plan and refuses a different digest with setup.plan_changed and the new plan, running no step. apply without consent, and download_freecad or download_solver without consent, are refused by the body with setup.consent_missing, not by this contract */
@summary("benchhand setup arguments, provisional")
@id("https://benchhand.dev/contracts/env/setup.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
@extension("x-tool", envSetupTool)
@extension("x-tool-payload", SetupResult)
@extension(
  "if",
  #{ properties: #{ apply: #{ `const`: true } }, required: #["apply"] }
)
@extension("then", #{ required: #["plan_sha256"] })
model SetupInput {
  /** Run the plan, not only report it */
  apply?: boolean = false;

  /** The user agreed to the plan, at the prompt or with --yes */
  consent?: boolean = false;

  /** The user agreed to the FreeCAD download, which needs consent too (FR-033, FR-035) */
  download_freecad?: boolean = false;

  /** The user agreed to the downloads of gmsh and CalculiX, which need consent too (design-v8.7 §6 Install, OA-19). Declined, a project with load cases keeps its solver steps planned and skipped, and the plan warns setup.solver_declined */
  download_solver?: boolean = false;

  /** The digest of the plan the user reviewed, SetupResult.plan_sha256 of the planning call. Required with apply (FR-067) */
  plan_sha256?: Provider.Protocol.Sha256;
}

/** The plan, or the run of it. plan_sha256 binds what the user reviewed: spec 011's canonical digest of the project root's resolved path, each step's id, kind, destination and branch, and each download's URL and SHA-256. Everything it binds is shown before approval (FR-067) */
model SetupResult {
  /** Whether any step ran */
  applied: boolean;

  /** The project root the plan was made for, by its resolved path, with ~ for the home folder (FR-065) */
  @minLength(1)
  project_root: string;

  /** The steps, in plan order; empty when nothing is missing */
  steps: SetupStep[];

  /** What stays unavailable, such as drawings, assemblies and FEA without FreeCAD; empty when nothing does (FR-035) */
  unavailable: string[];

  /** The digest of the plan (FR-067) */
  plan_sha256: Provider.Protocol.Sha256;
}

/** One step of the plan. Every step starts planned; with apply and consent it becomes done or failed. It is skipped when it needs FreeCAD and the download was declined, failed or refused on its SHA-256, or when its precondition doesn't hold, such as the main-line step outside a git repository. A manual step is printed, never run, and stays planned, as every step does without consent (FR-035, FR-037). A skipped step says why in skip_reason, and a failed step says what to run next in fix. The main-line step, whose id is record.main_line, names the branch it records, and no other step names one (FR-067) */
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ state: #{ `const`: "skipped" } } },
      then: #{ required: #["skip_reason"] },
    },
    #{
      `if`: #{ properties: #{ state: #{ `const`: "failed" } } },
      then: #{ required: #["fix"] },
    },
    #{
      `if`: #{ properties: #{ kind: #{ `const`: "manual" } } },
      then: #{
        properties: #{ state: #{ `const`: "planned" } },
        not: #{ required: #["destination"] },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ `const`: "record.main_line" } } },
      then: #{ required: #["branch"] },
      `else`: #{ not: #{ required: #["branch"] } },
    }
  ]
)
model SetupStep {
  /** The step's stable id, such as freecad.download */
  @pattern("^[a-z][a-z0-9_]*(\\.[a-z0-9_]+)*$")
  id: string;

  /** What the step does */
  @minLength(1)
  title: string;

  /** Why the step is needed */
  @minLength(1)
  reason: string;

  /** What the step would fetch, each shown before approval */
  downloads?: SetupDownload[];

  /** Where the step writes, with ~ for the home folder (FR-065). Absent for a manual step */
  @minLength(1)
  destination?: string;

  /** The branch the main-line step, record.main_line, records; required on that step and refused on any other. Spec 003's main-line service checks the name (FR-067) */
  @minLength(1)
  @extension("not", #{ pattern: "[\\u0000-\\u001f\\u007f]" })
  branch?: string;

  kind: StepKind;

  /** Whether the step needs FreeCAD */
  needs_freecad: boolean;

  state: StepState;

  /** Why the step was skipped. Required for skipped */
  @minLength(1)
  skip_reason?: string;

  /** What to run next, distinct for each kind of failure. Required for failed (FR-036) */
  @minLength(1)
  fix?: string;
}

/** One pinned download of a step. Its url and sha256 are its identity, which the plan digest binds */
model SetupDownload {
  /** What is fetched, such as FreeCAD 1.1 */
  @minLength(1)
  name: string;

  /** The source URL */
  url: Common.Url.https_url;

  /** The pinned SHA-256 of the fetched bytes */
  sha256: Provider.Protocol.Sha256;

  /** The size in bytes, when known */
  @minValue(0)
  size_bytes?: integer;
}

/** automatic: setup runs the step. manual: setup prints it and never runs it */
union StepKind {
  "automatic",
  "manual",
}

union StepState {
  "planned",
  "done",
  "skipped",
  "failed",
}

@@example(SetupInput, #{ apply: false });
@@example(
  SetupInput,
  #{
    apply: true,
    consent: true,
    download_freecad: false,
    plan_sha256: "0f1e2d3c4b5a69788796a5b4c3d2e1f00f1e2d3c4b5a69788796a5b4c3d2e1f0",
  }
);
@@example(
  SetupResult,
  #{
    applied: false,
    project_root: "~/projects/lamp",
    steps: #[],
    unavailable: #[],
    plan_sha256: "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  }
);
@@example(
  SetupResult,
  #{
    applied: false,
    project_root: "~/projects/lamp",
    steps: #[
      #{
        id: "record.main_line",
        title: "Record the main line",
        reason: "The record names no branch to seal versions on.",
        destination: "~/projects/lamp/design/product.yaml",
        branch: "main",
        kind: "automatic",
        needs_freecad: false,
        state: "planned",
      },
      #{
        id: "freecad.download",
        title: "Download FreeCAD",
        reason: "No FreeCAD was found.",
        downloads: #[
          #{
            name: "FreeCAD 1.1",
            url: "https://github.com/FreeCAD/FreeCAD/releases/download/1.1.0/FreeCAD_1.1.0-Linux-x86_64.AppImage",
            sha256: "9a1f3c5e7b9d1f3a5c7e9b1d3f5a7c9e1b3d5f7a9c1e3b5d7f9a1c3e5b7d9f1a",
            size_bytes: 812646400,
          }
        ],
        destination: "~/.local/share/benchhand/freecad",
        kind: "automatic",
        needs_freecad: false,
        state: "planned",
      },
      #{
        id: "system.libraries",
        title: "Install the system libraries",
        reason: "libGL is missing.",
        kind: "manual",
        needs_freecad: false,
        state: "planned",
      }
    ],
    unavailable: #[],
    plan_sha256: "0f1e2d3c4b5a69788796a5b4c3d2e1f00f1e2d3c4b5a69788796a5b4c3d2e1f0",
  }
);
@@example(
  SetupResult,
  #{
    applied: true,
    project_root: "~/projects/lamp",
    steps: #[
      #{
        id: "record.main_line",
        title: "Record the main line",
        reason: "The record names no branch to seal versions on.",
        destination: "~/projects/lamp/design/product.yaml",
        branch: "main",
        kind: "automatic",
        needs_freecad: false,
        state: "done",
      },
      #{
        id: "freecad.download",
        title: "Download FreeCAD",
        reason: "No FreeCAD was found.",
        downloads: #[
          #{
            name: "FreeCAD 1.1",
            url: "https://github.com/FreeCAD/FreeCAD/releases/download/1.1.0/FreeCAD_1.1.0-Linux-x86_64.AppImage",
            sha256: "9a1f3c5e7b9d1f3a5c7e9b1d3f5a7c9e1b3d5f7a9c1e3b5d7f9a1c3e5b7d9f1a",
          }
        ],
        destination: "~/.local/share/benchhand/freecad",
        kind: "automatic",
        needs_freecad: false,
        state: "skipped",
        skip_reason: "The FreeCAD download was declined.",
      },
      #{
        id: "provider.environment.freecad",
        title: "Build the FreeCAD provider's environment",
        reason: "The FreeCAD provider's environment is missing.",
        destination: "~/.cache/benchhand/envs",
        kind: "automatic",
        needs_freecad: true,
        state: "skipped",
        skip_reason: "It needs FreeCAD, and the download was declined.",
      }
    ],
    unavailable: #["drawings", "assemblies", "FEA"],
    plan_sha256: "0f1e2d3c4b5a69788796a5b4c3d2e1f00f1e2d3c4b5a69788796a5b4c3d2e1f0",
  }
);
