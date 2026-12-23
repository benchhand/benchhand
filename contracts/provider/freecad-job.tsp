// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../common/finding.tsp";
import "./protocol.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/provider/freecad-job/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.0",
      note: """
        `provider/freecad-job.schema.json` 0.3.0 adds `cad-app/document-export` to `FreecadJobHook`, with its params and result in the `JobSpec` and `FreecadJobResult` rules (bead bhn-hdcaj.17). Migration note: none: the change is additive.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `provider/freecad-job.schema.json` (version `0.2.0`) is provisional and new. It holds the two files that pass between the FreeCAD provider's job runner and a FreeCAD job, a separate `freecadcmd` process (spec 015, FR-027 to FR-029 and FR-048). Its root, `FreecadJob`, is either file, an `anyOf` of `JobSpec` and `JobResult`. `JobSpec` holds the `run_id`, fresh for each call, the `hook`, one of `cad-app/drawing`, `cad-app/assembly` and `cad-app/fem`, its `params` and the `result_path`. An `allOf` of conditionals gives `params` the `provider/protocol` params model of the named hook, `CadAppDrawingParams`, `CadAppAssemblyParams` or `CadAppFemParams`. The `result_path` lies in the call's private scratch folder, outside the request's `outDir` (FR-068). `JobSpec` carries no deadline: spec 010's host owns the hook's deadline and sends `$/cancelRequest` (FR-062). `cad-app/unfold` isn't a job hook, because it runs flatmat outside FreeCAD (CAD-libraries D-44). `JobResult` holds the `run_id`, a `status` of `ok` or `failed`, and either `result`, one of the `provider/protocol` result models `CadAppDrawingResult`, `CadAppAssemblyResult` and `CadAppFemResult`, or `finding`, one `common/finding` `Finding`. Its conditionals ask `ok` for a `result` and no `finding`, and `failed` for a `finding` and no `result`. Both objects are closed. The contract adds no hook payload: each hook's own spec adds that to `provider/protocol`. Spec 015 owns it. Migration note: none, because the contract is new.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `provider/freecad-job.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Provider.FreecadJob;

/** Provisional: the two files that pass between the FreeCAD provider's job runner and a FreeCAD job, a separate freecadcmd process (spec 015, FR-027 to FR-029, FR-048). The runner writes a JobSpec and the job writes a JobResult back, both in the call's scratch folder, and the root is either file. params and result refer to the params and result models that each hook's own spec adds to provider/protocol; this contract adds no hook payload */
@summary("benchhand FreeCAD job shapes, provisional")
@id("https://benchhand.dev/contracts/provider/freecad-job.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
union FreecadJob {
  JobSpec,
  FreecadJobResult,
}

/** A run's id: fresh for each call, and copied into the result so a stale result is refused (FR-029) */
@pattern("^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
@extension("not", #{ pattern: "[\\u0000-\\u001f\\u007f]" })
scalar FreecadJobRunId extends string;

/** A cad-app hook that runs as a FreeCAD job. cad-app/unfold runs flatmat outside FreeCAD (CAD-libraries D-44), so it isn't one */
union FreecadJobHook {
  "cad-app/drawing",
  "cad-app/assembly",
  "cad-app/fem",
  "cad-app/document-export",
}

/** ok: the hook ran and result holds its result. failed: the job couldn't give a result, and finding says why */
union FreecadJobStatus {
  "ok",
  "failed",
}

/** What the runner hands a FreeCAD job. It carries no deadline: spec 010's host owns the hook's deadline and sends $/cancelRequest, and the runner then ends the job's group (FR-062) */
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ hook: #{ `const`: "cad-app/drawing" } } },
      then: #{
        properties: #{
          params: #{ $ref: "protocol.schema.json#/$defs/CadAppDrawingParams" },
        },
      },
    },
    #{
      `if`: #{ properties: #{ hook: #{ `const`: "cad-app/assembly" } } },
      then: #{
        properties: #{
          params: #{ $ref: "protocol.schema.json#/$defs/CadAppAssemblyParams" },
        },
      },
    },
    #{
      `if`: #{ properties: #{ hook: #{ `const`: "cad-app/fem" } } },
      then: #{
        properties: #{
          params: #{ $ref: "protocol.schema.json#/$defs/CadAppFemParams" },
        },
      },
    },
    #{
      `if`: #{ properties: #{ hook: #{ `const`: "cad-app/document-export" } } },
      then: #{
        properties: #{
          params: #{
            $ref: "protocol.schema.json#/$defs/CadAppDocumentExportParams",
          },
        },
      },
    }
  ]
)
model JobSpec {
  run_id: FreecadJobRunId;
  hook: FreecadJobHook;

  /** The hook's params, as the params model of the hook named in hook */
  params: Provider.Protocol.HookParamsBase;

  /** Where the job writes its JobResult: a path inside the call's private scratch folder, outside the request's outDir, which the runner removes before it answers (FR-068) */
  result_path: Provider.Protocol.AbsPath;
}

/** What a FreeCAD job writes back. An ok result carries the hook's result and no finding; a failed one carries one finding and no result. The runner refuses a result that isn't complete JSON, fails this contract or carries another run_id (FR-029) */
@id("https://benchhand.dev/contracts/provider/freecad-job/JobResult.json")
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ status: #{ `const`: "ok" } } },
      then: #{ required: #["result"], not: #{ required: #["finding"] } },
    },
    #{
      `if`: #{ properties: #{ status: #{ `const`: "failed" } } },
      then: #{ required: #["finding"], not: #{ required: #["result"] } },
    }
  ]
)
model FreecadJobResult {
  /** The JobSpec's run_id */
  run_id: FreecadJobRunId;

  status: FreecadJobStatus;

  /** With ok: the hook's result, as the result model of the JobSpec's hook */
  result?:
    | Provider.Protocol.CadAppDrawingResult
    | Provider.Protocol.CadAppAssemblyResult
    | Provider.Protocol.CadAppFemResult
    | Provider.Protocol.CadAppDocumentExportResult;

  /** With failed: the one finding that says why, its text capped at the sink (FR-035, FR-067) */
  finding?: Common.Finding.Finding;
}

@@example(
  FreecadJob,
  #{
    run_id: "3f2a9c1e7b5d4086a1c2e3f405162738",
    status: "failed",
    finding: #{
      code: "freecad.job_result_invalid",
      severity: "error",
      message: "The job ended without writing a result.",
      subject: "cad-app/drawing",
    },
  }
);
@@example(
  JobSpec,
  #{
    run_id: "3f2a9c1e7b5d4086a1c2e3f405162738",
    hook: "cad-app/drawing",
    params: #{
      projectRoot: "/home/ada/projects/gearbox",
      outDir: "/home/ada/projects/gearbox/.benchhand/out/drawing-0007",
      input: #{ part: "GB-001" },
    },
    result_path: "/tmp/benchhand-freecad-job-3f2a9c1e/result.json",
  }
);
@@example(
  FreecadJobResult,
  #{
    run_id: "3f2a9c1e7b5d4086a1c2e3f405162738",
    status: "ok",
    result: #{
      coverage: #{ status: "pass" },
      artifacts: #[
        #{
          path: "/home/ada/projects/gearbox/.benchhand/out/drawing-0007/GB-001.pdf",
          mediaType: "application/pdf",
          role: "drawing",
          bytes: 48211,
          sha256: "9c4e2a7b1d0f3e6a5b8c7d2e1f0a9b8c7d6e5f4a3b2c1d0e9f8a7b6c5d4e3f2a",
        }
      ],
    },
  }
);
@@example(
  FreecadJobResult,
  #{
    run_id: "3f2a9c1e7b5d4086a1c2e3f405162738",
    status: "failed",
    finding: #{
      code: "freecad.module_missing",
      severity: "error",
      message: "FreeCAD couldn't import TechDraw, which cad-app/drawing needs.",
      action: "Install a FreeCAD build with the TechDraw workbench, or run benchhand setup.",
      subject: "cad-app/drawing",
    },
  }
);
