# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""No published contract names a finding code that M5.7 slice f3 deleted (bead bhn-am9yq).

The codes went with the old layout's re-hash of a sealed version and with the record store. A published schema,
and so every example, description and generated page built from it, that still names one tells a reader to expect
a finding no release emits."""

from __future__ import annotations

from importlib import resources

import pytest

DELETED_CODES = (
    "version.file_changed",
    "version.bytes_absent",
    "version.symlink",
    "record.version_unsupported",
)


def _published_schemas() -> dict[str, str]:
    """Each published schema's text by its path under ``schemas/``, so two ``verify.schema.json`` stay apart."""
    root = resources.files("benchhand_contracts") / "schemas"
    found: dict[str, str] = {}
    stack = [(root, "")]
    while stack:
        folder, prefix = stack.pop()
        for entry in folder.iterdir():
            if entry.is_dir():
                stack.append((entry, f"{prefix}{entry.name}/"))
            elif entry.name.endswith(".schema.json"):
                found[f"{prefix}{entry.name}"] = entry.read_text(encoding="utf-8")
    return found


def test_the_published_schemas_are_found() -> None:
    assert {
        "common/finding.schema.json",
        "envelope/envelope.schema.json",
        "tool/audit.schema.json",
        "version/verify.schema.json",
        "recheck/verify.schema.json",
    } <= set(_published_schemas())


@pytest.mark.parametrize("code", DELETED_CODES)
def test_no_published_schema_names_a_deleted_code(code: str) -> None:
    assert [name for name, text in _published_schemas().items() if code in text] == []
