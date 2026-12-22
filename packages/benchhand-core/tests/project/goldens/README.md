<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# lamp-fdm goldens

`lamp-fdm/entities/<kind>/<key>.json` are the RFC 8785 bytes of each entity document that
`tests/fixtures/lamp-fdm` derives to, and `lamp-fdm/derived.json` holds the manifest's digests that depend only on
the source: each file's sha256, the font input, each part's `source_sha256` and `entities_sha256`.

`make_lamp_fdm.py` wrote them, from the fixture and the design's rules (design-v4 §3, Entity JSON, as design-v8.7
§§2 and 3 keep it; contract `store/entities`). It imports nothing of benchhand's: it reads the fixture with
`tomllib` and serialises RFC 8785 with its own few lines, not `rfc8785`, which the code under test uses. So
`test_version_documents.py` compares the derived bytes with bytes the code under test never produced.

Rerun it after a deliberate change to the fixture or the rules, and review the diff:

```sh
uv run python packages/benchhand-core/tests/project/goldens/make_lamp_fdm.py
```

The entity files have no final newline, since they are canonical bytes, so `.pre-commit-config.yaml` keeps the
whitespace hooks off them.
