// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "./doctor.tsp";
import "./freecad-versions.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}env/freecad-probe/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.0",
      note: """
        `env/freecad-probe.schema.json` moves from `0.2.0` to `0.3.0`, provisional, for the probe that runs (bead `bhn-3ed7c`). The report gains `python`, the version of the Python FreeCAD runs its scripts with, and `round_trip`, whether a document of the kind the document export writes was saved, closed, opened again and read back. A `supported` or `deprecated` verdict now asks for both, a `python` and a `round_trip` of `true`, and for the two modules the document export imports beyond the three of the base cases, `JointObject` and `UtilsAssembly`, beside `Part`, `TechDraw` and `Assembly`. Migration note: no probe wrote a report before this version, so no stored report breaks. A producer adds `python` and `round_trip`, and the two modules, to a `supported` or `deprecated` report.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `env/freecad-probe.schema.json` (version `0.2.0`) is provisional and new. Its root, `FreecadProbeReport`, is the report of `benchhand freecad probe` (spec 015, FR-036 to FR-038). Its `verdict` is `supported`, `deprecated`, `unsupported` or `unknown`: an absent or refused FreeCAD gets no report, and the lookup's refusal is the answer (ruling D3). It holds the `executable` and `found_via`, one of `environment`, `managed`, `path`, `macos-app` and `appimage`, the `version` read, its `version_status` in the list, or `unlisted`, and `modules`, one boolean per module. `facts` are `env/doctor`'s `DoctorFact` and `fix` is doctor's fix text, so doctor and the probe say the same thing. An `allOf` of conditionals asks a `supported` or `deprecated` verdict for a `version`, a `version_status` of the same value and `modules` that hold each of the three required modules, `Part`, `TechDraw` and `Assembly`, with every module `true`, and asks `deprecated`, `unsupported` and `unknown` for a `fix`. A `version_status` of `unlisted` allows only the verdict `unknown`. `version_status` has no `removed`: the lookup refuses a removed version, so it gets no report, and a `candidate` is reported as `unlisted` (FR-054). Spec 015 owns it. Migration note: none, because the contract is new.\n
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `env/freecad-probe.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Env.FreecadProbe;

/** Provisional: the FreeCAD probe's report (spec 015, FR-036 to FR-039, FR-057; ADR-0005) on the FreeCAD the lookup selected, run headless. An absent or refused FreeCAD, a removed version among them, gets no report: the lookup's refusal is the answer (ruling D3). verdict says whether this FreeCAD can be used: supported and deprecated need a listed version of that status, a clean exit, the Python version, the modules Part, TechDraw, Assembly, JointObject and UtilsAssembly imported, with no other module failed, and a document round trip that passed. An unlisted selection is always unknown (FR-009, FR-057). version_status says only what the list holds for the version. facts and fix are env/doctor's, so doctor and the probe say the same thing */
@summary("benchhand FreeCAD probe report, provisional")
@id("${ID_PREFIX}env/freecad-probe.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ verdict: #{ `const`: "supported" } } },
      then: #{
        required: #["version", "python", "modules", "round_trip"],
        properties: #{
          version_status: #{ `const`: "supported" },
          modules: #{
            required: #[
              "Part",
              "TechDraw",
              "Assembly",
              "JointObject",
              "UtilsAssembly"
            ],
            additionalProperties: #{ `const`: true },
          },
          round_trip: #{ `const`: true },
        },
      },
    },
    #{
      `if`: #{ properties: #{ verdict: #{ `const`: "deprecated" } } },
      then: #{
        required: #["version", "python", "modules", "round_trip", "fix"],
        properties: #{
          version_status: #{ `const`: "deprecated" },
          modules: #{
            required: #[
              "Part",
              "TechDraw",
              "Assembly",
              "JointObject",
              "UtilsAssembly"
            ],
            additionalProperties: #{ `const`: true },
          },
          round_trip: #{ `const`: true },
        },
      },
    },
    #{
      `if`: #{
        properties: #{ verdict: #{ `enum`: #["unsupported", "unknown"] } },
      },
      then: #{ required: #["fix"] },
    },
    #{
      `if`: #{
        required: #["version_status"],
        properties: #{ version_status: #{ `const`: "unlisted" } },
      },
      then: #{ properties: #{ verdict: #{ `const`: "unknown" } } },
    }
  ]
)
model FreecadProbeReport {
  verdict: FreecadProbeVerdict;

  /** The FreeCADCmd the lookup selected and the probe ran */
  @minLength(1)
  executable: string;

  found_via: FreecadLookupSource;

  /** The version FreeCADCmd reported; absent when it reported none */
  version?: Env.FreecadVersions.FreecadVersionNumber;

  version_status: FreecadListedStatus;

  /** The version of the Python FreeCAD runs its scripts with, as it reports it, such as 3.11.13. Absent when the job gave no report */
  @minLength(1)
  python?: string;

  /** Whether each module the probe checked imported, by name: Part, TechDraw and Assembly, the base cases (FR-039), and JointObject and UtilsAssembly, which the document export imports. A module the job didn't report is false, so a supported or deprecated verdict needs all five keys. Absent when the job gave no report */
  modules?: Record<boolean>;

  /** Whether a document of the kind the document export writes was saved, closed, opened again and read back with what it held. Absent when no job ran */
  round_trip?: boolean;

  /** What the probe found, as env/doctor's named facts, such as the version, the location and the supported versions. A location under the home folder shows it as ~ */
  facts: Env.Doctor.DoctorFact[];

  /** The step that resolves a deprecated, unsupported or unknown verdict, as env/doctor's fix text. Required for those verdicts */
  @minLength(1)
  fix?: string;
}

/** supported: a supported version that exited cleanly, imported Part, TechDraw, Assembly, JointObject and UtilsAssembly, and passed a document round trip. deprecated: the same, for a deprecated version. unsupported: a listed version with a failed or missing import, a failed round trip or a non-zero exit. unknown: an unlisted, candidate or unreadable version that --allow-unsupported let run, whatever its imports and exit, so no check that depends on FreeCAD may pass (FR-009, FR-057) */
union FreecadProbeVerdict {
  "supported",
  "deprecated",
  "unsupported",
  "unknown",
}

/** What the list holds for the version: its status, or unlisted when the list doesn't hold it or no version was read. A candidate is reported as unlisted, because the lookup treats it as one (FR-054). removed is not here: the lookup refuses a removed version, so it gets no report (FR-009, FR-037) */
union FreecadListedStatus {
  "supported",
  "deprecated",
  "unlisted",
}

/** The place of the lookup order that found the executable: the FREECADCMD variable, benchhand's managed install, PATH, the macOS app bundle or the AppImage location (FR-005) */
union FreecadLookupSource {
  "environment",
  "managed",
  "path",
  "macos-app",
  "appimage",
}

// The first list holds 1.1.4 only as a candidate (FR-054), so the passing and failed-import examples use 1.2.0, a
// hypothetical qualified version, and the unknown example is 1.1.4 itself, run under --allow-unsupported.
@@example(
  FreecadProbeReport,
  #{
    verdict: "supported",
    executable: "/Applications/FreeCAD.app/Contents/Resources/bin/freecadcmd",
    found_via: "macos-app",
    version: "1.2.0",
    version_status: "supported",
    python: "3.11.13",
    modules: #{
      Part: true,
      TechDraw: true,
      Assembly: true,
      JointObject: true,
      UtilsAssembly: true,
    },
    round_trip: true,
    facts: #[
      #{ name: "version", value: "1.2.0" },
      #{
        name: "location",
        value: "/Applications/FreeCAD.app/Contents/Resources/bin/freecadcmd",
      }
    ],
  }
);
@@example(
  FreecadProbeReport,
  #{
    verdict: "unsupported",
    executable: "/usr/bin/freecadcmd",
    found_via: "path",
    version: "1.2.0",
    version_status: "supported",
    python: "3.11.13",
    modules: #{
      Part: true,
      TechDraw: false,
      Assembly: true,
      JointObject: true,
      UtilsAssembly: true,
    },
    round_trip: true,
    facts: #[
      #{ name: "version", value: "1.2.0" },
      #{ name: "location", value: "/usr/bin/freecadcmd" },
      #{ name: "missing_modules", value: "TechDraw" }
    ],
    fix: "Install a FreeCAD 1.2.0 build with the TechDraw workbench.",
  }
);
@@example(
  FreecadProbeReport,
  #{
    verdict: "unknown",
    executable: "/opt/freecad-1.1.4/bin/freecadcmd",
    found_via: "environment",
    version: "1.1.4",
    version_status: "unlisted",
    python: "3.11.13",
    modules: #{
      Part: true,
      TechDraw: true,
      Assembly: true,
      JointObject: true,
      UtilsAssembly: true,
    },
    round_trip: true,
    facts: #[
      #{ name: "version", value: "1.1.4" },
      #{ name: "location", value: "/opt/freecad-1.1.4/bin/freecadcmd" }
    ],
    fix: "FreeCAD 1.1.4 is not a supported version yet, so results under it are UNKNOWN. Use a supported FreeCAD once the list holds one.",
  }
);
