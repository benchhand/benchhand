# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``project.open`` and ``flow.guide`` through the shipped registry and chain, on real git (spec 014, FR-027 and
FR-028; design-v8.7 §5 Open; M1.6, bead bhn-yxm1r.6).

The session is a server's: unbound until a ``project.open`` with a folder binds it, then held. Each result is the
envelope the client receives; the chain checks it against the tool's output contract."""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_core.config.limits import ResolvedLimits, resolve_limits
from benchhand_core.config.load import ConfigRead
from benchhand_core.middleware import (
    BindRefused,
    BoundProject,
    CallContext,
    CallState,
    Chain,
    Envelope,
    JobServicePort,
    NoJobService,
    OneShotSession,
    ProjectBinding,
    ProjectSession,
    Surface,
    build_chain,
)
from benchhand_core.middleware.descriptors import defined_flags
from benchhand_core.project.open import Opened, open_project
from git_support import git, lamp, plain_git, repository, snapshot
from project.save_support import saved, world
from repo_support import CHECKOUT

__all__ = ["plain_git"]  # the autouse fixture, imported so pytest finds it

FLAGS = defined_flags(CHECKOUT / "packages" / "benchhand" / "src" / "benchhand" / "flags.json")


class ServerSession:
    """A server's session: bound once, by ``project.open``, and then only to its own folder."""

    def __init__(self) -> None:
        self.bound: ProjectBinding | None = None

    def binding(self) -> ProjectBinding | None:
        return self.bound

    def bind(self, folder: Path, project: BoundProject | None = None) -> ProjectBinding:
        del project  # this fake records only the folder
        resolved = Path(os.path.realpath(folder))
        if self.bound is None:
            self.bound = ProjectBinding(resolved, "project_open")
        elif self.bound.root != resolved:
            raise BindRefused(self.bound)
        return self.bound

    def accepts(self, folder: Path) -> bool:
        return self.bound is None or self.bound.root == Path(os.path.realpath(folder))

    @contextmanager
    def reserved(self, folder: Path) -> Iterator[None]:
        if not self.accepts(folder):
            raise BindRefused(self.bound)
        yield

    @property
    def v8_layout(self) -> bool:
        return True


@dataclass(frozen=True)
class Inputs:
    """A run's inputs with no configuration file, over ``session``."""

    session: ProjectSession
    project_root: Path | None = None
    config_files: tuple[ConfigRead, ...] = ()
    jobs: JobServicePort = field(default_factory=NoJobService)
    home: Path | None = None
    config_findings: tuple[Finding, ...] = ()
    environ: Mapping[str, str] = field(default_factory=dict)

    @property
    def limits(self) -> ResolvedLimits:
        return resolve_limits(())

    def config(self) -> BenchhandConfig:
        return BenchhandConfig()

    def report_config(self, call: CallState) -> None:
        return None


class SessionSlot:
    """The session of the module's chain, swapped for each test, so the registry and chain are built once."""

    def __init__(self) -> None:
        self.current: ProjectSession = ServerSession()

    def binding(self) -> ProjectBinding | None:
        return self.current.binding()

    def bind(self, folder: Path, project: BoundProject | None = None) -> ProjectBinding:
        return self.current.bind(folder, project)

    def accepts(self, folder: Path) -> bool:
        return self.current.accepts(folder)

    def reserved(self, folder: Path) -> AbstractContextManager[None]:
        return self.current.reserved(folder)

    @property
    def v8_layout(self) -> bool:
        return True


SLOT = SessionSlot()


@pytest.fixture(scope="module")
def module_chain() -> Chain:
    _registry, chain = build_chain(Inputs(SLOT), defined_flags=FLAGS, enabled_flags=FLAGS)
    return chain


@pytest.fixture
def chain_for(module_chain: Chain) -> Callable[[ProjectSession], Chain]:
    """The module's chain over a session of the test's own."""

    def bound(session: ProjectSession) -> Chain:
        SLOT.current = session
        return module_chain

    return bound


def _call(
    chain: Chain, tool: str, arguments: dict[str, object], *, project_root: Path | None = None
) -> Envelope:
    """Call ``tool`` as an MCP client does; ``project_root`` is the project the edge resolved at start, if any."""
    context = CallContext(
        project_root=project_root, session_id="s", call_id="c", benchhand_version="0.0.0", surface=Surface.mcp
    )
    return chain.call(tool, json.dumps(arguments).encode(), context)


def _sent(result: Envelope) -> dict[str, Any]:
    """The envelope as the client receives it."""
    return result.model_dump(mode="json", exclude_none=True)


