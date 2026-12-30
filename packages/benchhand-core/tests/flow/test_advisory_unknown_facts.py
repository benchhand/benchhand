# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A fact the advisory flow engine can't read is unknown, never a value it stands in with (design-v8.7 §5 Flow
graph; §14 M3.8; bead bhn-ni4ib.38; PR #1180 review r2, P0 #4 to #6).

Each case is a copy of ``lamp-fdm`` opened through ``benchhand mcp``'s chain, with a flow.toml whose condition would
pass on the stand-in: an empty list for a folder that can't be listed, an older save's checks for a newer save whose
manifest can't be read, the shipped fidelity for the project's own fidelity list, no output for a stage the shipped
list can't be asked about, and the shipped flow for a flow.toml that can't be read. The condition is ``unknown``
with its reason, a condition that reads another fact still evaluates, and ``flow.advance`` still moves."""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_core.project.ulid import new_ulid
from git_support import lamp, plain_git, repository
from project.decision_support import Inputs, Project, codes, server

pytestmark = pytest.mark.usefixtures(plain_git.__name__)

GUIDE = "flow.guide"
ADVANCE = "flow.advance"
DECISION = (
    b'+++\nid = "DR-001"\ntitle = "A choice"\nstatus = "proposed"\ndate = "2026-12-24"\n+++\n'
    b"A decision the folder holds.\n"
)


@pytest.fixture(scope="module")
def run() -> tuple[Inputs, Any]:
    return server()


def _opened(run: tuple[Inputs, Any], tmp_path: Path, stage: str) -> Project:
    """A copy of lamp-fdm in a repository, at ``stage``, opened through ``project.open``."""
    inputs, chain = run
    folder = lamp(repository(tmp_path / "repo") / "lamp")
    with (folder / "benchhand.toml").open("a", encoding="utf-8") as settings:
        settings.write(f'\n[flow]\nstage = "{stage}"\n')
    inputs.session.current = type(inputs.session.current)()
    project = Project(chain, inputs.session, folder)
    opened = project.call("project.open", {"folder": str(folder), "init": True, "adopt_repository": True})
    assert opened["status"] == "ok", opened
    return project


def _flow(folder: Path, source: str, to: str, cel: str, extra: str = "") -> None:
    """flow.toml with its own stages, ``source`` and ``to``, and one transition from ``source`` to ``to`` whose
    conditions are ``cel`` and ``stage.index >= 0``, which reads no other fact; then ``extra``."""

    def when(expression: str, message: str) -> str:
        quoted = expression.replace('"', '\\"')
        return f'\n[[transitions.when]]\ncel = "{quoted}"\nmessage = "{message}"\nnext = "flow.guide"\n'

    text = "".join(
        f'\n[[stages]]\nid = "{each}"\ntitle = "{each}"\nphase = "develop"\nguides = {{}}\noutputs = []\n'
        for each in (source, to)
    )
    text += f'\n[[transitions]]\nfrom = "{source}"\nto = "{to}"\n'
    text += when(cel, "the fact's condition") + when("stage.index >= 0", "the stage's condition") + extra
    with (folder / "flow.toml").open("a", encoding="utf-8") as flow:
        flow.write(text)


def _results(result: dict[str, Any]) -> list[tuple[str, str | None]]:
    return [(each["result"], each.get("reason")) for each in result["payload"]["conditions"]]


# --- a folder that can't be listed (P0 #4) -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "cel"), [("parts", "record.parts.size() == 0"), ("decisions", "decisions.items.size() == 0")]
)
def test_a_folder_that_cant_be_listed_makes_its_fact_unknown_never_empty(
    run: tuple[Inputs, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, cel: str
) -> None:
    """``parts/`` or ``decisions/`` holds an entry, and listing it is refused: the condition that it is empty is
    ``unknown`` with the folder as the reason, the stage's condition still passes, and the advance moves with the
    warning."""
    project = _opened(run, tmp_path, "layout")
    _flow(project.folder, "layout", "parts", cel)
    (project.folder / "decisions").mkdir(exist_ok=True)
    (project.folder / "decisions" / "DR-001-a-choice.md").write_bytes(DECISION)
    denied = project.folder / name
    real = Path.iterdir

    def iterdir(self: Path) -> Iterator[Path]:
        if self == denied:
            raise PermissionError(13, "Permission denied", str(self))
        return real(self)

    monkeypatch.setattr(Path, "iterdir", iterdir)

    guided = project.call(GUIDE, {})
    advanced = project.call(ADVANCE, {"op_id": new_ulid(), "to": "parts"})

    reason = f"{name}/ can't be listed (EACCES), so what it holds isn't known"
    assert guided["status"] == "ok", guided
    assert _results(guided) == [("unknown", reason), ("pass", None)]
    assert advanced["status"] == "ok", advanced
    assert advanced["payload"]["stage"] == "parts"
    assert "flow.condition_unmet" in codes(advanced)


def test_a_decisions_folder_that_is_a_link_to_nowhere_is_unknown_never_absent(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    """``decisions`` is a link to a folder that doesn't exist: it is there and can't be listed, so the condition
    that there is no decision is ``unknown``, never a pass on a folder read as absent."""
    project = _opened(run, tmp_path, "layout")
    _flow(project.folder, "layout", "parts", "decisions.items.size() == 0")
    (project.folder / "decisions").symlink_to("nowhere")

    guided = project.call(GUIDE, {})

    assert _results(guided) == [
        ("unknown", "decisions/ can't be listed (ENOENT), so what it holds isn't known"),
        ("pass", None),
    ], guided


# --- a newer save whose manifest can't be read (P0 #5) -----------------------------------------------------------


def _save(project: Project, message: str) -> None:
    saved = project.call("version.save", {"message": message, "op_id": new_ulid()})
    assert saved["status"] == "ok", saved.get("findings")


def _hollowed(root: Path) -> str:
    """The newest tag of the repository ``root`` made again with its name and message on a commit whose tree holds
    nothing, so its version holds no manifest: the tag's name."""
    repo = pygit2.Repository(str(root))
    names = sorted(
        (ref.removeprefix("refs/tags/") for ref in repo.references if ref.startswith("refs/tags/")),
        key=lambda name: [int(part) for part in name.lstrip("v").split(".")],
    )
    name = names[-1]
    tag = repo.references[f"refs/tags/{name}"].peel(pygit2.Tag)
    signature = pygit2.Signature("editor", "editor@example.com")
    empty = repo.TreeBuilder().write()
    commit = repo.create_commit(None, signature, signature, "hollow", empty, [])
    repo.references.delete(f"refs/tags/{name}")
    repo.create_tag(name, commit, pygit2.enums.ObjectType.COMMIT, signature, tag.message)
    return name


