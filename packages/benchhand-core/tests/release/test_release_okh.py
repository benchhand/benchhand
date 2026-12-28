# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``okh.toml`` of a release: derived from the release manifest and the project's ``[project]`` table, stored
with the approval beside ``manifest.json``, copied into the zip by ``release.compose`` and checked by
``version.verify`` (design-v8.8 §M6.6; bead bhn-bn3w.9.19, M6.6b).

The lamp is saved, built on the in-process kernel, attached, approved and composed with the real
:func:`~benchhand_core.release.approve.approve` and :func:`~benchhand_core.release.compose.compose`, as
``test_release_compose`` does. The OKH-LOSH schema is AGPL-3.0-or-later, so it isn't vendored: the file is held to
the ``store/okh`` contract, which names OKH v2.4's fields."""

from __future__ import annotations

import io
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
from benchhand_core.release import approve as approving
from benchhand_core.release.compose import compose
from benchhand_core.release.pending import pending_ref
from project.save_support import World

from release.test_release_compose import approved, built, composed, repo_of
from release.test_release_compose import no_signing_key as no_signing_key

_SCHEMA = "https://benchhand.dev/contracts/store/okh.schema.json"
_APPROVED_AT = "2026-11-02T23:59:59Z"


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


class _Released(NamedTuple):
    project: World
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
        yield _Released(project, composed(project, version).zip, data)


def test_a_waived_lamp_s_okh_toml_validates_against_the_okh_contract(released: _Released) -> None:
    document = _okh(released.project, released.zip)

    assert violations(_SCHEMA, document) == []
    assert OkhManifest.model_validate(document)
    assert document["okhv"] == "2.4"
    assert (document["name"], document["readme"], document["bom"]) == ("Lamp arm", "index.html", "bom.csv")
    assert set(document) == {"okhv", "name", "version", "release_date", "readme", "bom"}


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


def test_a_blank_maker_leaves_organization_out(tmp_path: Path) -> None:
    document = _okh_of_lamp(tmp_path, _project_table(maker="   ", licensor="Sjors Robroek"))

    assert "organization" not in document
    assert document["licensor"] == "Sjors Robroek"


def test_a_known_maker_is_the_organization(tmp_path: Path) -> None:
    document = _okh_of_lamp(tmp_path, _project_table(maker="Example Workshop"))

    assert document["organization"] == "Example Workshop"
    assert "licensor" not in document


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
