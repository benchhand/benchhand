# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``okh.toml`` of a release, a partial Benchhand export: derived from the release manifest and the project's ``[project]`` table, stored
with the approval beside ``manifest.json``, copied into the zip by ``release.compose`` and checked by
``version.verify`` (design-v8.8 §M6.6; bead bhn-bn3w.9.19, M6.6b).

The lamp is saved, built on the in-process kernel, attached, approved and composed with the real
:func:`~benchhand_core.release.approve.approve` and :func:`~benchhand_core.release.compose.compose`, as
``test_release_compose`` does. The OKH-LOSH schema is AGPL-3.0-or-later, so it isn't vendored: the file is held to
the ``store/okh`` contract, which names OKH v2.4's fields."""

from __future__ import annotations

import io
import re
import tomllib
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, NamedTuple

import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.store.okh_schema import OkhManifest
from benchhand_contracts.validation import violations
from benchhand_core.project.open import Opened
from benchhand_core.project.read import TOML_CAP_BYTES
from benchhand_core.release import approve as approving
from benchhand_core.release.compose import compose
from benchhand_core.release.okh import project_settings
from benchhand_core.release.pending import pending_ref
from benchhand_core.release.verify import Verified, verify_version
from project.save_support import World

from release.test_release_compose import approved, built, composed, repo_of
from release.test_release_compose import no_signing_key as no_signing_key

_SCHEMA = "https://benchhand.dev/contracts/store/okh.schema.json"
_APPROVED_AT = "2026-11-02T23:59:59Z"
_MISSING = ["repo", "license", "licensor", "function"]
"""What a lamp release lacks of OKH 2.4's required fields: no ``[project]`` field holds ``repo``, ``license`` or
``function``, and the lamp names no licensor."""


def _zip_member(project: World, zip_path: str, name: str) -> bytes:
    with zipfile.ZipFile(io.BytesIO((project.folder / zip_path).read_bytes())) as archive:
        return archive.read(name)


def _project_table(**fields: str) -> Callable[[Path], None]:
    """An edit of the lamp's ``benchhand.toml`` that adds each of ``fields`` to its ``[project]`` table."""

    def edit(folder: Path) -> None:
        path = folder / "benchhand.toml"
        lines = "".join(f'{key} = "{value}"\n' for key, value in fields.items())
        path.write_text(path.read_text(encoding="utf-8").replace("[project]\n", f"[project]\n{lines}", 1))

    return edit


def _okh(project: World, zip_path: str) -> dict[str, Any]:
    return tomllib.loads(_zip_member(project, zip_path, "okh.toml").decode("utf-8"))


def _untitled(**fields: str) -> Callable[[Path], None]:
    """An edit of the lamp's ``benchhand.toml`` that drops its ``title`` and adds each of ``fields``."""
    add = _project_table(**fields)

    def edit(folder: Path) -> None:
        path = folder / "benchhand.toml"
        path.write_text(re.sub(r"(?m)^title = .*\n", "", path.read_text(encoding="utf-8")))
        add(folder)

    return edit


class _Released(NamedTuple):
    project: World
    version: str
    zip: str
    stored: bytes
    """The ``okh.toml`` the approval's pending commit holds."""


@pytest.fixture(scope="module")
def released(tmp_path_factory: pytest.TempPathFactory) -> Iterator[_Released]:
    """The lamp approved at the last second of 2026-11-02 and composed on the real, later day, once."""
    with pytest.MonkeyPatch.context() as patch:
        home = tmp_path_factory.mktemp("home")
        patch.setenv("HOME", str(home))
        patch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
        patch.setattr(approving, "_now", lambda: _APPROVED_AT)
        project, version = built(tmp_path_factory.mktemp("released"))
        stored = approved(project, version)
        repo = repo_of(project)
        pending = repo[stored.commit].peel(pygit2.Commit)
        data = repo[pending.tree["okh.toml"].id].peel(pygit2.Blob).data
        yield _Released(project, version, composed(project, version).zip, data)


_BOTH = ["repo", "license", "function"]
_NAME_ONLY = ["repo", "license", "licensor", "function"]
_LICENSOR_ONLY = ["name", "repo", "license", "function"]
_NEITHER = ["name", "repo", "license", "licensor", "function"]


