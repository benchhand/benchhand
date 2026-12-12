// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "./protocol.tsp";
import "./manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/provider/settings/")
namespace Provider.Settings;

/** Provisional: the providers table of the user's and the project's benchhand.toml, which spec 009 composes into its settings contract. It lists the providers a file adds by manifest, the provider names a file selects, the deadline overrides by hook method, and the two class defaults of a hook's deadline. A selection only narrows the authorized providers and authorizes none. Each deadline is in seconds, at least 1, and at most the ceiling of the limit registry's entry for its class, providers.hook_timeout_s or providers.long_hook_timeout_s. A project's benchhand.toml may lower a deadline and may raise none */
@summary("benchhand provider settings, provisional")
@id("https://benchhand.github.io/benchhand/contracts/provider/settings.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
model ProviderSettings {
  /** The providers this file adds, each by its manifest file: a path relative to the file that holds it, or a PinnedManifest, which loads as its path. An entry authorizes its provider to run only in the user's benchhand.toml, never in a project's */
  manifests?: ProviderManifestEntry[];

  /** The provider names this file selects, by registered manifest name. A selection only narrows the providers the user authorized and authorizes none. No key in any file means every authorized provider; an empty list selects none. A project's value overrides the user's */
  @uniqueItems
  select?: Provider.Manifest.ProviderName[];

  /** The names of host environment variables that a provider also gets, beside the fixed default set and `BENCHHAND_*` (spec 010, FR-002). A name is passed when the host's own environment sets it. No value is replaced or masked */
  @uniqueItems
  env_passthrough?: ProviderEnvironmentName[];

  /** Deadline overrides in seconds, by hook method (solver/solve) or by provider and hook method (solver-casadi:solver/solve) */
  @extension(
    "propertyNames",
    #{
      pattern: "^([a-z][a-z0-9-]{1,63}:)?[a-z][a-z0-9-]*/[a-z][a-z0-9-]{0,63}$",
    }
  )
  timeouts?: Record<ProviderSettingsTimeoutsValue>;

  /** The deadline of a hook without an override or a manifest timeout, in seconds, except the long hooks */
  @minValue(1)
  hook_timeout_s?: integer = 300;

  /** The deadline of solver/solve, collision/sweep and every cad-app hook without an override or a manifest timeout, in seconds */
  @minValue(1)
  long_hook_timeout_s?: integer = 3600;
}

/** A manifest file a settings file lists: its path alone, or a PinnedManifest */
union ProviderManifestEntry {
  ProviderManifestRelativePath,
  PinnedManifest,
}

/** A manifest entry with a sha256, kept so files written before the pin was dropped still parse. The entry is read as its path and the sha256 is ignored: benchhand doesn't compare it with the manifest's bytes. It authorizes only in the user's own file, as a plain path there does */
model PinnedManifest {
  /** The manifest file, an absolute path or one relative to the file that holds it */
  path: ProviderManifestPath;

  /** The SHA-256 of the manifest bytes, ignored */
  sha256: Provider.Protocol.Sha256;
}

@extension("x-inline", true)
@minLength(1)
scalar ProviderManifestPath extends string;

/** A non-empty manifest path relative to the file that holds it: it doesn't start with / */
@extension("x-inline", true)
@pattern("^[^/]")
scalar ProviderManifestRelativePath extends string;

/** The name of an environment variable: letters, digits and underscores, not starting with a digit */
@extension("x-inline", true)
@pattern("^[A-Za-z_][A-Za-z0-9_]*$")
scalar ProviderEnvironmentName extends string;

@extension("x-inline", true)
@minValue(1)
scalar ProviderSettingsTimeoutsValue extends integer;

@@example(ProviderSettings, #{});
@@example(ProviderSettings, #{ select: #["solver-casadi", "kernel-local"] });
@@example(ProviderSettings, #{ select: #[] });
@@example(ProviderSettings, #{ env_passthrough: #["HTTPS_PROXY", "SSH_AUTH_SOCK"] });
@@example(
  ProviderSettings,
  #{
    manifests: #[
      "providers/kernel-local/benchhand-provider.toml",
      #{
        path: "/home/dev/providers/solver-casadi/benchhand-provider.toml",
        sha256: "0854c321d7b5270dde084b908806a78f8f201ee929cf9316f75bf9a30ec8922a",
      }
    ],
  }
);
@@example(
  ProviderSettings,
  #{
    timeouts: #{ `solver/solve`: 7200, `solver-casadi:solver/solve`: 1800 },
    hook_timeout_s: 600,
    long_hook_timeout_s: 7200,
  }
);
