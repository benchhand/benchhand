# Contributing

Read [AGENTS.md](AGENTS.md) and [docs/design-plan.md](docs/design-plan.md) before you change an area.
[docs/tooling.md](docs/tooling.md) lists the checks. `task check` runs them, and the git hooks run the same recipes.

## Contributor license agreement

Each contribution to Benchhand needs a signed [Contributor License Agreement](CLA.md) (CLA). The CLA is the Individual Contributor Non-Exclusive License Agreement from the Contributor Agreements chooser. You keep the copyright in your contribution. You grant Sjors Robroek a license to use it and to license it to others.

### How to sign

[CLA Assistant](https://cla-assistant.io) asks you to sign when you open your first pull request. Sign through the link in its comment. It posts the result as the CLA status on the pull request. A signature covers your later pull requests.

The agreement text is [CLA.md](CLA.md). A public [gist](https://gist.github.com/srobroek/235173e8c3e2efb8de2ec9858e8b36a4) mirrors it for CLA Assistant. Any change to CLA.md must update the gist in the same change.

### Contributions from your employer

If your employer has rights in work that you create, get its permission first. The "How to use this Contributor Agreement" section of the CLA describes this. Benchhand has no CLA for companies.

### Bots

These accounts do not sign:

- `dependabot[bot]`
- `renovate[bot]`
- `github-actions[bot]`
- `sjorsr-release-bot[bot]`, the release bot

## Submit a showcase

A showcase shows a design that went through the benchhand flow. The [Showcases page](site/src/content/docs/showcases/index.md) lists the live ones and says what a good one holds.

Include:

- a short description of the product, and how far the project got;
- screenshots or a GIF of the stages, such as the concept variants, the layout, the parts and a motion study;
- the latest drawings, as PNG or SVG previews linked to their PDFs;
- the flow stages used, with one or two key decisions at each;
- what you learned, including what went wrong;
- a licence for the assets, and confirmation that you may publish them.

Keep the files to what the page shows, and under about 15 MB in total. Send the showcase one of two ways:

- Open an issue with the "Submit a showcase" form ([`.github/ISSUE_TEMPLATE/showcase.yml`](.github/ISSUE_TEMPLATE/showcase.yml)).
- Open a pull request that adds a page under `site/src/content/docs/showcases/` and its files under `site/public/showcases/<slug>/`, with an entry for that folder in [REUSE.toml](REUSE.toml). The CLA applies as for any pull request.

## Licence headers

Each source file carries an SPDX header, and files that cannot carry a comment are covered by
[REUSE.toml](REUSE.toml). `reuse lint` checks both, in `task check`, in the pre-commit hook and in CI. The
CLA grants the maintainer a licence and leaves the copyright with you, so name the rights holder of the new file,
yourself or your employer, and the year you wrote it. Add a header to a new file with:

```sh
reuse annotate --license MPL-2.0 --copyright "<rights holder>" --year <year> <file>
```

The maintainer's own files use `--copyright "Sjors Robroek"`.
