# `config/trust` version history

`config/trust.schema.json` was removed with the `provider.trust` tool and `benchhand provider trust` (spec 009, FR-078; ADR-0026, cut 2; security slice S20). Migration note: no schema reads a `config/trust` document and no tool is named `provider.trust`. The legacy `PinnedManifest` shape still parses in `providers.manifests` and loads as its path; see `provider/settings` `0.2.1`.
