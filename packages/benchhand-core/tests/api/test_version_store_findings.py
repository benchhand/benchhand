# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The findings of ``version.list`` for a tag that names the project and holds no version of it (bhn-tw6t2, mutmut
"no tests"; design-v8.7 §8).

A tag whose message names the project and whose version holds no manifest of it is left out of ``version.list``
with ``version.tag_damaged``, whether its message records the folder the manifest was saved in or, as a 0.1.0
writer's did, none. Each case runs through the shipped chain on the ``mcp`` surface, over the bracket project of
``api/test_version_store_tools.py``, whose fixtures it shares."""

from __future__ import annotations

import json
from typing import Any

import pygit2
from git_support import plain_git

from api.test_version_store_tools import World, run, template, world

__all__ = ["plain_git", "run", "template", "world"]  # the fixtures, imported so pytest finds them

_SIGNATURE = pygit2.Signature("Test", "test@example.invalid", 1767225600, 0)


def _ok(result: dict[str, Any]) -> dict[str, Any]:
    assert result["status"] == "ok", result
    return result["payload"]


def _findings(result: dict[str, Any]) -> list[tuple[str, str, str | None]]:
    return [(each["code"], each["severity"], each.get("subject")) for each in result.get("findings", [])]


def _tag_message(world: World, tag: str) -> dict[str, Any]:
    repo = pygit2.Repository(str(world.root))
    document: dict[str, Any] = json.loads(repo.references[f"refs/tags/{tag}"].peel(pygit2.Tag).raw_message)
    return document


def _empty_commit(world: World) -> pygit2.Oid:
    """A commit whose tree holds nothing: no version's manifest is in it."""
    repo = pygit2.Repository(str(world.root))
    tree = repo.TreeBuilder().write()
    return repo.create_commit(None, _SIGNATURE, _SIGNATURE, "a commit with no manifest\n", tree, [])


def _tagged(world: World, name: str, commit: pygit2.Oid, message: dict[str, Any]) -> None:
    """The annotated tag ``name`` on ``commit``, carrying ``message`` as a save writes its tag message."""
    repo = pygit2.Repository(str(world.root))
    text = json.dumps(message, indent=1, sort_keys=True) + "\n"
    repo.create_tag(name, commit, pygit2.enums.ObjectType.COMMIT, _SIGNATURE, text)


def _versions(listed: dict[str, Any]) -> list[str]:
    return [entry["version"] for entry in listed["versions"]]


def test_a_tag_of_this_project_whose_version_holds_no_manifest_is_left_out_with_a_warning(
    world: World,
) -> None:
    first = _ok(world.save("the first bracket"))
    assert "project_path" in _tag_message(world, "v0.1.0")
    _tagged(world, "v0.2.0", _empty_commit(world), _tag_message(world, "v0.1.0"))

    listed = world.call("version.list", {})

    assert listed["status"] == "ok", listed
    assert _versions(listed["payload"]) == ["0.1.0"]
    assert listed["payload"]["versions"][0]["version_commit"] == first["version_commit"]
    assert _findings(listed) == [("version.tag_damaged", "warning", "v0.2.0")]


def test_a_tag_that_records_no_folder_and_whose_version_holds_no_manifest_is_left_out_with_a_warning(
    world: World,
) -> None:
    _ok(world.save("the first bracket"))
    legacy = {key: value for key, value in _tag_message(world, "v0.1.0").items() if key != "project_path"}
    _tagged(world, "v0.2.0", _empty_commit(world), legacy)

    listed = world.call("version.list", {})

    assert listed["status"] == "ok", listed
    assert _versions(listed["payload"]) == ["0.1.0"]
    assert _findings(listed) == [("version.tag_damaged", "warning", "v0.2.0")]


def test_every_damaged_tag_is_named_in_the_order_of_its_name(world: World) -> None:
    _ok(world.save("the first bracket"))
    message = _tag_message(world, "v0.1.0")
    empty = _empty_commit(world)
    for name in ("v0.4.0", "v0.2.0", "v0.3.0"):
        _tagged(world, name, empty, message)

    listed = world.call("version.list", {})

    assert [subject for _, _, subject in _findings(listed)] == ["v0.2.0", "v0.3.0", "v0.4.0"]
    assert _versions(listed["payload"]) == ["0.1.0"]


def test_a_tag_of_another_project_is_not_named(world: World) -> None:
    """Its message names a project this one isn't, so the list says nothing of it."""
    _ok(world.save("the first bracket"))
    message = {**_tag_message(world, "v0.1.0"), "project_id": "01JZZZZZZZZZZZZZZZZZZZZZZZ"}
    _tagged(world, "v0.2.0", _empty_commit(world), message)

    listed = world.call("version.list", {})

    assert listed["status"] == "ok", listed
    assert _findings(listed) == []
