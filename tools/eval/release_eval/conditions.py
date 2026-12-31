# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The conditions the release eval's oracles hold a document to, shared by the agent suite's judge
(``release_eval.agent_judge``) and the journeys' runner (``release_eval.journey_run``): a JSON pointer into an
envelope or a record file, and what the value there must meet."""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Callable, Mapping, Sequence
from enum import Enum
from pathlib import Path
from typing import Any

import yaml


def plain(value: Any) -> Any:
    """A generated model's value as plain data: an enum's value, a root model's root."""
    while True:
        if isinstance(value, Enum):
            value = value.value
        elif hasattr(value, "root"):
            value = value.root
        else:
            return value


def resolve_pointer(document: Any, pointer: str) -> tuple[bool, Any]:
    if pointer == "":
        return True, document
    for token in pointer[1:].split("/"):
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(document, dict) and token in document:
            document = document[token]
        elif isinstance(document, list) and token.isdigit() and int(token) < len(document):
            document = document[int(token)]
        else:
            return False, None
    return True, document


def meets(document: Any, condition: Mapping[str, Any]) -> bool:
    """Whether ``document`` holds a value at the condition's ``pointer`` that meets each of its other keys:
    ``equals`` a value, ``matches`` a regular expression in a string, and, as a journey's steps use them, JSON text
    that ``contains`` or ``lacks`` a string, a list of exactly ``length`` items, a list with an item that ``has``
    every key and value of a mapping, a list with no item that does (``lacks_item``), or a non-empty list whose items
    each hold the named keys as numbers above zero (``every_positive``). A pointer the document doesn't hold never meets."""
    found, value = resolve_pointer(document, condition["pointer"])
    return found and all(test(value, condition[key]) for key, test in _TESTS.items() if key in condition)


def _json_text(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=str)


_TESTS: Mapping[str, Callable[[Any, Any], bool]] = {
    "equals": lambda value, wanted: plain(value) == wanted,
    "matches": lambda value, wanted: isinstance(value, str) and bool(re.search(wanted, value)),
    "contains": lambda value, wanted: wanted in _json_text(value),
    "length": lambda value, wanted: isinstance(value, list) and len(value) == wanted,
    "has": lambda value, wanted: _has_item(value, wanted),
    "lacks_item": lambda value, wanted: isinstance(value, list) and not _has_item(value, wanted),
    "every_positive": lambda value, wanted: _every_positive(value, wanted),
    "lacks": lambda value, wanted: wanted not in _json_text(value),
}
"""Each key of a condition besides its pointer, and whether a value meets it."""


def _every_positive(value: Any, keys: Sequence[str]) -> bool:
    """Whether ``value`` is a list of mappings that each hold every one of ``keys`` as a number above zero, a
    boolean being no number. An empty list holds none, so it doesn't meet it."""
    return (
        isinstance(value, list)
        and bool(value)
        and all(
            isinstance(item, dict)
            and all(
                isinstance(item.get(key), (int, float))
                and not isinstance(item.get(key), bool)
                and item[key] > 0
                for key in keys
            )
            for item in value
        )
    )


def _has_item(value: Any, wanted: Mapping[str, Any]) -> bool:
    """Whether ``value`` is a list with one mapping that holds every key of ``wanted`` at that value, so the keys
    are matched on the same item."""
    return isinstance(value, list) and any(
        isinstance(item, dict)
        and all(key in item and plain(item[key]) == want for key, want in wanted.items())
        for item in value
    )


def finding_matches(envelope: Mapping[str, Any], spec: Mapping[str, Any]) -> bool:
    findings = envelope.get("findings")
    if not isinstance(findings, list):
        return False
    return any(
        isinstance(finding, dict)
        and ("code" not in spec or finding.get("code") == spec["code"])
        and ("path" not in spec or finding.get("path") == spec["path"])
        and ("names" not in spec or spec["names"] in repr(finding))
        for finding in findings
    )


class DocumentUnreadableError(ValueError):
    """A record file that doesn't read or doesn't parse, which is no document that holds null."""


def load_document(path: Path) -> Any:
    """A record file as data: TOML, YAML or JSON, or a Markdown file's front matter. A file that doesn't read or
    parse raises ``DocumentUnreadableError``; one that parses to null gives None."""
    try:
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".toml":
            return tomllib.loads(text)
        if path.suffix == ".md":
            parts = text.split("---\n", 2)
            text = parts[1] if len(parts) == 3 and parts[0] == "" else ""
        return yaml.safe_load(text)
    except (OSError, UnicodeDecodeError, yaml.YAMLError, tomllib.TOMLDecodeError) as error:
        raise DocumentUnreadableError(f"{path.name} doesn't read: {error}") from error


def read_document(path: Path) -> Any:
    """``load_document``'s data, None when the file doesn't read."""
    try:
        return load_document(path)
    except DocumentUnreadableError:
        return None
