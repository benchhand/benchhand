# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``harness.jsonc.strip``: the comments and trailing commas OpenCode accepts, and only outside strings."""

from __future__ import annotations

import json

import pytest
from benchhand_core.harness.jsonc import strip


def test_comments_and_trailing_commas_go_and_strings_keep_what_looks_like_them() -> None:
    text = (
        '{\n  // a line\n  "url": "https://x.invalid/a//b", /* block\n over lines */\n'
        '  "text": "has /* no */ comment, ]",\n  "list": [1, 2,],\n  "quote": "a \\" // b",\n}\n'
    )

    assert json.loads(strip(text)) == {
        "url": "https://x.invalid/a//b",
        "text": "has /* no */ comment, ]",
        "list": [1, 2],
        "quote": 'a " // b',
    }


def test_plain_json_is_unchanged() -> None:
    text = json.dumps({"a": [1, {"b": "c,}"}]}, indent=2)

    assert strip(text) == text


def test_a_block_comment_that_never_ends_is_refused() -> None:
    with pytest.raises(ValueError, match="never ends"):
        strip('{"a": 1 /* open')