def test_a_newer_save_whose_manifest_cant_be_read_never_lends_its_checks_from_an_older_one(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    """Two named saves, and a condition the older one's checks meet; the newer tag keeps its name and the project's
    message on a commit with no manifest: the condition at ``layout`` is ``unknown``, naming that tag, not a pass
    borrowed from the older save, and the stage's condition still passes."""
    project = _opened(run, tmp_path, "layout")
    _flow(project.folder, "layout", "parts", "version.save_checks.size() > 0")
    _save(project, "first")
    before = project.call(GUIDE, {})
    with (project.folder / "requirements.toml").open("a", encoding="utf-8") as requirements:
        requirements.write("# a second look\n")
    _save(project, "second")
    name = _hollowed(tmp_path / "repo")

    guided = project.call(GUIDE, {})

    assert _results(before) == [("pass", None), ("pass", None)], before
    assert _results(guided) == [
        (
            "unknown",
            f"it reads version, and the project's tag {name} holds no manifest benchhand reads, so its newest "
            "version isn't known",
        ),
        ("pass", None),
    ], guided


# --- rules.outputs (P0 #6, and the shipped list with no output) -------------------------------------------------


_OWN_FIDELITY = 'name = "project.fidelity"\n\n[[rule.match]]\noutput = \'"F2"\'\n'


def test_a_project_s_own_fidelity_list_is_unknown_never_the_shipped_list_s_output(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    """At ``layout`` the shipped fidelity list gives ``F1`` and the project's own ``[rules.fidelity]`` gives
    ``F2``: a condition on ``F1`` is ``unknown`` in both the guide and the advance, which still moves, and the guide
    names no fidelity."""
    project = _opened(run, tmp_path, "layout")
    (project.folder / "fidelity.cel.toml").write_text(_OWN_FIDELITY, encoding="utf-8")
    own = '\n[rules.fidelity]\npath = "fidelity.cel.toml"\n'
    _flow(project.folder, "layout", "parts", 'rules.outputs.fidelity == "F1"', own)

    guided = project.call(GUIDE, {})
    advanced = project.call(ADVANCE, {"op_id": new_ulid(), "to": "parts"})

    reason = "it reads rules, and the project's own rule lists (fidelity) aren't read into rules.outputs yet"
    assert guided["status"] == "ok", guided
    assert _results(guided) == [("unknown", reason), ("pass", None)]
    assert "fidelity" not in guided["payload"]
    assert advanced["status"] == "ok", advanced
    assert [(each["result"], each.get("reason")) for each in advanced["payload"]["conditions"]] == _results(
        guided
    )


def test_a_stage_the_shipped_fidelity_list_gives_no_output_makes_rules_unknown_never_absent(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    """At ``prototype``, a stage of the project's own that the shipped fidelity list can't be asked about, a
    condition that no fidelity is given, ``!has(rules.outputs.fidelity)``, is ``unknown``, never a pass on an
    output that was never read."""
    project = _opened(run, tmp_path, "prototype")
    _flow(project.folder, "prototype", "layout", "!has(rules.outputs.fidelity)")

    guided = project.call(GUIDE, {})

    assert _results(guided) == [
        ("unknown", "it reads rules, and the fidelity list gives the stage no output"),
        ("pass", None),
    ], guided


# --- a flow.toml that can't be read ------------------------------------------------------------------------------


def test_a_flow_toml_that_is_a_link_to_nowhere_is_its_finding_never_the_shipped_flow(
    run: tuple[Inputs, Any], tmp_path: Path
) -> None:
    """flow.toml replaced, after the open, by a link to a file that doesn't exist: the guide warns with the read's
    finding and evaluates no condition, where the shipped flow's ``specify`` conditions would pass on lamp-fdm."""
    project = _opened(run, tmp_path, "specify")
    flow = project.folder / "flow.toml"
    flow.unlink()
    flow.symlink_to("nowhere.toml")

    guided = project.call(GUIDE, {})

    assert guided["status"] == "ok", guided
    assert "conditions" not in guided["payload"], guided
    assert [(each["severity"], each["code"]) for each in guided["findings"]] == [
        ("warning", "record.missing")
    ]


# --- a [flow] stage an editor changed before the move's lock ----------------------------------------------------


def test_a_stage_an_editor_made_no_name_before_the_move_is_a_conflict_never_the_first_stage(
    run: tuple[Inputs, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The open read ``stage = "specify"``; before the advance takes the lock an editor saves ``stage = 3``: the
    advance is ``write.conflict`` and keeps the editor's bytes, never a move from the first stage, ``ground``, to
    ``intent`` over them."""
    from benchhand_core.project import stage_moves as moves

    project = _opened(run, tmp_path, "specify")
    settings = project.folder / "benchhand.toml"
    edited = settings.read_bytes().replace(b'stage = "specify"', b"stage = 3")
    real = moves.locked

    @contextlib.contextmanager
    def edited_then_locked(call: Any) -> Iterator[None]:
        settings.write_bytes(edited)
        with real(call):
            yield

    monkeypatch.setattr(moves, "locked", edited_then_locked)

    advanced = project.call(ADVANCE, {"op_id": new_ulid(), "to": "intent"})

    assert (advanced["status"], codes(advanced)) == ("refused", ["write.conflict"]), advanced
    assert settings.read_bytes() == edited
