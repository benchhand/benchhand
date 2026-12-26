# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``SessionHosts`` starts the warm-up of each host it makes, on a thread of its own, once (bead bhn-qmn20). The host
and its warm-up are stand-ins here: what is under test is when the warm-up starts and that nothing waits for it. The
build that reuses parts because of it is ``api/test_server_warm_bound.py``."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import cast

from benchhand.server.jobs_port import SessionHosts
from benchhand_core.middleware import LimitsRefused
from benchhand_core.providers import ProviderHost

WAIT_S = 30.0


class _Host:
    """Stands in for a ``ProviderHost``: ``SessionHosts`` only holds it."""

    def close(self) -> None:
        pass


def _hosts(made: list[Path]) -> SessionHosts:
    def make(root: Path) -> ProviderHost:
        made.append(root)
        return cast("ProviderHost", _Host())

    return SessionHosts(make)


def test_the_host_made_for_a_project_starts_its_warm_up_off_the_asking_thread_and_never_waits_for_it() -> (
    None
):
    made: list[Path] = []
    hosts = _hosts(made)
    started, release = threading.Event(), threading.Event()
    seen: list[tuple[ProviderHost, Path, str]] = []

    def warm(host: ProviderHost, root: Path) -> None:
        seen.append((host, root, threading.current_thread().name))
        started.set()
        release.wait(WAIT_S)  # a warm-up that runs on: the ask below must not wait for it

    hosts.warm = warm
    try:
        host = hosts(Path("/project"))
        assert started.wait(WAIT_S)
        assert hosts(Path("/project")) is host
    finally:
        release.set()

    assert made == [Path("/project")]
    assert seen == [(host, Path("/project"), "benchhand-warm-up")]
    assert threading.current_thread().name != "benchhand-warm-up"


def test_a_host_asked_for_again_is_warmed_once_and_each_project_has_its_own() -> None:
    hosts = _hosts([])
    warmed: list[Path] = []
    done = threading.Event()

    def warm(_host: ProviderHost, root: Path) -> None:
        warmed.append(root)
        if len(warmed) == 2:
            done.set()

    hosts.warm = warm
    for root in (Path("/a"), Path("/a"), Path("/b"), Path("/a")):
        hosts(root)

    assert done.wait(WAIT_S)
    assert sorted(warmed) == [Path("/a"), Path("/b")]


def test_a_project_whose_settings_cant_be_known_makes_no_host_and_warms_nothing_until_the_next_ask() -> None:
    refused = [True]
    warmed: list[Path] = []
    done = threading.Event()

    def make(_root: Path) -> ProviderHost:
        if refused[0]:
            raise LimitsRefused(())
        return cast("ProviderHost", _Host())

    def warm(_host: ProviderHost, root: Path) -> None:
        warmed.append(root)
        done.set()

    hosts = SessionHosts(make)
    hosts.warm = warm
    assert hosts(Path("/p")) is None
    assert warmed == []
    refused[0] = False
    assert hosts(Path("/p")) is not None

    assert done.wait(WAIT_S)
    assert warmed == [Path("/p")]


def test_make_at_bind_makes_the_host_and_never_raises_for_a_host_that_fails_to_make() -> None:
    made: list[Path] = []
    hosts = _hosts(made)
    hosts.make_at_bind(Path("/p"))
    assert made == [Path("/p")]

    def broken(_root: Path) -> ProviderHost:
        raise OSError("no")

    SessionHosts(broken).make_at_bind(Path("/p"))
