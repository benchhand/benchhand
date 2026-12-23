// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/common/url/")
@extension(
  "x-history",
  #[
    #{
      version: "2.0.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `common/url.schema.json` moves from 1.0.0 to 2.0.0.
        """,
    },
    #{
      version: "1.0.0",
      note: """
        `common/url.schema.json` 1.0.0 is new. It holds `https_url`, the one https URL shape: a nonempty host, an optional port, no userinfo, and no backslash, whitespace or control character anywhere. A query and a fragment are allowed. The pattern and the `not` are the ones `Provider.Manifest.HttpsUrl` held in 1.2.0. The shape refuses userinfo only. It does not stop a credential in a query or a path from passing (spec 005, FR-082). `record/common`'s `public_url` and `provider/manifest`'s `HttpsUrl` are bare `$ref`s to it, so a record validates without the provider manifest. A violation now names `common/url.schema.json#/$defs/https_url` as its schema path, where a manifest violation named `HttpsUrl`.
        """,
    }
  ]
)
namespace Common.Url;

/** The URL shapes every benchhand contract shares. Records.Common.public_url and Provider.Manifest.HttpsUrl are bare references to https_url */
@summary("benchhand URL shapes")
@id("https://benchhand.dev/contracts/common/url.schema.json")
@extension("x-version", "2.0.0")
union Url {
  unknown,
}

/** An https URL with a nonempty host, an optional port and no userinfo. No backslash or whitespace appears anywhere: a URL parser reads a backslash as a / and could then find userinfo in what looks like the path. The pattern leaves control characters to the not, which refuses a C0 or C1 control (U+0000 to U+001F, U+007F to U+009F) anywhere, a final newline included. A query or a fragment is allowed */
@pattern("^https://[^/?#@: \\u00a0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000\\ufeff\\\\]+(:[0-9]{1,5})?([/?#][^ \\u00a0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000\\ufeff\\\\]*)?$")
@extension("not", #{ pattern: "[\\u0000-\\u001f\\u007f-\\u009f]" })
scalar https_url extends string;

@@example(Url, "https://www.skf.com/group/products/productid-625-2Z");
@@example(
  https_url,
  "https://www.skf.com/group/products/productid-625-2Z?lang=en#dimensions"
);
