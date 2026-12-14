# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where a hook's deadline comes from, and the timer thread (spec 010, FR-019, FR-064; research R6; security
review S6). The behaviour of a connection under these deadlines is in ``tests/api/test_provider_host.py``."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest
from benchhand_core.providers import DeadlinePolicy, Deadlines, SettingsRefused
from deadline_support import load_policy


def policy(**overrides: int) -> DeadlinePolicy:
    return DeadlinePolicy(overrides=overrides)


# ---- FR-019: the first source that names the hook wins


def test_deadline_the_provider_and_method_override_wins_over_every_other_source() -> None:
    chosen = policy(**{"solver-casadi:solver/solve": 111, "solver/solve": 222})
    assert chosen.hook_seconds("solver-casadi", "solver", "solve", {"solver/solve": 333}) == 111.0


def test_deadline_the_method_override_wins_when_no_override_names_the_provider() -> None:
    chosen = policy(**{"other-provider:solver/solve": 111, "solver/solve": 222})
    assert chosen.hook_seconds("solver-casadi", "solver", "solve", {"solver/solve": 333}) == 222.0


def test_deadline_the_manifest_wins_when_no_override_names_the_hook() -> None:
    chosen = policy(**{"solver/sweep": 222, "kernel/build": 5})
    assert chosen.hook_seconds("solver-casadi", "solver", "solve", {"solver/solve": 333}) == 333.0


def test_deadline_the_class_default_applies_when_nothing_names_the_hook() -> None:
    chosen = policy(**{"kernel/build": 5})
    assert chosen.hook_seconds("solver-casadi", "solver", "solve", {"kernel/export": 9}) == 3600.0
    assert chosen.hook_seconds("kernel-local", "kernel", "export") == 300.0


@pytest.mark.parametrize(
    ("kind", "hook_id", "expected"),
    [
        ("solver", "solve", 3600.0),
        ("collision", "sweep", 3600.0),
        ("cad-app", "open", 3600.0),
        ("cad-app", "anything-else", 3600.0),
        ("solver", "mesh", 300.0),
        ("collision", "check", 300.0),
        ("kernel", "build", 300.0),
        ("renderer", "render", 300.0),
    ],
)
def test_deadline_the_class_of_a_hook_picks_the_long_or_the_short_default(
    kind: str, hook_id: str, expected: float
) -> None:
    assert DeadlinePolicy().hook_seconds("any-provider", kind, hook_id) == expected


def test_deadline_the_resolved_class_defaults_apply_to_their_own_class() -> None:
    chosen = DeadlinePolicy(hook_s=600, long_hook_s=7200)
    assert chosen.hook_seconds("p", "kernel", "build") == 600.0
    assert chosen.hook_seconds("p", "solver", "solve") == 7200.0


def test_deadline_the_initialize_timer_is_60_seconds() -> None:
    assert DeadlinePolicy().initialize_seconds() == 60.0
    assert DeadlinePolicy(initialize_s=120).initialize_seconds() == 120.0


# ---- FR-019: a value over its class ceiling is refused, from any source


@pytest.mark.parametrize(
    ("kind", "hook_id", "ceiling"),
    [("kernel", "build", 4800), ("solver", "solve", 57600), ("cad-app", "open", 57600)],
)
def test_deadline_a_manifest_value_over_its_class_ceiling_is_refused_and_one_at_it_is_kept(
    kind: str, hook_id: str, ceiling: int
) -> None:
    method = f"{kind}/{hook_id}"
    assert DeadlinePolicy().hook_seconds("p", kind, hook_id, {method: ceiling}) == float(ceiling)
    with pytest.raises(SettingsRefused) as refused:
        DeadlinePolicy().hook_seconds("p", kind, hook_id, {method: ceiling + 1})
    assert refused.value.code == "settings.limit_out_of_range"
    assert str(ceiling + 1) not in refused.value.message


def test_deadline_an_override_value_over_its_class_ceiling_is_refused_even_when_built_by_hand() -> None:
    with pytest.raises(SettingsRefused) as refused:
        policy(**{"kernel/build": 4801}).hook_seconds("p", "kernel", "build")
    assert refused.value.code == "settings.limit_out_of_range"


# ---- the files: precedence and refusal


def test_deadline_the_project_overrides_the_user_by_key_within_the_ceiling(tmp_path: Path) -> None:
    chosen = load_policy(
        tmp_path,
        user='[providers.timeouts]\n"solver/solve" = 100\n"collision/sweep" = 50\n',
        project='[providers.timeouts]\n"solver/solve" = 200\n',
    )
    assert (
        chosen.hook_seconds("p", "solver", "solve") == 200.0
    )  # the project's, though it is higher (ADR-0026)
    assert chosen.hook_seconds("p", "collision", "sweep") == 50.0  # only the user's names it


def test_deadline_the_class_defaults_come_from_the_resolved_limits(tmp_path: Path) -> None:
    chosen = load_policy(tmp_path, user="[providers]\nhook_timeout_s = 600\ninitialize_timeout_s = 90\n")
    assert chosen.hook_seconds("p", "kernel", "build") == 600.0
    assert chosen.hook_seconds("p", "solver", "solve") == 3600.0
    assert chosen.initialize_seconds() == 90.0


