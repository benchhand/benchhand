// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "./doctor.tsp";
import "./freecad-versions.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/env/freecad-probe/")
namespace Env.FreecadProbe;

/** Provisional: the FreeCAD probe's report (spec 015, FR-036 to FR-039, FR-057; ADR-0005) on the FreeCAD the lookup selected, run headless. An absent or refused FreeCAD, a removed version among them, gets no report: the lookup's refusal is the answer (ruling D3). verdict says whether this FreeCAD can be used: supported and deprecated need a listed version of that status, a clean exit and the modules Part, TechDraw and Assembly reported and imported, with no other module failed. An unlisted selection is always unknown (FR-009, FR-057). version_status says only what the list holds for the version. facts and fix are env/doctor's, so doctor and the probe say the same thing */
@summary("benchhand FreeCAD probe report, provisional")
@id("https://benchhand.github.io/benchhand/contracts/env/freecad-probe.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ verdict: #{ `const`: "supported" } } },
      then: #{
        required: #["version", "modules"],
        properties: #{
          version_status: #{ `const`: "supported" },
          modules: #{
            required: #["Part", "TechDraw", "Assembly"],
            additionalProperties: #{ `const`: true },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ verdict: #{ `const`: "deprecated" } } },
      then: #{
        required: #["version", "modules", "fix"],
        properties: #{
          version_status: #{ `const`: "deprecated" },
          modules: #{
            required: #["Part", "TechDraw", "Assembly"],
            additionalProperties: #{ `const`: true },
          },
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

  /** Whether each module of the probe's base cases imported, by name: Part, TechDraw and Assembly (FR-039). A module the job didn't report is false, so a supported or deprecated verdict needs all three keys. Absent when the job gave no report */
  modules?: Record<boolean>;

  /** What the probe found, as env/doctor's named facts, such as the version, the location and the supported versions. A location under the home folder shows it as ~ */
  facts: Env.Doctor.DoctorFact[];

  /** The step that resolves a deprecated, unsupported or unknown verdict, as env/doctor's fix text. Required for those verdicts */
  @minLength(1)
  fix?: string;
}

/** supported: a supported version that exited cleanly and imported Part, TechDraw and Assembly. deprecated: the same, for a deprecated version. unsupported: a listed version with a failed or missing import or a non-zero exit. unknown: an unlisted, candidate or unreadable version that --allow-unsupported let run, whatever its imports and exit, so no check that depends on FreeCAD may pass (FR-009, FR-057) */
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
    modules: #{ Part: true, TechDraw: true, Assembly: true },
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
    modules: #{ Part: true, TechDraw: false, Assembly: true },
    facts: #[
      #{ name: "version", value: "1.2.0" },
      #{ name: "location", value: "/usr/bin/freecadcmd" },
      #{ name: "missing_modules", value: "TechDraw" }
    ],
    fix: "Install a FreeCAD 1.2.0 build with the TechDraw workbench, or run benchhand setup to download FreeCAD 1.2.0.",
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
    modules: #{ Part: true, TechDraw: true, Assembly: true },
    facts: #[
      #{ name: "version", value: "1.1.4" },
      #{ name: "location", value: "/opt/freecad-1.1.4/bin/freecadcmd" }
    ],
    fix: "FreeCAD 1.1.4 is not a supported version yet, so results under it are UNKNOWN. Use a supported FreeCAD once the list holds one.",
  }
);