def test_open_with_init_binds_the_session_and_reports_the_project(
    chain_for: Callable[[ProjectSession], Chain], tmp_path: Path
) -> None:
    session = ServerSession()
    chain = chain_for(session)
    folder = tmp_path / "lamp"
    folder.mkdir()

    result = _sent(_call(chain, "project.open", {"folder": str(folder), "init": True}))

    assert result["status"] == "ok"
    payload = result["payload"]
    assert isinstance(payload, dict)
    assert payload == {
        "root": str(folder.resolve()),
        "source": "project_open",
        "project_id": payload["project_id"],
        "read_only": False,
    }
    assert session.bound == ProjectBinding(folder.resolve(), "project_open")
    assert git(folder, "symbolic-ref", "HEAD") == "refs/heads/main"
    again = _sent(_call(chain, "project.open", {}))
    assert again["payload"] == payload


def test_with_no_project_bound_open_without_a_folder_is_refused_and_the_guide_names_project_open(
    chain_for: Callable[[ProjectSession], Chain],
) -> None:
    chain = chain_for(ServerSession())

    opened = _sent(_call(chain, "project.open", {}))
    guided = _sent(_call(chain, "flow.guide", {}))

    assert opened["status"] == "refused"
    assert [finding["code"] for finding in opened["findings"]] == ["project.not_bound"]
    assert "payload" not in opened
    assert [(each["tool"], each["needs_user"]) for each in opened["next_actions"]] == [("project.open", True)]
    assert guided["status"] == "ok"
    assert [(action["tool"], action["arguments"]) for action in guided["next_actions"]] == [
        ("project.open", {})
    ]
    assert guided["payload"]["fragment"] == "guides/open-project.md"


def test_a_folder_with_no_project_is_refused_with_the_init_call_and_the_session_stays_unbound(
    chain_for: Callable[[ProjectSession], Chain], tmp_path: Path
) -> None:
    session = ServerSession()
    folder = lamp(tmp_path / "lamp")
    before = snapshot(tmp_path)

    result = _sent(_call(chain_for(session), "project.open", {"folder": str(folder)}))

    assert result["status"] == "refused"
    assert [finding["code"] for finding in result["findings"]] == ["project.not_found"]
    assert result["next_actions"] == [
        {
            "tool": "project.open",
            "arguments": {"folder": str(folder.resolve()), "init": True},
            "reason": result["reason"],
            "needs_user": True,
        }
    ]
    assert session.bound is None
    assert snapshot(tmp_path) == before


def test_the_guidance_of_the_init_refusal_names_only_arguments_project_open_takes(
    chain_for: Callable[[ProjectSession], Chain], tmp_path: Path
) -> None:
    """Bead bhn-l0t6a: the refusal told the agent to call ``project.open`` with the user's reply, their words quoted and
    the channel ``chat``, which the tool doesn't take: ``init`` alone is accepted. The guidance asks for what the
    next action's call takes, so it names no argument outside the input contract."""
    folder = lamp(tmp_path / "lamp")
    refused = _sent(_call(chain_for(ServerSession()), "project.open", {"folder": str(folder)}))
    [action] = refused["next_actions"]
    assert (action["tool"], action["needs_user"]) == ("project.open", True)
    schema = json.loads(
        (
            CHECKOUT
            / "packages/benchhand-contracts/src/benchhand_contracts/tools/project.open.input.schema.json"
        ).read_text(encoding="utf-8")
    )
    taken = set(schema["properties"])
    assert set(action["arguments"]) <= taken
    answer_arguments = {"reply", "quote", "channel"} - taken
    assert (
        answer_arguments
    )  # the arguments the old guidance asked for, which no tool input of project.open has
    guidance = refused["guidance"]
    assert "project.open needs the user" in guidance
    assert not [name for name in answer_arguments if name in guidance]

    confirmed = _sent(_call(chain_for(ServerSession()), "project.open", action["arguments"]))

    assert confirmed["status"] == "ok"  # the call the guidance names, with those arguments alone, opens it


def test_a_copy_is_an_error_with_project_moved_and_the_session_stays_unbound(
    chain_for: Callable[[ProjectSession], Chain], tmp_path: Path
) -> None:
    root = repository(tmp_path / "repo")
    original = lamp(root / "lamp")
    first = ServerSession()
    arguments = {"folder": str(original), "init": True, "adopt_repository": True}
    assert _call(chain_for(first), "project.open", arguments).status.value == "ok"
    copy = root / "copy"
    copy.mkdir()
    (copy / "benchhand.toml").write_bytes((original / "benchhand.toml").read_bytes())
    session = ServerSession()
    before = snapshot(tmp_path)

    result = _sent(_call(chain_for(session), "project.open", {"folder": str(copy)}))

    assert (result["status"], [finding["code"] for finding in result["findings"]]) == (
        "error",
        ["project.moved"],
    )
    assert session.bound is None
    assert snapshot(tmp_path) == before


