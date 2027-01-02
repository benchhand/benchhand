// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The report of a provider's `probe` subcommand (`benchhand <provider> probe`, spec 010, FR-051 to FR-054; beads
// bhn-sdf1k, bhn-3ed7c). Every provider that isn't FreeCAD answers with it as the `output` of its `cli/run` result;
// FreeCAD's own report is env/freecad-probe, which adds the listed-version verdicts. The report says what the
// provider needs, what the probe found for each need, and whether the provider can run, with named findings. It is
// never `ready` on a need that is missing or that nothing checked.

import "@typespec/json-schema";
import "./manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}provider/probe/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `provider/probe.schema.json` (version `0.1.0`) is provisional and new. Its root, `ProviderProbeReport`, is the `output` of the `probe` subcommand of every provider but FreeCAD (beads `bhn-sdf1k`, `bhn-3ed7c`). It holds the `provider`, a `verdict`, the `needs` with what the probe found for each, and the `findings`, and two optional fields: `environmentKey`, a sha256 over the programs the provider runs, which the host reads whatever the verdict, and `notice`, a licence notice. The verdict is `ready`, `missing` or `unknown`. An `allOf` of conditionals asks a `ready` verdict for every need `found` and no finding, a `missing` verdict for a need that is `missing` and a finding, and an `unknown` verdict for a finding, so a report can't pass with a missing or unchecked need. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Provider.Probe;

/** Provisional: what one provider's probe found. verdict says whether the provider can run on this machine: ready needs every need found and no finding, missing needs a need that isn't there, and unknown says that something couldn't be checked or wasn't. A need is never counted as found unless the probe ran or read what it names. findings name each reason, with the step that resolves it */
@summary("benchhand provider probe report, provisional")
@id("${ID_PREFIX}provider/probe.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ verdict: #{ `const`: "ready" } } },
      then: #{
        properties: #{
          needs: #{ items: #{ properties: #{ state: #{ `const`: "found" } } } },
          findings: #{ maxItems: 0 },
        },
      },
    },
    #{
      `if`: #{ properties: #{ verdict: #{ `const`: "missing" } } },
      then: #{
        properties: #{
          needs: #{
            contains: #{
              required: #["state"],
              properties: #{ state: #{ `const`: "missing" } },
            },
          },
          findings: #{ minItems: 1 },
        },
      },
    },
    #{
      `if`: #{ properties: #{ verdict: #{ `const`: "unknown" } } },
      then: #{ properties: #{ findings: #{ minItems: 1 } } },
    }
  ]
)
model ProviderProbeReport {
  /** The provider the report is of */
  provider: Provider.Manifest.ProviderName;

  verdict: ProbeVerdict;

  /** What the provider needs, each with what the probe found. A report lists at least one */
  @minItems(1)
  @maxItems(64)
  needs: ProbeNeed[];

  /** The named reasons the verdict isn't ready, none for ready */
  @maxItems(64)
  findings: ProbeFinding[];

  /** A sha256 over what the provider runs, its programs' versions and bytes, for a provider whose results are keyed by them. The host reads it whatever the verdict, so a provider gives it whenever it can compute it */
  @pattern("^[0-9a-f]{64}$")
  environmentKey?: string;

  /** A notice the provider owes its user about what it runs, such as a licence notice for a program it starts */
  @minLength(1)
  @maxLength(4096)
  notice?: string;
}

/** ready: every need found by a probe that ran or read it. missing: a need isn't there. unknown: a need couldn't be checked, or nothing checked it */
union ProbeVerdict {
  "ready",
  "missing",
  "unknown",
}

/** One thing the provider needs: a program, a library, a FreeCAD module or a working document round trip */
model ProbeNeed {
  /** The need's name, such as `gmsh` or `python-module:build123d` */
  @minLength(1)
  @maxLength(96)
  name: string;

  state: ProbeNeedState;

  /** The version the probe found, as the need reports it: for a Python module, the version its installed distribution records. It is recorded, not compared with the provider's lock, so a found need with a version says the module imports and which version it is, not that the version is the pinned one. Only for a found need that reports one */
  @minLength(1)
  @maxLength(128)
  version?: string;

  /** Where the probe found it. A location under the home folder shows it as ~ */
  @minLength(1)
  @maxLength(1024)
  location?: string;
}

/** found: the probe ran or read it. missing: it isn't there. unverified: it is there, and nothing checked that it works */
union ProbeNeedState {
  "found",
  "missing",
  "unverified",
}

/** A named reason for a verdict that isn't ready */
model ProbeFinding {
  /** The finding's name, owned by the provider, such as `solver.ccx_missing` */
  @pattern("^[a-z][a-z0-9_]*(\\.[a-z][a-z0-9_]*)+$")
  @maxLength(96)
  code: string;

  @minLength(1)
  @maxLength(1024)
  message: string;

  /** The step that resolves it */
  @minLength(1)
  @maxLength(1024)
  fix?: string;
}

@@example(
  ProviderProbeReport,
  #{
    provider: "dynamics-mujoco",
    verdict: "ready",
    needs: #[
      #{ name: "python-module:mujoco", state: "found", version: "4.2.0" },
      #{ name: "simulation:one-step", state: "found" }
    ],
    findings: #[],
  }
);
@@example(
  ProviderProbeReport,
  #{
    provider: "solver-calculix",
    verdict: "missing",
    needs: #[
      #{
        name: "gmsh",
        state: "found",
        version: "4.15.0",
        location: "~/.local/share/benchhand/freecad/1.1.4/bin/gmsh",
      },
      #{ name: "ccx", state: "missing" }
    ],
    findings: #[
      #{
        code: "solver.ccx_missing",
        message: "CalculiX (ccx) isn't in the FreeCAD install or on PATH, so no solve can run.",
        fix: "Run benchhand setup to install FreeCAD, which carries ccx.",
      }
    ],
  }
);
@@example(
  ProviderProbeReport,
  #{
    provider: "topopt-scikit",
    verdict: "unknown",
    needs: #[
      #{
        name: "python-module:scikit_topt",
        state: "found",
        version: "0.3.15",
      },
      #{ name: "optimisation:one-iteration", state: "unverified" }
    ],
    findings: #[
      #{
        code: "probe.unverified",
        message: "The optimiser is importable, and nothing ran it, so the probe can't say it works.",
      }
    ],
  }
);
