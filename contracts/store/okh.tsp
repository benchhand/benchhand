// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The handover zip's okh.toml: the release's Open Know-How (OKH) metadata, derived from the release manifest and the
// project's [project] table, and stored beside manifest.json before any zip is composed (design-v8.8 §M6.6; bead
// bhn-bn3w.9.19, M6.6b). The field names and the `okhv` value follow OKH v2.4 (https://github.com/iop-alliance/OpenKnowHow,
// src/schema/okh.schema.json). That schema is AGPL-3.0-or-later, which this repository's licence can't take, so it
// isn't vendored: this model is what an okh.toml is held to.

import "@typespec/json-schema";
import "./manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/okh/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `store/okh.schema.json` (version `0.1.0`) is provisional and new. Its root, `OkhManifest`, is the `okh.toml` of a release's handover zip (design-v8.8 §M6.6; bead `bhn-bn3w.9.19`, M6.6b), read as a TOML document: the keys `okhv` (`2.4`), `name`, `version` and `release_date`, always, and the keys `licensor`, `organization`, `readme` and `bom`, each only when the release manifest or the project's `[project]` table holds its value, so an unknown field is left out and never given a placeholder. `release_date` is the date of the approval, which no later `release.compose` changes. It is no OKH field: OKH leaves other keys open. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.Okh;

/** Provisional: the okh.toml of a release's handover zip, in the field names of OKH v2.4. name, version and release_date are always known, and every other field is present only when the release manifest or the project's [project] table holds its value. The object is closed */
@summary("OkhManifest")
@id("https://benchhand.dev/contracts/store/okh.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model OkhManifest {
  /** The OKH specification version the file follows */
  okhv: "2.4";

  /** The product's title, else the project's folder name, else project */
  name: OkhText;

  /** The release's version, as the version manifest names it */
  version: Store.Manifest.ManifestSemver;

  /** The date of the user's approval, YYYY-MM-DD in UTC. It is no OKH field, and a rerun of release.compose on a later day keeps it */
  @pattern("^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$")
  release_date: string;

  /** Who licenses the design: [project] licensor */
  licensor?: OkhText;

  /** Who makes the product: [project] maker */
  organization?: OkhText;

  /** The zip entry that introduces the project: index.html, when the release lists it */
  readme?: OkhText;

  /** The zip entry that lists the parts: bom.csv, when the release lists it */
  bom?: OkhText;
}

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
    organization: "Example Workshop",
    readme: "index.html",
    bom: "bom.csv",
  }
);