def test_a_bound_session_refuses_another_folder_before_opening_it(
    chain_for: Callable[[ProjectSession], Chain], tmp_path: Path
) -> None:
    session = ServerSession()
    chain = chain_for(session)
    first = tmp_path / "first"
    first.mkdir()
    assert _call(chain, "project.open", {"folder": str(first), "init": True}).status.value == "ok"
    other = tmp_path / "other"
    other.mkdir()

    result = _sent(_call(chain, "project.open", {"folder": str(other), "init": True}))

    assert result["status"] == "refused"
    assert [finding["code"] for finding in result["findings"]] == ["project.session_bound"]
    assert [action["tool"] for action in result["next_actions"]] == ["project.open"]
    assert session.bound is not None and session.bound.root == first.resolve()
    assert list(other.iterdir()) == []


def test_a_run_of_one_command_takes_no_project_after_start_and_writes_nothing(
    chain_for: Callable[[ProjectSession], Chain], tmp_path: Path
) -> None:
    folder = tmp_path / "lamp"
    folder.mkdir()

    result = _sent(
        _call(chain_for(OneShotSession(None)), "project.open", {"folder": str(folder), "init": True})
    )

    assert result["status"] == "refused"
    assert [finding["code"] for finding in result["findings"]] == ["project.session_bound"]
    assert list(tmp_path.iterdir()) == [folder]
    assert list(folder.iterdir()) == []


def _audit_lines(state: Path) -> list[dict[str, Any]]:
    """Every audit entry under the user state folder of the test (conftest's ``private_user_state``)."""
    return [
        json.loads(line)
        for file in sorted(state.rglob("logs/audit/*.jsonl"))
        for line in file.read_text(encoding="utf-8").splitlines()
    ]


def _prototype(tmp_path: Path) -> Path:
    """A folder in the prototype's layout."""
    folder = tmp_path / "lamp"
    (folder / "design").mkdir(parents=True)
    (folder / "design" / "product.yaml").write_text("", encoding="utf-8")
    return folder


def _copy(tmp_path: Path) -> Path:
    """A copy of a project opened in the same worktree."""
    root = repository(tmp_path / "repo")
    original = lamp(root / "lamp")
    assert isinstance(open_project(original, init=True, adopt_repository=True), Opened)
    copy = root / "copy"
    copy.mkdir()
    (copy / "benchhand.toml").write_bytes((original / "benchhand.toml").read_bytes())
    return copy


@pytest.mark.parametrize(
    ("setup", "code"),
    [(_prototype, "project.old_layout"), (_copy, "project.moved")],
    ids=["old-layout", "moved"],
)
def test_a_refused_open_of_the_run_s_own_project_writes_no_audit_entry_into_it(
    chain_for: Callable[[ProjectSession], Chain],
    tmp_path: Path,
    setup: Callable[[Path], Path],
    code: str,
) -> None:
    """The command line's edge takes a folder that holds design/ for its project, so the run starts bound to it;
    the refused open's audit entry goes to the user state folder, not into the folder it refused."""
    folder = setup(tmp_path)
    session = OneShotSession(ProjectBinding(folder.resolve(), "root"))
    before = snapshot(tmp_path)
    state = Path(os.environ["XDG_STATE_HOME"])
    entries = len(_audit_lines(state))

    result = _sent(_call(chain_for(session), "project.open", {}, project_root=folder.resolve()))

    assert (result["status"], [finding["code"] for finding in result["findings"]]) == ("error", [code])
    assert snapshot(tmp_path) == before
    assert [entry["tool"] for entry in _audit_lines(state)[entries:]] == ["project.open"]


def test_the_guide_of_an_open_project_gives_its_stage_and_names_the_next_action(
    chain_for: Callable[[ProjectSession], Chain], tmp_path: Path
) -> None:
    session = ServerSession()
    chain = chain_for(session)
    folder = lamp(repository(tmp_path / "repo") / "lamp")
    arguments = {"folder": str(folder), "init": True, "adopt_repository": True}
    assert _call(chain, "project.open", arguments).status.value == "ok"

    guided = _sent(_call(chain, "flow.guide", {}))

    assert guided["status"] == "ok"
    payload = guided["payload"]
    assert (payload["stage"], payload["role"], payload["fragment"]) == (
        "ground",
        "lead",
        "guides/ground.md",
    )
    assert "reference" not in payload
    assert [(action["tool"], action["needs_user"]) for action in guided["next_actions"]] == [
        ("env.doctor", False)
    ]


