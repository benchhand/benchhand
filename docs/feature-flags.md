<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Feature flags

benchhand reads its feature flags through the OpenFeature SDK. A small provider in `packages/benchhand/src/benchhand/flag_provider.py` serves them from `flags.yaml`, which is in the flagd format. `flags.py` decides each flag once per run, and `benchhand-core` evaluates none.

The owner chose this provider over `openfeature-provider-flagd` on 2026-11-27. This page records what that choice gave up, what it saves, and when to reverse it.

## The flagd provider option

`openfeature-provider-flagd` is the OpenFeature provider for the flagd flag engine. Version 0.6.1 offers:

- **File mode.** It reads a flagd-format flags file from `offline_flag_source_path` and evaluates it in the process. This is the mode benchhand's provider copies, for boolean flags only.
- **In-process mode.** It syncs the flag definitions from a flagd daemon or another sync source over gRPC, then evaluates them in the process.
- **Remote mode (RPC).** Each evaluation is a gRPC call to a flagd daemon, with an optional cache.
- **Targeting rules.** The flagd-format rules (JSON Logic with flagd's extra operators, such as `fractional`, `sem_ver` and `starts_with`) pick a variant from the evaluation context. benchhand has no targeting; a flag serves its `defaultVariant`.
- **Change events.** The provider emits OpenFeature configuration-changed events when the flag source changes, so a running process gets a new value without a restart. benchhand reads `flags.yaml` on each evaluation and decides once per run, so it has no use for them.

## Why it needs grpcio and protobuf

The provider has one package for all three modes. `provider.py` and `config.py` import `grpc` at the top, and the resolvers package imports the gRPC resolver, which imports `google.protobuf` and the generated flagd proto stubs. Python runs those imports when the provider loads. A file-mode install still needs `grpcio` and `protobuf`,, because importing `FlagdProvider` loads both. The package declares both as plain requirements (`grpcio>=1.82.1`, `protobuf>=7.35.1`), with no extra to leave them out.

## Measured install cost

Measured on 2026-11-27 with `uv` in a fresh Python 3.12 venv on aarch64 Linux, with the repository's pin `openfeature-sdk==0.10.0` and `pyyaml>=6.0`. The measurement used the lock's pins, not a branch with the provider installed, because no such branch exists on the remote.

| | In-repo provider | With `openfeature-provider-flagd==0.6.1` |
|---|---|---|
| Installed distributions | 2 (`openfeature-sdk`, `pyyaml`) | 13 |
| `site-packages` size | about 3.3 MiB | about 25.2 MiB |
| Import time, median of 7 runs | 1x (`import openfeature.api`) | about 2.2x (`from openfeature.contrib.provider.flagd import FlagdProvider`) |

The 11 extra distributions are the provider, `openfeature-flagd-api`, `openfeature-flagd-core`, `grpcio`, `protobuf`, `cachebox`, `cbor2`, `mmh3`, `panzi-json-logic`, `semver` and `typing-extensions`. `grpcio` (about 17 MiB) and `protobuf` (about 1.5 MiB) are most of the added size. `grpcio` and `protobuf` ship compiled wheels, so each supported platform needs one. Sizes and times shift with the platform and the resolved versions. The ratio is the point.

## When to switch

Switch to `openfeature-provider-flagd` when one of these is true:

- **Remote or dynamic flags.** A flag must change on a running install without editing a file, or flags must come from a flagd daemon or another sync source.
- **Targeting.** A flag must serve different variants by user, project or percentage, which needs the flagd rules engine.
- **A hosted flag service.** The team moves to a service that speaks flagd or has its own OpenFeature provider. The service's provider then replaces this one.

Until then, keep the in-repo provider: the `flags.yaml` format is already flagd's, so a switch changes only the provider that `flags.py` binds, not the flag file. A switch also adds `grpcio` and `protobuf` to every install, including the wheel that `just test-wheel` builds.