REFUSED = [
    pytest.param('[providers.timeouts]\n"solver/solve" = "soon"\n', "settings.invalid_value", id="quoted"),
    pytest.param('[providers.timeouts]\n"solver/solve" = 0\n', "settings.invalid_value", id="zero"),
    pytest.param('[providers.timeouts]\n"solver/solve" = 1.5\n', "settings.invalid_value", id="float"),
    pytest.param('[providers.timeouts]\n"Solver Solve" = 10\n', "settings.unknown_key", id="misspelt-key"),
    pytest.param('[providers.timeouts]\n"widget/solve" = 10\n', "settings.invalid_value", id="unknown-kind"),
    pytest.param('[providers.timeouts]\n"solver/solve" = 57601\n', "settings.limit_out_of_range", id="over"),
    pytest.param(
        '[providers.timeouts]\n"kernel/build" = 4801\n', "settings.limit_out_of_range", id="short-over"
    ),
    pytest.param(
        '[providers.timeouts]\n"p-1:kernel/build" = 99999\n', "settings.limit_out_of_range", id="named"
    ),
    pytest.param('providers = "no"\n', "settings.invalid_value", id="table"),
    pytest.param("[providers]\nhook_timeout_s = 99999\n", "settings.limit_out_of_range", id="class-default"),
    pytest.param(
        "[providers]\ninitialize_timeout_s = 99999\n", "settings.limit_out_of_range", id="initialize"
    ),
    pytest.param("[providers.timeouts\n", "settings.parse_error", id="unparsable"),
]


@pytest.mark.parametrize(("text", "code"), REFUSED)
def test_deadline_a_bad_user_setting_refuses_the_call_and_never_falls_back_to_the_class_default(
    tmp_path: Path, text: str, code: str
) -> None:
    chosen = load_policy(tmp_path, user=text)
    with pytest.raises(SettingsRefused) as refused:
        chosen.hook_seconds("p", "solver", "solve")
    assert code in {finding.code for finding in refused.value.findings}
    assert refused.value.code in {finding.code for finding in refused.value.findings}
    with pytest.raises(SettingsRefused):
        chosen.hook_seconds("p", "kernel", "build")  # a hook the bad key doesn't name is refused too
    with pytest.raises(SettingsRefused):
        chosen.initialize_seconds()


def test_deadline_a_bad_project_setting_refuses_the_call_and_names_the_project_file_not_the_value(
    tmp_path: Path,
) -> None:
    chosen = load_policy(tmp_path, project='[providers.timeouts]\n"kernel/build" = 777777\n')
    with pytest.raises(SettingsRefused) as refused:
        chosen.hook_seconds("p", "kernel", "build")
    [finding] = refused.value.findings
    assert (finding.code, finding.line, finding.path, finding.pointer) == (
        "settings.limit_out_of_range",
        1,
        "benchhand.toml",
        "/providers/timeouts",
    )
    assert finding.message == (
        "benchhand.toml line 1: providers.timeouts is out of range: a deadline must be 1 to 4800 seconds"
    )


def test_deadline_a_bad_override_on_one_hook_refuses_a_hook_the_good_keys_name(tmp_path: Path) -> None:
    chosen = load_policy(tmp_path, user='[providers.timeouts]\n"solver/solve" = 100\n"kernel/build" = "x"\n')
    with pytest.raises(SettingsRefused):
        chosen.hook_seconds("p", "solver", "solve")


# ---- S6: the timer thread


def test_deadlines_an_action_fires_once_after_its_seconds_on_a_thread_of_its_own() -> None:
    timers = Deadlines()
    fired: list[tuple[str, float]] = []
    done = threading.Event()
    started = time.monotonic()

    def action() -> None:
        fired.append((threading.current_thread().name, time.monotonic() - started))
        done.set()

    timers.schedule(0.3, action)
    assert done.wait(5.0)
    [(name, elapsed)] = fired
    assert name == "provider-deadline"
    assert 0.25 <= elapsed < 1.5
    timers.close()


def test_deadlines_an_action_that_blocks_holds_off_no_other_timer() -> None:
    timers = Deadlines()
    release = threading.Event()
    second = threading.Event()

    def blocks() -> None:  # as a write to a provider that stopped reading does
        release.wait(30.0)

    timers.schedule(0.05, blocks)
    timers.schedule(0.2, second.set)
    assert second.wait(3.0)
    release.set()
    timers.close()


def test_deadlines_timers_fire_in_the_order_of_their_due_times_and_a_cancelled_one_never_fires() -> None:
    timers = Deadlines()
    order: list[str] = []
    done = threading.Event()

    def late() -> None:
        order.append("late")
        done.set()

    timers.schedule(0.4, late)
    cancelled = timers.schedule(0.2, lambda: order.append("cancelled"))
    timers.schedule(0.1, lambda: order.append("early"))
    cancelled.cancel()
    assert done.wait(5.0)
    assert order == ["early", "late"]
    timers.close()


def test_deadlines_a_timer_scheduled_after_close_never_fires() -> None:
    timers = Deadlines()
    timers.close()
    fired = threading.Event()
    timers.schedule(0.0, fired.set)
    assert not fired.wait(0.3)


def test_deadlines_on_a_clock_of_the_callers_a_timer_fires_only_once_the_clock_passes_its_due_time() -> None:
    now = [50.0]
    timers = Deadlines(clock=lambda: now[0])
    fired = threading.Event()
    timers.schedule(10.0, fired.set)
    assert timers.now() == 50.0
    now[0] = 59.9
    timers.wake()
    assert not fired.wait(0.3)  # real time passes, the clock's doesn't
    now[0] = 60.0
    timers.wake()
    assert fired.wait(3.0)
    timers.close()
