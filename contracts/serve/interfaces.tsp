// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The body of GET /api/interfaces (design-v8.8-m6 §M6.1; bead bhn-bn3w.9.31): the interfaces of a saved version's
// interfaces.toml, each by its id. The interface is project/interfaces', never a copy.

import "@typespec/json-schema";
import "../project/interfaces.tsp";
import "../store/manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/serve/interfaces/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `serve/interfaces.schema.json` (version `0.1.0`) is provisional and new (design-v8.8-m6 §M6.1; bead `bhn-bn3w.9.31`). Its root, `ServeInterfaces`, is the body of `GET /api/interfaces`: `version`, the saved version whose `interfaces.toml` was read, and `interfaces`, one `ServeInterface` per interface by id, at most 10,000, each its `id` and its table as `project/interfaces`' `ProjectInterface`. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Serve.Interfaces;

/** Provisional: the body of GET /api/interfaces, from a saved version's interfaces.toml (design-v8.8-m6 §M6.1). A version with no interfaces.toml has no interfaces. The object is closed */
@summary("ServeInterfaces")
@id("https://benchhand.dev/contracts/serve/interfaces.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-route", "GET /api/interfaces")
model ServeInterfaces {
  /** The saved version whose interfaces.toml was read */
  version: Store.Manifest.ManifestSemver;

  /** One entry per interface, ordered by id, at most 10,000 */
  @maxItems(10000)
  interfaces: ServeInterface[];
}

/** One interface, by its id */
model ServeInterface {
  id: global.Project.Interfaces.ProjectInterfaceId;
  `interface`: global.Project.Interfaces.ProjectInterface;
}

@@example(
  ServeInterfaces,
  #{
    version: "0.2.0",
    interfaces: #[
      #{
        id: "IF-001",
        `interface`: #{
          kind: "fit",
          a: #{
            occ: "base",
            feature: "bushing_bore",
            region: #{ min: #[-5, -5, 0], max: #[5, 5, 12] },
          },
          b: #{ occ: "LMP-0008", feature: "outer_diameter" },
          fit: #{ hole: "a", designation: "H7/p6" },
        },
      }
    ],
  }
);
