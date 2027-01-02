---
title: Installing other providers
description: Add a provider that doesn't ship with benchhand.
sidebar:
  order: 4
---

The CAD kernels, FreeCAD, the solvers and the dynamics engine are providers.
benchhand ships its [built-in providers](/concepts/providers/built-in/), and you can add others beside them.
[What providers are](/concepts/providers/overview/) explains how a provider runs.

## Where providers come from

benchhand finds providers in three places:

- **The package.** The built-in providers ship with benchhand.
- **`benchhand.toml`.** Your own `benchhand.toml` lists the manifests of other providers under `[providers]`. A project's `benchhand.toml` can select among the providers your file authorized, but a manifest that only a project's file names isn't started (`settings.provider_unauthorized`).
- **Python entry points.** An installed package can register a provider through an entry point.

Each provider ships a manifest, `benchhand-provider.toml`, checked against the [manifest contract](/reference/contracts/provider/manifest/).
[What providers are](/concepts/providers/overview/#the-provider-kinds) lists the kinds that 0.3.0 calls.
The `benchhand-provider` package ships a conformance kit, which [Writing a provider](/guides/writing-a-provider/) runs.

## Read the manifest first

The manifest says what the provider is and what it needs, before anything runs:

```toml
name = "kernel-build123d"
version = "1.0.0"
protocol = { min = 1, max = 1 }
kinds = ["kernel"]
hooks = [{ kind = "kernel", id = "build" }, { kind = "kernel", id = "export" }, { kind = "kernel", id = "inspect" }]
resident = false
command = ["python", "-m", "benchhand_kernel_build123d"]

[environment]
kind = "uv"
requires-python = ">=3.12,<3.13"
dependencies = ["build123d==0.13.0", "cadquery-ocp-novtk==8.0.1.1.0", "bd_warehouse==0.4.0", "benchhand-provider"]

[needs]
freecad = false
chromium = false
network = false
```

Check these entries:

- **`kinds` and `hooks`**: what the provider does. benchhand calls only the hooks the manifest declares.
- **`environment`**: where it runs. With `uv`, benchhand builds a uv environment from `requires-python` and the pinned `dependencies`. With `freecad`, it runs under the Python of a supported FreeCAD. With `system`, it runs as it is.
- **`needs`**: whether it needs FreeCAD, Chromium or the network.
- **`resident`**: whether it stays up for the whole session, rather than running for one job and stopping.
- **`timeouts`**: the deadline of each hook, in seconds, where the defaults don't suit.

benchhand runs a provider without a trust step, because its gates guide the design process and aren't a security control.
Install a provider only from a source you trust.

## Install one

Add the provider's manifest to `[providers] manifests` in your own `benchhand.toml`, in your user configuration folder, such as `~/.config/benchhand/benchhand.toml` on Linux, or install the package that registers it.
A path is relative to the file that names it:

```toml
[providers]
manifests = ["providers/solver-example/benchhand-provider.toml"]
```

A project's `benchhand.toml` can then narrow which authorized providers it uses, by manifest name.
A selection authorizes nothing, and leaving `select` out uses every authorized provider:

```toml
[providers]
select = ["kernel-build123d", "solver-example"]
```

Then check it:

```sh
benchhand doctor
```

`doctor` reads every provider's manifest without starting the provider, and reports each problem with its fix.
The agent gets the same report from `env.doctor`.

The server builds a provider's environment the first time it needs it.
Providers with the same resolved dependency set share one environment.

The server reads the settings files and manifests when it starts, and reads `benchhand.toml` again at the next call after an edit.
An edit that launches every provider as before, such as `[flow] stage` after `flow.advance`, `[git]`, `[project]` or the checks, takes effect at that call, with no restart.
An edited or new manifest, or an edit that changes how a provider is launched or a limit the server holds, takes effect after you restart the server.
Until then, a call that finds such a change fails with `infra.provider.manifest_changed`, naming the file, and its action is to restart the benchhand server.
When the server starts the provider, the two agree on a protocol version, the hooks and the features.
The provider isn't used when:

- its versions and the server's don't overlap (`protocol-version-unsupported`);
- it requires a feature the server doesn't offer (`required-feature-missing`);
- its answer doesn't match its manifest: other kinds, a hook the manifest doesn't list, or other external needs (`provider-declaration-mismatch`).

A check that needs a hook no provider implements is UNKNOWN, never a pass.

A project can override a hook's deadline in `benchhand.toml`.

## Provider commands

A manifest can declare commands for the `benchhand` CLI. The built-in `freecad` provider declares one:

```toml
[[cli]]
name = "probe"
summary = "Check the FreeCAD in use: its version, its Python, the modules the document export imports and a document round trip."
```

Each is mounted as `benchhand <provider> <name>` and runs through the provider, so this one runs, in a project folder, as:

```sh
benchhand freecad probe
```

Every provider has a `probe`. It starts the provider and answers with what the provider needs, what it found for each need, and whether the provider can run: `ready`, `missing` or `unknown`, with a named finding for each reason. It never says `ready` for a need that is missing or that nothing checked. A found module's version is the one its installed package records, and the probe doesn't compare it with the provider's lock. The FreeCAD probe passes only when the FreeCAD its job ran reports the version benchhand selected and exits cleanly. `benchhand freecad probe --allow-unsupported` runs it under a FreeCAD the supported list doesn't hold, and its answer there is `unknown`.

`benchhand providers` lists the providers the project selects, or every provider found with `--all`. Each line has the provider's state, `missing` or `unknown`, with why and what to do, and its commands. It starts no provider and runs no program, so it never says a provider is ready. A provider that says `unknown` there is checked by its `probe`. When a provider's name is a core command's, or the project doesn't select it, the line says its commands aren't mounted and why.

```sh
benchhand providers --all
```

## When a provider fails

[Troubleshooting](/guides/troubleshooting/#provider-errors) lists the errors a provider can cause, and what to do about each.