def _okh_document(*, name: bool, licensor: bool, missing: list[str]) -> dict[str, Any]:
    document: dict[str, Any] = {
        "okhv": "2.4",
        "version": "0.1.0",
        "release_date": "2026-12-24",
        "benchhand": {"partial": True, "source": "manifest.json", "missing": missing},
    }
    if name:
        document["name"] = "Lamp arm"
    if licensor:
        document["licensor"] = "Sjors Robroek"
    return document


@pytest.mark.parametrize(
    ("name", "licensor", "missing"),
    [
        (True, True, _BOTH),
        (True, False, _NAME_ONLY),
        (False, True, _LICENSOR_ONLY),
        (False, False, _NEITHER),
    ],
)
def test_the_schema_accepts_the_list_the_renderer_emits_for_each_mix_of_name_and_licensor(
    name: bool, licensor: bool, missing: list[str]
) -> None:
    assert violations(_SCHEMA, _okh_document(name=name, licensor=licensor, missing=missing)) == []


@pytest.mark.parametrize(
    ("name", "licensor", "missing"),
    [
        (True, True, ["name", "repo", "function"]),
        (True, True, _NAME_ONLY),
        (True, False, _BOTH),
        (True, False, _NEITHER),
        (False, True, _NAME_ONLY),
        (False, True, _NEITHER),
        (False, False, _LICENSOR_ONLY),
        (False, False, _BOTH),
    ],
)
def test_the_schema_refuses_a_list_the_renderer_can_not_emit_for_that_mix_of_name_and_licensor(
    name: bool, licensor: bool, missing: list[str]
) -> None:
    assert violations(_SCHEMA, _okh_document(name=name, licensor=licensor, missing=missing)) != []


def test_a_waived_lamp_s_okh_toml_validates_against_the_okh_contract(released: _Released) -> None:
    document = _okh(released.project, released.zip)

    assert violations(_SCHEMA, document) == []
    assert OkhManifest.model_validate(document)
    assert document["okhv"] == "2.4"
    assert (document["name"], document["readme"], document["bom"]) == ("Lamp arm", "index.html", "bom.csv")
    assert set(document) == {"okhv", "name", "version", "release_date", "readme", "bom", "benchhand"}


def test_the_okh_toml_declares_in_itself_that_it_is_partial_and_names_what_it_lacks(
    released: _Released,
) -> None:
    """A recipient who extracts the verified zip sees from the file alone that it isn't a submission-ready OKH
    manifest: a top comment says so and says what ``verify`` means, the ``[benchhand]`` table lists the missing
    required fields and the source manifest, and no unavailable field is written."""
    text = _zip_member(released.project, released.zip, "okh.toml").decode("utf-8")
    document = tomllib.loads(text)

    assert text.startswith("# A partial Benchhand export, not a complete OKH-LOSH manifest")
    assert "integrity check, not a conformance check" in text.split("\n\n", 1)[0]
    assert document["benchhand"] == {"partial": True, "source": "manifest.json", "missing": _MISSING}
    assert not {"repo", "license", "licensor", "function", "organization"} & set(document)


def test_the_partial_okh_toml_still_passes_benchhand_verification(released: _Released) -> None:
    found = verify_version(released.project.open(), released.version)

    assert isinstance(found, Verified), found
    rows = {each.check: each.verdict for each in found.checks}
    assert (rows["zip"], rows["entries"]) == ("pass", "pass")


def test_the_okh_toml_holds_no_human_owned_string(released: _Released) -> None:
    text = _zip_member(released.project, released.zip, "okh.toml").decode("utf-8")

    assert text.strip() and "HUMAN-OWNED" not in text


def test_the_release_date_is_the_approval_s_date_after_a_compose_on_a_later_day(released: _Released) -> None:
    """The approval is dated the last second of 2026-11-02 and the zip is composed on the real, later day: its
    ``okh.toml`` and the one stored with the approval both hold the approval's date."""
    issued = _zip_member(released.project, released.zip, "okh.toml")

    assert tomllib.loads(issued.decode("utf-8"))["release_date"] == "2026-11-02"
    assert issued == released.stored


