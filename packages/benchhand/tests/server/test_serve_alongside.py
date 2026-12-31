# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand mcp --serve``'s start beside the server (``server/alongside.py``; bead bhn-bwoeb).

Each test drives :func:`~benchhand.server.alongside.alongside` over a stand-in edge, with the core's
``running.start_for`` or ``running.start`` replaced, so it reads what the server's bind does: where the start runs,
what a failing start does to the server, how often a binding starts one, and what the compare's calls are given.
The start is the one inside ``running.start_behind``, so its gate is the real one.
``packages/benchhand/tests/api/test_serve_tools.py`` runs the real ``benchhand mcp --serve``."""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from benchhand.server import alongside as alongside_module
from benchhand.server.alongside import alongside
from benchhand_contracts import Finding
from benchhand_core.middleware import CallContext, Surface
from benchhand_core.preview import running
from benchhand_core.preview.running import Started
from benchhand_core.record.finding import error


@pytest.fixture(autouse=True)
def _starts_end_with_their_test() -> Iterator[None]:
    """Each serve start runs on a thread of its own and logs after ``start_for`` returns, so a test can end
    before its start's thread has logged. Join every thread a test started before the next test runs, so no
    line of one test's start lands in the next test's ``caplog`` (bhn-ggivb; seen in merge group 52565948461)."""
    before = set(threading.enumerate())
    yield
    for thread in set(threading.enumerate()) - before:
        thread.join()


@dataclass
class _Binding:
    root: Path


@dataclass
class _Session:
    root: Path | None

    def binding(self) -> _Binding | None:
        return None if self.root is None else _Binding(self.root)


@dataclass
class _Runtime:
    def hosts(self, _root: Path) -> None:
        return None


@dataclass
class _Edge:
    """The edge's face ``alongside`` reads: the session's binding, the bound host's start and a call's context."""

    root: Path
    providers: Any = None
    runtime: _Runtime | None = field(default_factory=_Runtime)
    limits: Any = None
    bound_limits: Any = None
    """No binding snapshots, so no ignored value is logged."""
    session: _Session = field(init=False)
    roots: tuple[Path, ...] = (Path("/providers/external"),)

    def __post_init__(self) -> None:
        self.session = _Session(self.root)

    def start_bound_host(self) -> None:
        return None

    def context(self, surface: Surface) -> CallContext:
        return CallContext(
            project_root=None, session_id="s", call_id="c", benchhand_version="0.3.0", surface=surface
        )

    def provider_roots_of(self, root: Path | None) -> tuple[Path, ...]:
        return self.roots if root == self.root else ()


class _Starts:
    """The project's start inside ``running.start_behind``, as the test answers it: each call's root, in order, and
    a way to wait for one."""

    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.calls: list[Path] = []
        self.done = threading.Semaphore(0)

    def __call__(self, root: Path, *_args: Any) -> Any:
        self.calls.append(root)
        try:
            if isinstance(self.answer, BaseException):
                raise self.answer
            return self.answer(root) if callable(self.answer) else self.answer
        finally:
            self.done.release()


def test_the_serve_starts_on_a_thread_of_its_own_so_a_slow_start_holds_no_bind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The start holds until the test lets it go, after the bind returned: a bind that waited for it would never
    return, and pytest-timeout would end the test."""
    entered, release = threading.Event(), threading.Event()

    def held(root: Path) -> Started:
        entered.set()
        release.wait()
        return Started(f"http://127.0.0.1/{root.name}", started=True)

    starts = _Starts(held)
    monkeypatch.setattr(running, "_held_start", starts)  # noqa: SLF001 - the start behind the gate
    alongside(_Edge(tmp_path), serve=True)()  # type: ignore[arg-type]
    entered.wait()
    release.set()
    starts.done.acquire()

    assert starts.calls == [tmp_path]


def test_a_start_that_raises_is_logged_and_the_next_bind_tries_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    starts = _Starts(RuntimeError("the journal reads as nothing a poller expects"))
    monkeypatch.setattr(running, "_held_start", starts)  # noqa: SLF001 - the start behind the gate
    bound = alongside(_Edge(tmp_path), serve=True)  # type: ignore[arg-type]
    with caplog.at_level(logging.WARNING, logger="benchhand.server"):
        bound()
        starts.done.acquire()
        _logged(caplog, 1)
        bound()
        starts.done.acquire()
        _logged(caplog, 2)

    assert starts.calls == [tmp_path, tmp_path]
    assert [record.getMessage() for record in caplog.records] == [
        "benchhand serve didn't start: RuntimeError"
    ] * 2


def _logged(caplog: pytest.LogCaptureFixture, many: int) -> None:
    """Wait until the start's thread logged ``many`` lines: it logs after start_for returns."""
    while len(caplog.records) < many:
        threading.Event().wait(0.01)


def test_a_binding_starts_its_serve_once_so_a_serve_stop_stays_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``tools/list`` from a client with no roots runs the bind again at each request; after the first start, none
    starts the serve again, so one that ``serve.stop`` ended isn't brought back."""
    starts = _Starts(Started("http://127.0.0.1:1/", started=True))
    monkeypatch.setattr(running, "_held_start", starts)  # noqa: SLF001 - the start behind the gate
    bound = alongside(_Edge(tmp_path), serve=True)  # type: ignore[arg-type]
    bound()
    starts.done.acquire()
    for _ in range(3):
        bound()

    assert starts.calls == [tmp_path]


def test_a_start_refused_before_the_open_is_tried_again_at_the_next_bind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    refused: Finding = error("project.not_opened", ".", "the project isn't opened yet")
    answers = iter([refused, Started("http://127.0.0.1:1/", started=True)])
    starts = _Starts(lambda _root: next(answers))
    monkeypatch.setattr(running, "_held_start", starts)  # noqa: SLF001 - the start behind the gate
    bound = alongside(_Edge(tmp_path), serve=True)  # type: ignore[arg-type]
    with caplog.at_level(logging.WARNING, logger="benchhand.server"):
        bound()
        starts.done.acquire()
        _logged(caplog, 1)  # the refusal is logged once the next bind may try again
    bound()
    starts.done.acquire()
    bound()

    assert starts.calls == [tmp_path, tmp_path]


def test_the_late_bound_compare_gets_the_bound_project_s_provider_roots(tmp_path: Path) -> None:
    """A session bound after start has no host of the start; its compare's calls carry the bound host's provider
    roots, as the server's own calls do, so a provider installed outside the other roots reads its manifest."""
    edge = _Edge(tmp_path)
    kernel = alongside_module._kernel(edge, tmp_path)  # type: ignore[arg-type]  # noqa: SLF001
    assert kernel is not None
    context = kernel.call().context

    assert (context.project_root, context.provider_roots) == (tmp_path, edge.roots)
