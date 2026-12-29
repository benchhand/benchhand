# benchhand

This is the benchhand rewrite: agent-guided mechanical CAD as an MCP server with pluggable providers. It replaced the prototype, now the archived `benchhand/benchhand-legacy`, once it matched that repo on the golden end-to-end run. See ADR-0015 and `release.toml`.

- Install with an agent: [one prompt](site/src/content/docs/getting-started/agent-install.md) that has an agent install benchhand, register it with its host and start a project (the docs site shows it with the current release's version)
- Architecture: start with the [overview](docs/architecture/overview.md), then the other [architecture diagrams](docs/architecture/README.md)
- Design: [`docs/design-plan.md`](docs/design-plan.md)
- Decisions: [`docs/adr/`](docs/adr/README.md)
- Contracts: the [domain model](docs/contract/generated/domain-model/README.md), the [contract reference](docs/contract/generated/README.md), [versioning](docs/contract/versioning.md) and [record migration](docs/contract/record-migration.md)
- Provider protocol: [`docs/contract/provider-protocol.md`](docs/contract/provider-protocol.md)
- Phase summaries: [`docs/phases/`](docs/phases/phase-0-1.md)
- Testing: [`docs/testing.md`](docs/testing.md)
- Tooling, hooks and CI checks: [`docs/tooling.md`](docs/tooling.md)
- Behavioural reference from the prototype (tests, fixtures, schemas, examples): [`reference/`](reference/). It is read-only. Production code is written fresh (ADR-0012).
- Showcases: real designs shown from their records, starting with [a cable-harness anchor for a telescope mount](site/src/content/docs/showcases/gem-harness-anchor.md) with its renders, drawings and findings. Want to add yours? See [Submit a showcase](CONTRIBUTING.md#submit-a-showcase).

## Develop

```sh
uv sync --all-packages
mise install        # the pinned tools: d2, buf, prek, typos, taplo, gitleaks, actionlint, zizmor, pinact, osv-scanner, reuse
task hooks-install  # git hooks; they call the same tasks CI does (docs/tooling.md)
task check
```

## Licence

[MPL-2.0](LICENSE). Each file carries an SPDX header, or an entry in [`REUSE.toml`](REUSE.toml), and `reuse lint` checks them. Third-party files keep their own licences: see [`NOTICE`](NOTICE). Contributions need a signed [CLA](CLA.md); see [`CONTRIBUTING.md`](CONTRIBUTING.md).
