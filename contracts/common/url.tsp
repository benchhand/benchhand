// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/common/url/")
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