@pytest.mark.parametrize(
    ("stage", "expected"), [("specify", "specify"), ("no_such_stage", "ground")], ids=["named", "unknown"]
)
def test_the_guide_reads_the_stage_from_benchhand_toml(
    chain_for: Callable[[ProjectSession], Chain], tmp_path: Path, stage: str, expected: str
) -> None:
    session = ServerSession()
    chain = chain_for(session)
    folder = tmp_path / "lamp"
    folder.mkdir()
    assert _call(chain, "project.open", {"folder": str(folder), "init": True}).status.value == "ok"
    with (folder / "benchhand.toml").open("a", encoding="utf-8") as settings:
        settings.write(f'\n[flow]\nstage = "{stage}"\n')

    guided = _sent(_call(chain, "flow.guide", {}))

    assert guided["payload"]["stage"] == expected


def test_the_guide_of_a_bound_folder_that_no_longer_opens_names_the_open_call(
    chain_for: Callable[[ProjectSession], Chain], tmp_path: Path
) -> None:
    """A bound project whose benchhand.toml lost its id gives the open-project guide, with the init call."""
    session = ServerSession()
    chain = chain_for(session)
    folder = tmp_path / "lamp"
    folder.mkdir()
    assert _call(chain, "project.open", {"folder": str(folder), "init": True}).status.value == "ok"
    (folder / "benchhand.toml").write_text('[git]\nbranch = "always"\n', encoding="utf-8")
    before = snapshot(tmp_path)

    guided = _sent(_call(chain, "flow.guide", {}))

    assert guided["payload"]["fragment"] == "guides/open-project.md"
    assert [(action["tool"], action["arguments"]) for action in guided["next_actions"]] == [
        ("project.open", {"init": True})
    ]
    assert snapshot(tmp_path) == before


def test_two_copies_of_one_bound_tree_give_one_guide(
    chain_for: Callable[[ProjectSession], Chain], tmp_path: Path
) -> None:
    """The guide of a bound folder that doesn't open names no folder: project.open with none opens the bound one,
    so the same tree in two places gives the same result (fuzz oracle O6)."""
    guides = []
    for place in ("work", "twin"):
        folder = _prototype(tmp_path / place).resolve()
        session = OneShotSession(ProjectBinding(folder, "root"))
        guides.append(_sent(_call(chain_for(session), "flow.guide", {}, project_root=folder)))

    assert guides[0] == guides[1]
    assert [(action["tool"], action["arguments"]) for action in guides[0]["next_actions"]] == [
        ("project.open", {})
    ]


@pytest.mark.parametrize("setup", [_prototype, _copy], ids=["old-layout", "moved"])
def test_the_guide_of_the_run_s_own_project_that_doesn_t_open_writes_nothing_into_it(
    chain_for: Callable[[ProjectSession], Chain], tmp_path: Path, setup: Callable[[Path], Path]
) -> None:
    """flow.guide reads: its audit entry for a bound folder that doesn't open goes to the user state folder, as a
    refused project.open's does."""
    folder = setup(tmp_path).resolve()
    session = OneShotSession(ProjectBinding(folder, "root"))
    before = snapshot(tmp_path)
    state = Path(os.environ["XDG_STATE_HOME"])
    entries = len(_audit_lines(state))

    guided = _sent(_call(chain_for(session), "flow.guide", {}, project_root=folder))

    assert guided["payload"]["fragment"] == "guides/open-project.md"
    assert snapshot(tmp_path) == before
    assert [entry["tool"] for entry in _audit_lines(state)[entries:]] == ["flow.guide"]


def test_a_first_open_below_the_repository_s_root_asks_the_user_and_the_confirmed_call_binds(
    chain_for: Callable[[ProjectSession], Chain], tmp_path: Path
) -> None:
    """Design-v8.7 §1: the refusal names the root, and adopting the repository is the user's call."""
    session = ServerSession()
    chain = chain_for(session)
    root = repository(tmp_path / "repo")
    folder = lamp(root / "hw" / "lamp")
    before = snapshot(tmp_path)

    asked = _sent(_call(chain, "project.open", {"folder": str(folder), "init": True}))

    assert asked["status"] == "refused"
    assert [(finding["code"], finding["host_path"]) for finding in asked["findings"]] == [
        ("git.enclosing_repo", str(root))
    ]
    confirm = {"folder": str(folder), "adopt_repository": True, "init": True}
    assert [(action["arguments"], action["needs_user"]) for action in asked["next_actions"]] == [
        (confirm, True)
    ]
    assert session.bound is None
    assert snapshot(tmp_path) == before

    adopted = _sent(_call(chain, "project.open", confirm))

    assert adopted["status"] == "ok"
    assert session.bound == ProjectBinding(folder.resolve(), "project_open")


