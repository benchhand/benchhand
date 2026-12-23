// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "./protocol.tsp";
import "./manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/provider/settings/")
@extension(
  "x-history",
  #[
    #{
      version: "0.5.0",
      note: """
        `provider/settings.schema.json` (version `0.5.0`) is provisional. It is the `providers` table of `benchhand.toml`, which spec 009 composes into `config/benchhand.schema.json` (spec 010, FR-044). It holds the manifests a file adds, each a relative path or a legacy `{path, sha256}` entry, whose path may be absolute and whose `sha256` is ignored. It also holds the deadline overrides, by hook method or by provider and hook method, and the two class defaults of a hook's deadline (FR-019, FR-042). The ceilings of the deadlines are in spec 009's limit registry, not in the schema. It moves to `1.0.0` with the provider host in Phase 4. Migration note: none, because no `providers` table existed before this contract. `0.2.0` adds the optional `select`, the unique provider names a file narrows the authorized providers to (spec 009 FR-061; spec 010 FR-074; gap bhn-fw0s). Migration note: none, because the field is optional and a file without it selects every authorized provider, as before. `0.2.1` rewrites the descriptions of `PinnedManifest` and `manifests`: the entry is read as its path and the `sha256` is ignored, with no shape change (spec 009, FR-078; security slice S20). Migration note: none, because every file that parsed before still parses. Version `0.3.0` adds the optional `env_passthrough`, a list of environment variable names that a provider also gets (spec 010, FR-002 and FR-044; ADR-0026, cut 9). The change is additive, so it raised the minor version. Migration note: none, because a file without the key keeps the fixed default set. Version `0.4.0` adds eleven optional integer fields, spec 010's other host timers and bounds, in one bump (FR-004, FR-019, FR-022, FR-075; research R9; lead ruling of 2026-12-05): `initialize_timeout_s` 60, `shutdown_timeout_s` 5, `stderr_ring_bytes` 65,536 with a minimum of 65,536, `stderr_tail_bytes` 4,096, `build_timeout_s` 900, `build_lock_wait_s` 900, `download_timeout_s` 600, `download_max_bytes` 2 GiB, `warm_pool_size` 4, `build_queue_keys` 16 and `request_queue_length` 64. Each other minimum is 1. Each field is a limit in the registry, which `benchhand_core.config.provider_limits` fills. Each ceiling there is 16 times the default, except the stderr tail's, which is the ring's minimum. The schema holds no ceiling. The change is additive, so it raised the minor version. Migration note: none, because a file without the keys gets the defaults, which the host used before as constants.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `provider/settings.schema.json` moves from 0.4.0 to 0.5.0.
        """,
    }
  ]
)
namespace Provider.Settings;

/** Provisional: the providers table of the user's and the project's benchhand.toml, which spec 009 composes into its settings contract. It lists the providers a file adds by manifest, the provider names a file selects, the deadline overrides by hook method, the two class defaults of a hook's deadline, and the host's other timers and bounds (spec 010, FR-004, FR-019, FR-022, FR-075; research R9). A selection only narrows the authorized providers and authorizes none. Each deadline is in seconds, at least 1, and at most the ceiling of the limit registry's entry for its class, providers.hook_timeout_s or providers.long_hook_timeout_s. Every integer field here is an entry of the limit registry, which holds its ceiling; the schema holds only its default and its minimum. A project's value overrides the user's within that range */
@summary("benchhand provider settings, provisional")
@id("https://benchhand.dev/contracts/provider/settings.schema.json")
@extension("x-version", "0.5.0")
@extension("x-status", "provisional")
model ProviderSettings {
  /** The providers this file adds, each by its manifest file: a path relative to the file that holds it, or a PinnedManifest, which loads as its path. An entry authorizes its provider to run only in the user's benchhand.toml, never in a project's */
  manifests?: ProviderManifestEntry[];

  /** The provider names this file selects, by registered manifest name. A selection only narrows the providers the user authorized and authorizes none. No key in any file means every authorized provider; an empty list selects none. A project's value overrides the user's */
  @uniqueItems
  select?: Provider.Manifest.ProviderName[];

  /** The names of host environment variables that a provider also gets (letters, digits and underscores, not starting with a digit), beside the fixed default set and `BENCHHAND_*` (spec 010, FR-002). A name is passed when the host's own environment sets it. No value is replaced or masked */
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

  /** The reply timer of initialize, in seconds (FR-019, protocol §8) */
  @minValue(1)
  initialize_timeout_s?: integer = 60;

  /** The reply timer of shutdown, in seconds, before the host sends exit (FR-022, protocol §2) */
  @minValue(1)
  shutdown_timeout_s?: integer = 5;

  /** The last bytes of a provider's standard error that the host keeps (FR-004). At least 64 KiB, so the failure tail always fits */
  @minValue(65536)
  stderr_ring_bytes?: integer = 65536;

  /** The bytes of standard error that the host shows when a provider fails (FR-004, FR-073). Its ceiling is the ring's minimum */
  @minValue(1)
  stderr_tail_bytes?: integer = 4096;

  /** The time one environment build may take, in seconds (FR-075) */
  @minValue(1)
  build_timeout_s?: integer = 900;

  /** The time a build waits for another server's build lock on the same key, in seconds (FR-038, FR-075) */
  @minValue(1)
  build_lock_wait_s?: integer = 900;

  /** The time one pinned-file download may take, in seconds (FR-075) */
  @minValue(1)
  download_timeout_s?: integer = 600;

  /** The bytes one pinned-file download may hold (FR-075) */
  @minValue(1)
  download_max_bytes?: integer = 2147483648;

  /** The environment builds that run at once (FR-036, FR-075) */
  @minValue(1)
  warm_pool_size?: integer = 4;

  /** The distinct environment keys that may wait for the build pool, across all providers; a build past it gets provider-busy (FR-075) */
  @minValue(1)
  build_queue_keys?: integer = 16;

  /** The requests that may wait for one provider, for a maxInFlight slot or for its environment's build; a request past it gets provider-busy (FR-075) */
  @minValue(1)
  request_queue_length?: integer = 64;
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

@extension("x-inline", true)
@pattern("^[A-Za-z_][A-Za-z0-9_]*$")
scalar ProviderEnvironmentName extends string;

@extension("x-inline", true)
@minValue(1)
scalar ProviderSettingsTimeoutsValue extends integer;

@@example(ProviderSettings, #{});
@@example(ProviderSettings, #{ select: #["solver-casadi", "kernel-local"] });
@@example(ProviderSettings, #{ select: #[] });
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
@@example(
  ProviderSettings,
  #{ env_passthrough: #["HTTPS_PROXY", "SSH_AUTH_SOCK"] }
);
@@example(
  ProviderSettings,
  #{
    initialize_timeout_s: 120,
    shutdown_timeout_s: 10,
    stderr_ring_bytes: 262144,
    stderr_tail_bytes: 8192,
    build_timeout_s: 1800,
    request_queue_length: 32,
  }
);
