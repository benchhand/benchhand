# ADR-0031: The release question is answered by journeys, agent runs and fuzzing; the eval inventory is dropped

Status: accepted 2026-12-21, owner-decided. Source: the owner's order of 2026-12-21, "drop the inventory mechanism entirely", relayed in bead `bhn-xobzi`. It amends [spec 017](../../specs/017-release-eval-fuzz/spec.md), which had no ADR of its own.

## Context

Spec 017 asks four questions of each release candidate. The first, "does every promised behaviour hold?", was answered by an eval inventory: a generated `tools/eval/inventory/sources.json` with one source item for each user story, acceptance scenario, edge case, FR and SC of specs 001 to 016, the design plan's verification bullets, the issue register and the prototype's skill tests. Each item had a hand-written binding under `tools/eval/inventory/bindings/`, 2,565 of them, carrying the SHA-256 of the item's text. `just eval-inventory --check` failed on an unbound item, an orphan binding or a changed digest, and the round report was to carry a coverage table per spec and per source kind (FR-006 to FR-014, FR-043 item 4).

No finding of rc.1 to rc.4 came from the inventory. Its digests did cost a re-bind in eight product PRs whose spec wording changed, and its tests added about 38 s to the heavy-tier runs (merge groups, nightly and release candidates). The product fixes that Git history ties to a mechanism came from the fuzz targets and the end-to-end agent runs (for example #542, #647, #818 and c220950e5). No rc.1 to rc.4 round report exists, and the ledger holds no spec 017 round findings, so the findings-to-beads loop (FR-038) is the owner's decision here, not a loop with a record behind it.

## Decision

1. **The inventory mechanism is gone.** `sources.json` and its generator, `--check`, `--propose` and `just eval-inventory`, the bindings and their `bound_sha256` digests, the unbound and orphan drift checks, the `cited` case kind and the per-source-kind coverage table are deleted, with their tests and the `_typos.toml` exclusion.
2. **The release question is answered by journeys, agent runs and fuzzing.** A candidate is judged by its scripted journeys, the agent suite (US4), the fuzz targets F1 to F10 and their oracles (US5 to US7), and the findings-to-beads loop on each candidate (US8).
3. **Journeys are plain definitions.** The 130 `journey` bindings become `tools/eval/journeys.yaml`: an id, the source file and heading, the surface and the expected outcome. Nothing digests them or checks them for drift.

## Consequences

- A spec edit no longer needs `just eval-inventory` or a re-bound digest.
- Nothing checks that every spec item has a case. A behaviour that no journey, agent task or fuzz cell reaches is unexamined by the round. The repository's own tests still cover the specs, and a gap found later is a finding like any other.
- FR-043 item 4 is gone: a round's exit criteria are items 1 to 3, 5 and 6.

Journeys run on demand, with an agent driving them, during a candidate's round. No CI job runs them automatically (owner, 2026-12-21). A journey runner waits for runner-pool's recommendation on journey tooling.