def test_a_reinit_of_a_versioned_folder_asks_the_user_and_the_confirmed_call_binds(
    chain_for: Callable[[ProjectSession], Chain], tmp_path: Path
) -> None:
    """Bead bhn-9us1z: deleting the project id and running init must not give a folder with versions a new one
    silently; the refusal names the id to keep, and ``allow_new_identity`` is the user's call."""
    found = world(tmp_path)
    assert saved(found.save("first")).tag == "v0.1.0"
    config = found.folder / "benchhand.toml"
    old = found.open().project_id
    config.write_text(config.read_text().replace(f'id = "{old}"\n', ""))
    session = ServerSession()
    chain = chain_for(session)
    before = snapshot(tmp_path)

    asked = _sent(_call(chain, "project.open", {"folder": str(found.folder), "init": True}))

    assert (asked["status"], [finding["code"] for finding in asked["findings"]]) == (
        "refused",
        ["project.identity_conflict"],
    )
    assert old in asked["findings"][0]["message"]
    confirm = {"folder": str(found.folder), "init": True, "allow_new_identity": True}
    assert [(action["arguments"], action["needs_user"]) for action in asked["next_actions"]] == [
        (confirm, True)
    ]
    assert session.bound is None
    assert snapshot(tmp_path) == before

    confirmed = _sent(_call(chain, "project.open", confirm))

    assert confirmed["status"] == "ok" and confirmed["payload"]["project_id"] != old
    assert session.bound == ProjectBinding(found.folder.resolve(), "project_open")


def test_the_guide_of_a_bound_folder_below_an_unadopted_root_names_the_confirming_call(
    chain_for: Callable[[ProjectSession], Chain], tmp_path: Path
) -> None:
    root = repository(tmp_path / "repo")
    folder = lamp(root / "lamp").resolve()
    (folder / "benchhand.toml").write_text('[project]\nid = "01KDFZ8Q3M6V0R5T2N7XWJ4C9B"\n', encoding="utf-8")
    session = OneShotSession(ProjectBinding(folder, "root"))

    guided = _sent(_call(chain_for(session), "flow.guide", {}, project_root=folder))

    assert [(action["arguments"], action["needs_user"]) for action in guided["next_actions"]] == [
        ({"adopt_repository": True}, True)
    ]


def test_a_refused_open_of_a_folder_holding_the_user_state_folder_writes_nothing_into_it(
    chain_for: Callable[[ProjectSession], Chain], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refused open's audit entry goes to the user state folder, never into the refused folder; when that
    folder holds the user state folder, as a refused open of the home folder does, the entry is dropped with
    chain.audit.not_written instead."""
    folder = _prototype(tmp_path).resolve()
    monkeypatch.setenv("XDG_STATE_HOME", str(folder / ".local" / "state"))
    before = snapshot(tmp_path)

    result = _sent(_call(chain_for(ServerSession()), "project.open", {"folder": str(folder)}))

    assert [finding["code"] for finding in result["findings"]][0] == "project.old_layout"
    assert snapshot(tmp_path) == before


def test_a_refused_open_drops_its_audit_entry_when_the_audit_folder_leads_into_the_refused_folder(
    chain_for: Callable[[ProjectSession], Chain], tmp_path: Path
) -> None:
    """The audit destination is the final <state>/logs/audit, resolved before any folder is made, pruned or
    appended to: a link there that leads into the refused folder drops the entry with chain.audit.not_written."""
    folder = _prototype(tmp_path / "work").resolve()
    audit = Path(os.environ["XDG_STATE_HOME"]) / "benchhand" / "logs" / "audit"
    audit.parent.mkdir(parents=True)
    audit.symlink_to(folder, target_is_directory=True)
    before = snapshot(folder)

    result = _sent(_call(chain_for(ServerSession()), "project.open", {"folder": str(folder)}))

    assert [finding["code"] for finding in result["findings"]] == [
        "project.old_layout",
        "chain.audit.not_written",
    ]
    assert snapshot(folder) == before