def _okh_of_lamp(tmp_path: Path, edit: Callable[[Path], None]) -> dict[str, Any]:
    project, version = built(tmp_path, edit)
    approved(project, version)
    return _okh(project, composed(project, version).zip)


def test_a_known_licensor_is_written_and_no_longer_missing(tmp_path: Path) -> None:
    document = _okh_of_lamp(tmp_path, _project_table(maker="   ", licensor="Sjors Robroek"))

    assert document["licensor"] == "Sjors Robroek"
    assert document["benchhand"]["missing"] == ["repo", "license", "function"]


def test_an_untitled_project_at_the_repository_root_with_only_a_maker_gets_no_invented_identity(
    tmp_path: Path,
) -> None:
    """No title and no folder name give no ``name``, and a ``maker`` is who makes the product, not who maintains
    the project, so it gives no ``organization`` either: nothing is written in their place."""
    project, version = built(tmp_path, _untitled(maker="Example Workshop"), subfolder=None)
    approved(project, version)

    document = _okh(project, composed(project, version).zip)

    assert not {"name", "organization", "maker"} & set(document)
    assert document["benchhand"]["missing"] == ["name", *_MISSING]
    assert violations(_SCHEMA, document) == []


def test_a_project_table_that_is_a_link_in_the_version_s_tree_is_refused(tmp_path: Path) -> None:
    """A git link blob at ``benchhand.toml`` isn't parsed as the project's config, as a link isn't for any read."""
    repo_tree = _tree_with(tmp_path, b'[project]\nlicensor = "Link target"\n', pygit2.enums.FileMode.LINK)

    with pytest.raises(ValueError, match="link"):
        project_settings(repo_tree)


def test_a_project_table_past_the_toml_limit_is_refused(tmp_path: Path) -> None:
    big = b'[project]\ntitle = "' + b"x" * (TOML_CAP_BYTES + 1) + b'"\n'

    with pytest.raises(ValueError, match="past the limit"):
        project_settings(_tree_with(tmp_path, big, pygit2.enums.FileMode.BLOB))


def test_a_version_without_a_config_file_has_no_project_table(tmp_path: Path) -> None:
    assert project_settings(_tree_with(tmp_path, None, pygit2.enums.FileMode.BLOB)) is None


def _tree_with(root: Path, data: bytes | None, mode: pygit2.enums.FileMode) -> pygit2.Tree:
    """A tree of a scratch repository in ``root`` that holds ``data`` as ``benchhand.toml`` with ``mode`` (nothing
    for None)."""
    repo = pygit2.init_repository(str(root), bare=True)
    builder = repo.TreeBuilder()
    builder.insert("other.txt", repo.create_blob(b"x"), pygit2.enums.FileMode.BLOB)
    if data is not None:
        builder.insert("benchhand.toml", repo.create_blob(data), mode)
    return repo[builder.write()].peel(pygit2.Tree)


def _pending_okh_replaced(project: World, version: str, data: bytes) -> None:
    """The pending commit rewritten with ``data`` as its ``okh.toml``, its parent and other files kept."""
    repo = repo_of(project)
    opened: Opened = project.open()
    reference = repo.references[pending_ref(opened.project_id, version)]
    commit = repo[reference.target].peel(pygit2.Commit)
    builder = repo.TreeBuilder(commit.tree)
    builder.insert("okh.toml", repo.create_blob(data), pygit2.enums.FileMode.BLOB)
    replaced = repo.create_commit(
        None, commit.author, commit.committer, commit.message, builder.write(), commit.parent_ids
    )
    reference.set_target(replaced)


def test_a_pending_okh_toml_that_isn_t_the_one_its_manifest_derives_is_not_composed(tmp_path: Path) -> None:
    project, version = built(tmp_path)
    approved(project, version)
    _pending_okh_replaced(project, version, b'okhv = "2.4"\n')

    found = compose(project.open(), version)

    assert isinstance(found, Finding)
    assert found.code == "release.record_unreadable"
    assert not (project.folder / "exports").exists()
