# `store/manifest` version history

`store/manifest.schema.json` (version `0.1.0`) is provisional and new. Its root, `VersionManifest`, is a version's `.benchhand/version/manifest.json`, format `benchhand.version/2`, in RFC 8785 bytes (design-v8.7 §§2, 3, with design-v4 §§2, 3; bead `bhn-gp6tx.5`). It holds v4's fields plus v8's:

- `version`: the semver without the tag prefix.
- `line`: `main` or the variant.
- `previous`, and `merged` on a merge version: line edges `{version, version_commit}`.
- `bump {suggested, chosen, reasons}`: present exactly when `previous` is.
- `message`.
- `author`: `user` or `agent`.
- `created_at`: in UTC.
- `project`: the project folder's path in the repository.
- `project_id`: the project's ULID.
- `parser`: the TOML parser that read the source, `tomllib` and the interpreter's version.
- `source`: every captured file's sha256.
- `inputs`: every `[build.inputs]` entry with its path and sha256.
- `parts`: each part's `{source_sha256, rev}`. `source_sha256` covers its files under `parts/<PN>/` and `lib/` and the inputs it binds. `rev` starts at `A`, keeps its letter while the hash matches that of `previous`, and advances when it changes (`Z` to `AA`).
- `machines`: each machine snapshot's sha256.
- `entities_sha256`: over every entity document's sha256.

The object is closed. Migration note: none, because the contract is new.
