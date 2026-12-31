// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The handover zip's okh.toml: a partial Open Know-How (OKH) export of the release, derived from the release manifest
// and the project's [project] table, and stored beside manifest.json before any zip is composed (design-v8.8 §M6.6;
// bead bhn-bn3w.9.19, M6.6b). The field names and the `okhv` value follow OKH v2.4 (https://github.com/iop-alliance/OpenKnowHow,
// src/schema/okh.schema.json). That schema is AGPL-3.0-or-later, which this repository's licence can't take, so it
// isn't vendored: this model is what an okh.toml is held to, and it is no OKH conformance check. The upstream schema
// requires name, repo, license, licensor and function; the file says in itself, in its [benchhand] table, which of
// them it lacks.

import "@typespec/json-schema";
import "./manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/okh/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `store/okh.schema.json` (version `0.2.0`) constrains `benchhand.missing` to the four lists the renderer can emit, chosen by whether `name` and `licensor` are present: `repo`, `license`, `function` with both; `repo`, `license`, `licensor`, `function` with `name` only; `name`, `repo`, `license`, `function` with `licensor` only; the five fields with neither. An `allOf` of four conditionals on the root does it. A hand-edited list such as `name`, `repo`, `function` for a file that holds both fields is now refused by the schema. That is shape polish and no credit path: `benchhand verify` compares the file byte for byte with the one it renders. The schema refuses instances it accepted before; no renderer output changes. The generated Python model leaves out the conditionals, so a reader checks a raw value with `benchhand_contracts.violations`. Migration note: none, because the renderer already emits only these lists.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `store/okh.schema.json` (version `0.1.0`) is provisional and new. Its root, `OkhManifest`, is the `okh.toml` of a release's handover zip (design-v8.8 §M6.6; bead `bhn-bn3w.9.19`, M6.6b), read as a TOML document, and it is a partial Benchhand export, never a complete OKH-LOSH manifest: the keys `okhv` (`2.4`), `version` and `release_date`, and the table `benchhand`, always; the keys `name`, `licensor`, `readme` and `bom`, each only when the release manifest or the project's `[project]` table holds its value, so an unknown field is left out and never given a placeholder, and no `name` or `organization` is invented. The `benchhand` table says the file is partial (`partial = true`), names the `manifest.json` it derives from (`source`), and lists the fields OKH requires that the file lacks (`missing`: `name`, `repo`, `license`, `licensor`, `function`, in that order); `repo`, `license` and `function` are always missing, as no Benchhand record holds them. `release_date` is the date of the approval, which no later `release.compose` changes. It is no OKH field: OKH leaves other keys open. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.Okh;

/** Provisional: the okh.toml of a release's handover zip, in the field names of OKH v2.4. It is a partial Benchhand export, not an OKH-LOSH manifest a recipient can submit: version and release_date are always known, name, licensor, readme and bom are present only when the release manifest or the project's [project] table holds their value, and the benchhand table lists what the file lacks. The object is closed */
@summary("OkhManifest")
@id("https://benchhand.dev/contracts/store/okh.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension(
  "allOf",
  #[
    #{
      `if`: #{ required: #["name", "licensor"] },
      then: #{
        properties: #{
          benchhand: #{
            properties: #{
              missing: #{ `const`: #["repo", "license", "function"] },
            },
          },
        },
      },
    },
    #{
      `if`: #{ required: #["name"], not: #{ required: #["licensor"] } },
      then: #{
        properties: #{
          benchhand: #{
            properties: #{
              missing: #{
                `const`: #["repo", "license", "licensor", "function"],
              },
            },
          },
        },
      },
    },
    #{
      `if`: #{ required: #["licensor"], not: #{ required: #["name"] } },
      then: #{
        properties: #{
          benchhand: #{
            properties: #{
              missing: #{ `const`: #["name", "repo", "license", "function"] },
            },
          },
        },
      },
    },
    #{
      `if`: #{
        not: #{
          anyOf: #[#{ required: #["name"] }, #{ required: #["licensor"] }],
        },
      },
      then: #{
        properties: #{
          benchhand: #{
            properties: #{
              missing: #{
                `const`: #["name", "repo", "license", "licensor", "function"],
              },
            },
          },
        },
      },
    }
  ]
)
model OkhManifest {
  /** The OKH specification version whose field names the file uses; it doesn't say the file conforms to it */
  okhv: "2.4";

  /** The product's title, else the project's folder name; left out when neither is known */
  name?: OkhText;

  /** The release's version, as the version manifest names it */
  version: Store.Manifest.ManifestSemver;

  /** The date of the user's approval, YYYY-MM-DD in UTC. It is no OKH field, and a rerun of release.compose on a later day keeps it */
  @pattern("^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$")
  release_date: string;

  /** Who licenses the design: [project] licensor */
  licensor?: OkhText;

  /** The zip entry that introduces the project: index.html, when the release lists it */
  readme?: OkhText;

  /** The zip entry that lists the parts: bom.csv, when the release lists it */
  bom?: OkhText;

  /** Marks the file as a partial Benchhand export and names what it lacks */
  benchhand: OkhPartial;
}

/** The mark of a partial export. The object is closed */
model OkhPartial {
  /** Always true: the file lacks fields OKH requires */
  partial: true;

  /** The zip entry the file derives from, with the version's [project] table */
  source: "manifest.json";

  /** The fields OKH 2.4 requires that the file lacks, in the order name, repo, license, licensor, function. repo, license and function are always among them. The root pins the exact list by whether name and licensor are present, so a list the renderer can't emit is refused. benchhand verify still compares the file byte for byte */
  @minItems(3)
  @maxItems(5)
  @uniqueItems
  missing: OkhRequiredField[];
}

/** A field OKH 2.4 requires besides okhv */
alias OkhRequiredField = "name" | "repo" | "license" | "licensor" | "function";

/** One line of text of at most 400 characters, with no control character, so it is a TOML basic string as it stands */
@minLength(1)
@maxLength(400)
@pattern("^[^\\u0000-\\u001f\\u007f]+$")
scalar OkhText extends string;

@@example(
  OkhManifest,
  #{
    okhv: "2.4",
    name: "Lamp arm",
    version: "0.1.0",
    release_date: "2026-12-24",
    licensor: "Sjors Robroek",
    readme: "index.html",
    bom: "bom.csv",
    benchhand: #{
      partial: true,
      source: "manifest.json",
      missing: #["repo", "license", "function"],
    },
  }
);
