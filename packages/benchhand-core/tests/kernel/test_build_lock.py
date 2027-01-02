# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The environment lock a build writes, ``env/lock.txt`` (design-v8.7 §2 Required outputs, §9; M4.3a, bead
bhn-ne7t2).

The builds are the saved lamp-fdm built through ``build_version`` on the in-process kernel of
``kernel/test_build_process.py``, with the preflight accessor of ``kernel/test_build_reuse.py``, which keys reuse. The
kernel keeps a launch record as the host's kernel port does (:class:`Launching`): each provider it was sent a request
for, with the environment a table gives it, as the host would have launched its process in. The parts build on
``kernel-cadquery`` and the joint sweep runs on ``kernel-build123d``, so those are the two environments the lock
holds. Each test reads back what the build wrote into the job directory. The lock of a build through the real
provider host, whose environment the builder made from a lock with a placeholder pin, is
``api/test_build_lock_host.py``."""

from __future__ import annotations

import dataclasses
import hashlib
import json
from collections.abc import Mapping
from concurrent.futures import Future
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_contracts.models.provider.protocol_schema import (
    KernelBuildAssembleInput,
    KernelBuildPartsInput,
    KernelJointSweepInput,
    KernelName,
)
from benchhand_core.kernel import build_documents, build_job
from benchhand_core.kernel.assemble_stage import KernelAssembly
from benchhand_core.kernel.build_job import BuildCall, BuildDone, KernelParts, build_version
from benchhand_core.kernel.process_stage import Processes
from benchhand_core.kernel.sweep_stage import KernelSweep, sweep_of
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers import Preflight
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.providers.connection_waiters import HookRequest, _timeout_of, _Waiter
from benchhand_core.providers.environments.key import (
    EnvironmentKey,
    IndexSource,
    LaunchedEnvironment,
    ResolvedDistribution,
)
from benchhand_core.record.finding import Finding, error
from benchhand_core.report import JSON_PATH, PDF_PATH
from project.save_support import World, saved, world

from kernel.test_build_process import ProcessFake
from kernel.test_build_reuse import BUILD123D, CADQUERY, KEYS, LINUX, Accessor, _mounted

NO_SOURCE = IndexSource("")
RESOLVED = (
    ResolvedDistribution("ocp", "7.8.1.1", ("cc",), NO_SOURCE),
    ResolvedDistribution(
        "build123d",
        "0.9.1",
        ("bb", "aa"),
        NO_SOURCE,
        marker='python_version >= "3.10"',
        extras=("shapely", "ocp"),
    ),
)
"""A resolved set in the wrong order, with a marker, extras and two wheels: the lock sorts all of it."""
HEADER = (
    "# benchhand env/lock.txt: the locked requirements of each provider environment this build ran in\n"
    "# One section for each provider, by name. Each requirement is in uv export's form with its source left out:\n"
    "# a redacted inventory of what ran, not a lock to install from.\n"
)
LOCK = "env/lock.txt"


def launched(key: str, resolved: tuple[ResolvedDistribution, ...] = RESOLVED) -> LaunchedEnvironment:
    return LaunchedEnvironment(EnvironmentKey(key), resolved, LINUX)


LAUNCHED = {name: launched(key) for name, key in KEYS.items()}


def _section(name: str, key: str) -> str:
    return (
        f"\n# provider: {name}\n# environment-key: {key}\n# interpreter: 3.12.7\n# platform: linux-x86_64\n"
        'build123d[ocp,shapely]==0.9.1 ; python_version >= "3.10" \\\n'
        "    --hash=sha256:aa \\\n    --hash=sha256:bb\n"
        "ocp==7.8.1.1 \\\n    --hash=sha256:cc\n"
    )


EXPECTED = HEADER + _section("kernel-build123d", BUILD123D) + _section("kernel-cadquery", CADQUERY)


@dataclass
class Launching(ProcessFake):
    """:class:`ProcessFake` with a launch record, as the host's kernel port keeps one: each provider it was sent a
    request for, with the environment ``environments`` gives it, None for one it gives none, as a ``system``
    provider's process has. ``unrecorded`` names providers it keeps out of the record, as a port that dispatched
    nothing to them does; ``unswept`` keeps the sweep's request alone out of it, as a port that dispatched no sweep
    does."""

    environments: Mapping[str, LaunchedEnvironment | None] = field(default_factory=lambda: dict(LAUNCHED))
    unrecorded: frozenset[str] = frozenset()
    unswept: bool = False
    dispatched: list[str] = field(default_factory=list)

    def launched(self) -> dict[str, tuple[LaunchedEnvironment | None, ...]]:
        return {name: (self.environments.get(name),) for name in self.dispatched}

    def _dispatch(self, name: str) -> None:
        if name not in self.unrecorded and name not in self.dispatched:
            self.dispatched.append(name)

    def build_parts(self, kernel: KernelName, out_dir: Path, stage: KernelBuildPartsInput) -> KernelParts:
        self._dispatch(f"kernel-{kernel.value}")
        return super().build_parts(kernel, out_dir, stage)

    def build_assemble(
        self, kernel: KernelName, out_dir: Path, stage: KernelBuildAssembleInput
    ) -> KernelAssembly:
        self._dispatch(f"kernel-{kernel.value}")
        return super().build_assemble(kernel, out_dir, stage)

    def sweep(self, out_dir: Path, request: KernelJointSweepInput) -> KernelSweep:
        if not self.unswept:
            self._dispatch("kernel-build123d")
        return super().sweep(out_dir, request)

    def request(self, name: str, out_dir: Path, stage: Any, hook: str = "kernel/build") -> HookOutcome:
        self._dispatch(name)
        return super().request(name, out_dir, stage, hook)


@dataclass
class Switching(Accessor):
    """:class:`Accessor` whose answer for ``kernel-cadquery`` is its key the first time it is asked and ``later`` after
    that, as a host whose environment changed during the build would answer a second lookup."""

    later: str = "e" * 64
    asked: list[str] = field(default_factory=list)

    def preflight(self, name: str) -> Preflight:
        self.asked.append(name)
        if name == "kernel-cadquery" and self.asked.count(name) > 1:
            return dataclasses.replace(super().preflight(name), key=EnvironmentKey(self.later))
        return super().preflight(name)


@pytest.fixture
def lamp(tmp_path: Path) -> tuple[World, str, pygit2.Oid]:
    """A project of its own for each test: a build reuses the parts an earlier build of the same project stored, and
    a reused part isn't run, so its print files aren't written."""
    found = world(tmp_path, lamp=True)
    version = saved(found.save("the lamp"))
    return found, version.version, version.version_commit


def _build(
    project: World,
    version: str,
    keys: Accessor | None = None,
    kernel: ProcessFake | None = None,
    parts: list[str] | None = None,
) -> BuildDone:
    kernel = Launching() if kernel is None else kernel
    call = BuildCall(version, new_ulid(), parts, processes=Processes(ProcessRegistry.of(FdmPlugin()), kernel))
    done = build_version(project.open(), kernel, call, Accessor() if keys is None else keys)
    assert isinstance(done, BuildDone), done
    return done


def _json(path: Path) -> Any:
    return json.loads(path.read_bytes())


def _present(done: BuildDone) -> dict[str, Any]:
    checks = _json(done.job.folder / "checks.json")["checks"]
    return next(each for each in checks if each["check"] == "outputs_present")


def _unlocked(done: BuildDone) -> list[str]:
    return [each.message for each in done.findings if each.code == "build.environment_unlocked"]


def _withheld(done: BuildDone) -> str:
    """The one ``build.environment_unlocked`` message of a build whose lock is withheld and missing."""
    assert not (done.job.folder / LOCK).exists()
    present = _present(done)
    assert (present["status"], present["reason"]) == ("fail", "output.missing")
    assert LOCK in present["report"]["missing"]
    (message,) = _unlocked(done)
    return message


def _receipt_rows(done: BuildDone) -> list[dict[str, Any]]:
    return _json(done.job.folder / "receipt.json")["parts"]


def _swept(done: BuildDone) -> dict[str, tuple[str, str | None]]:
    """The status and reason of each side of the lamp's revolute joint, ``checks.json``'s ``joint_sweep``."""
    checks = _json(done.job.folder / "checks.json")["checks"]
    found = {each["subject"]: each for each in checks if each["check"] == "joint_sweep"}
    return {side: (found[side]["status"], found[side].get("reason")) for side in ("j-003/low", "j-003/high")}


def _refused_sweep() -> Launching:
    """A kernel whose sweep is refused before any process ran, as with no runnable provider: it dispatches none."""
    refused = error("provider.unselected", "kernel-build123d", "kernel-build123d isn't runnable")
    return Launching(swept=lambda _request: KernelSweep("kernel-build123d", finding=refused), unswept=True)


def test_a_build_publishes_the_lock_of_each_environment_it_ran_in_and_outputs_present_passes(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """The lock holds one section for each provider a request was dispatched to, sorted by name and, within one, by
    distribution, each with the environment key its process was launched in, its interpreter and platform and every
    wheel hash. The receipt lists it with its sha256 and size, produced by the core, and ``outputs_present`` passes
    with nothing missing."""
    project, version, _ = lamp

    done = _build(project, version)

    data = (done.job.folder / LOCK).read_bytes()
    assert data.decode() == EXPECTED
    present = _present(done)
    assert present["status"] == "pass"
    assert LOCK in {row["role"] for row in present["report"]["outputs"]}
    listed = {row["role"]: row for row in _json(done.job.folder / "receipt.json")["outputs"]}[LOCK]
    assert (listed["sha256"], listed["size"], listed["producer"]) == (
        hashlib.sha256(data).hexdigest(),
        len(data),
        "benchhand",
    )


def test_the_bytes_are_the_same_for_two_builds_of_one_version_and_the_second_reuses_every_part(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """The lock is written in every build, not kept in the part cache: the second build reuses each part from the
    first's entries, bound to the key its kernel was launched in again, and still writes the same bytes."""
    project, version, _ = lamp
    first = _build(project, version)

    second = _build(project, version)

    assert {row["source"] for row in _receipt_rows(second)} == {"reused"}
    assert (second.job.folder / LOCK).read_bytes() == EXPECTED.encode()
    assert (first.job.folder / LOCK).read_bytes() == EXPECTED.encode()


@pytest.mark.parametrize(
    ("changed", "expected_section"),
    [
        pytest.param(
            {**LAUNCHED, "kernel-cadquery": launched("d" * 64)},
            _section("kernel-cadquery", "d" * 64),
            id="a new environment key",
        ),
        pytest.param(
            {
                **LAUNCHED,
                "kernel-cadquery": launched(
                    CADQUERY, (*RESOLVED, ResolvedDistribution("zlib-ng", "1.0.0", ("ee",), NO_SOURCE))
                ),
            },
            "zlib-ng==1.0.0 \\\n    --hash=sha256:ee\n",
            id="a new distribution",
        ),
    ],
)
def test_a_changed_provider_environment_changes_the_bytes(
    lamp: tuple[World, str, pygit2.Oid],
    changed: Mapping[str, LaunchedEnvironment],
    expected_section: str,
) -> None:
    """A provider launched in an environment whose key or resolved set changed gives other bytes, and the text of
    the other is what it was launched in."""
    project, version, _ = lamp

    done = _build(project, version, kernel=Launching(environments=changed))

    text = (done.job.folder / LOCK).read_text()
    assert text != EXPECTED
    assert expected_section in text
    assert _present(done)["status"] == "pass"


def test_a_reused_part_s_lock_is_the_key_bound_to_it_never_a_later_lookup(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """PR #1300 review: the cache is primed under key A, and in the second build the host would answer A for reuse
    and B for any later lookup. The lock names A, the key each reused receipt row's ``key_document.runtime_key``
    binds and the kernel was launched in, and never B."""
    project, version, _ = lamp
    _build(project, version)
    keys = Switching()

    second = _build(project, version, keys)

    rows = _receipt_rows(second)
    assert {(row["source"], row["key_document"]["runtime_key"]) for row in rows} == {("reused", CADQUERY)}
    text = (second.job.folder / LOCK).read_text()
    assert f"# provider: kernel-cadquery\n# environment-key: {CADQUERY}\n" in text
    assert keys.later not in text
    assert keys.asked.count("kernel-cadquery") == 1  # the reuse's one lookup, none at the finish


def test_a_kernel_launched_in_another_environment_than_its_reused_parts_are_bound_to_has_no_lock(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """The reused parts are bound to key A, and the assembly ran on a process launched under key B: the two can't
    be reconciled, so the lock is withheld and the error names both keys."""
    project, version, _ = lamp
    _build(project, version)
    moved = Launching(environments={**LAUNCHED, "kernel-cadquery": launched("d" * 64)})

    second = _build(project, version, kernel=moved)

    message = _withheld(second)
    assert f"kernel-cadquery: its reused results are bound to the environment key {CADQUERY}" in message
    assert "d" * 64 in message


def test_a_provider_of_reused_parts_alone_is_locked_from_the_answer_its_key_was_computed_from(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """A build of one part that reuses it dispatches nothing: its kernel's section, and that of the print exporter
    its reused print files came from, are the environments their keys were computed from before any stage was
    sent, as the accessor gave them, their pinned wheel alone when it gave no resolved set, and a later answer of
    the accessor changes nothing."""
    project, version, _ = lamp
    _build(project, version, parts=["LMP-0001"])
    kernel = Launching()

    second = _build(project, version, Switching(), kernel, parts=["LMP-0001"])

    assert kernel.dispatched == []
    assert [row["source"] for row in _receipt_rows(second)] == ["reused"]
    assert (second.job.folder / LOCK).read_text() == HEADER + "".join(
        f"\n# provider: {name}\n# environment-key: {key}\n# interpreter: 3.12.7\n# platform: {LINUX[1]}\n"
        f"benchhand-kernel==0.3.0 \\\n    --hash=sha256:{'1' * 64}\n"
        for name, key in (("kernel-build123d", BUILD123D), ("kernel-cadquery", CADQUERY))
    )


def _timed_out(_request: KernelJointSweepInput) -> KernelSweep:
    waiter = _Waiter(
        HookRequest("kernel", "inspect", {}), Future(), None, None, "kernel-build123d:kernel/inspect", 300.0
    )
    return sweep_of("kernel-build123d", _timeout_of(waiter))


def test_a_part_built_in_another_environment_than_its_preflight_key_is_bound_and_stored_under_no_key(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """PR #1300 review (P0): the accessor answers key A, and the kernel's process is launched under B. A receipt
    row or a part-cache entry under A would credit geometry built under B to A, and a later build would reuse it
    and lock A: each part is stored and bound under no key, with ``cache.store_failed``, the lock names B, and the
    next build of one part builds it again."""
    project, version, _ = lamp
    moved = Launching(environments={**LAUNCHED, "kernel-cadquery": launched("d" * 64)})

    cold = _build(project, version, kernel=moved)
    again = _build(project, version, kernel=Launching(), parts=["LMP-0001"])

    assert all("key" not in row and "key_document" not in row for row in _receipt_rows(cold))
    assert {each.subject for each in cold.findings if each.code == "cache.store_failed"} >= {"LMP-0001"}
    assert (
        f"# provider: kernel-cadquery\n# environment-key: {'d' * 64}\n"
        in (cold.job.folder / LOCK).read_text()
    )
    assert [row["source"] for row in _receipt_rows(again)] == ["built"]


@pytest.mark.parametrize("recorded", [True, False], ids=["in-the-launch-record", "outside-it"])
def test_a_sweep_that_passed_its_deadline_still_ran_and_without_its_environment_there_is_no_lock(
    lamp: tuple[World, str, pygit2.Oid], recorded: bool
) -> None:
    """PR #1300 review: the sweep was dispatched and timed out, and no environment of ``kernel-build123d`` is known,
    whether the launch record names its process with none or the record misses it and only the timeout shows it
    ran: a lock of the cadquery environment alone would credit the build with a record it doesn't hold."""
    project, version, _ = lamp
    kernel = Launching(
        swept=_timed_out,
        environments={"kernel-cadquery": LAUNCHED["kernel-cadquery"]},
        unrecorded=frozenset() if recorded else frozenset({"kernel-build123d"}),
    )

    done = _build(project, version, Accessor({"kernel-cadquery": CADQUERY}), kernel)

    message = _withheld(done)
    assert "kernel-build123d: " in message
    assert "kernel-cadquery" not in message


def test_a_sweep_provider_that_never_started_isn_t_recorded_and_the_lock_holds_the_rest(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """A sweep refused before any process ran, as with no runnable provider, dispatched nothing: with no process
    plugin, so no print file is exported, the lock holds kernel-cadquery's environment alone, and the sweep's sides
    read ``sweep.not_run``."""
    project, version, _ = lamp
    kernel = _refused_sweep()

    done = build_version(project.open(), kernel, BuildCall(version, new_ulid(), None), Accessor())

    assert isinstance(done, BuildDone), done
    assert kernel.dispatched == ["kernel-cadquery"]
    assert (done.job.folder / LOCK).read_text() == HEADER + _section("kernel-cadquery", CADQUERY)
    assert LOCK not in _present(done)["report"]["missing"]  # print/hints.json is, with no plugin to write it
    assert _swept(done) == dict.fromkeys(("j-003/low", "j-003/high"), ("unknown", "sweep.not_run"))


def test_a_sweep_provider_that_never_started_leaves_the_lock_of_a_fresh_export_whole(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """With the FDM plugin and an empty cache, a sweep refused before any process ran still leaves the lock the
    environments that ran: kernel-build123d's for the print files it exported (M3.20) and kernel-cadquery's, and
    ``outputs_present`` passes, while the sweep's sides read ``sweep.not_run``."""
    project, version, _ = lamp

    done = _build(project, version, kernel=_refused_sweep())

    assert (done.job.folder / LOCK).read_text() == EXPECTED
    assert _present(done)["status"] == "pass"
    assert _swept(done) == dict.fromkeys(("j-003/low", "j-003/high"), ("unknown", "sweep.not_run"))


def _printed_rows(done: BuildDone) -> set[tuple[str, str]]:
    """The source and the print exporter's key of each receipt row whose key document holds an exporter."""
    return {
        (row["source"], row["key_document"]["exporter"]["key"])
        for row in _receipt_rows(done)
        if "exporter" in row.get("key_document", {})
    }


def test_reused_print_files_bind_their_exporter_s_key_and_a_sweep_launched_under_another_has_no_lock(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """PR #1358 review (P0): the cache is primed with print files exported by kernel-build123d under key A. The
    second build reuses them, exports nothing, and runs the sweep on kernel-build123d launched under B: a lock
    naming B would credit A's print files to B. The reused rows still name A, and the lock is withheld with
    ``build.environment_unlocked`` naming both keys."""
    project, version, _ = lamp
    _build(project, version)
    moved = Launching(environments={**LAUNCHED, "kernel-build123d": launched("d" * 64)})

    second = _build(project, version, kernel=moved)

    assert [hook for *_, hook in moved.requests if hook == "kernel/export"] == []
    assert "kernel-build123d" in moved.dispatched
    assert _printed_rows(second) == {("reused", BUILD123D)}
    message = _withheld(second)
    assert f"kernel-build123d: its reused results are bound to the environment key {BUILD123D}" in message
    assert "d" * 64 in message


def test_reused_print_files_with_no_launch_of_their_exporter_lock_the_key_they_are_bound_to(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """PR #1358 review (P0): the second build reuses print files exported under key A, exports nothing, and its
    sweep is refused before any process ran, so kernel-build123d is never launched. The lock still names A, from
    the answer the exporter's key was computed from, never leaving out the provider that made the files."""
    project, version, _ = lamp
    _build(project, version)
    kernel = _refused_sweep()

    second = _build(project, version, kernel=kernel)

    assert "kernel-build123d" not in kernel.dispatched
    assert _printed_rows(second) == {("reused", BUILD123D)}
    text = (second.job.folder / LOCK).read_text()
    assert f"# provider: kernel-build123d\n# environment-key: {BUILD123D}\n" in text
    assert _present(second)["status"] == "pass"


def test_a_provider_launched_in_no_environment_the_host_built_leaves_the_lock_unpublished_and_says_which(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """The sweep's process ran in no environment the host built, as a ``system`` provider's does: nothing is
    published, the role is missing and the error names that provider alone."""
    project, version, _ = lamp
    kernel = Launching(environments={**LAUNCHED, "kernel-build123d": None})

    done = _build(project, version, kernel=kernel)

    message = _withheld(done)
    assert [each.path for each in done.findings if each.code == "build.environment_unlocked"] == [LOCK]
    assert "kernel-build123d: the host launched its process in no environment it built" in message
    assert "kernel-cadquery" not in message


def test_a_file_at_the_lock_s_role_that_this_build_didn_t_publish_counts_for_nothing(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """A file there first stays as it is, is refused with ``build.path_refused``, and the role is missing and unlisted."""
    project, version, _ = lamp
    foreign = b"bytes no build of this job published\n"

    class Planting(Launching):
        def build_parts(self, kernel: KernelName, out_dir: Path, stage: KernelBuildPartsInput) -> KernelParts:
            reply = super().build_parts(kernel, out_dir, stage)
            role = out_dir.parents[1] / "env" / "lock.txt"
            role.parent.mkdir(parents=True, exist_ok=True)
            role.write_bytes(foreign)
            return reply

    done = _build(project, version, kernel=Planting())

    assert (done.job.folder / LOCK).read_bytes() == foreign
    assert [each.code for each in done.findings if each.path == LOCK][0] == "build.path_refused"
    assert LOCK in _present(done)["report"]["missing"]
    assert LOCK not in {row["role"] for row in _json(done.job.folder / "receipt.json")["outputs"]}


def test_a_build_whose_kernel_keeps_no_launch_record_publishes_no_lock(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """With no launch record, as with no provider host, no environment is known: the role is missing and nothing is
    written, whatever the accessor would answer."""
    project, version, _ = lamp

    done = _build(project, version, kernel=ProcessFake())

    assert not (done.job.folder / LOCK).exists()
    assert LOCK in _present(done)["report"]["missing"]
    assert _unlocked(done) == []


def test_the_lock_names_the_providers_that_ran_and_no_other(lamp: tuple[World, str, pygit2.Oid]) -> None:
    """Only the providers a request of the build went to: the lamp's parts and joint sweep, no solver and no FreeCAD
    document, whatever environments are known of them."""
    project, version, _ = lamp
    known = {**LAUNCHED, "solver-calculix": launched("5" * 64), "freecad": launched("6" * 64)}

    done = _build(project, version, kernel=Launching(environments=known))

    text = (done.job.folder / LOCK).read_text()
    assert [line for line in text.splitlines() if line.startswith("# provider: ")] == [
        "# provider: kernel-build123d",
        "# provider: kernel-cadquery",
    ]


def _unlink_fresh_glb(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove a fresh part's GLB, which no plan names, just after the build publishes ``checks.json``."""
    publish = build_job.publish_in_job

    def then_remove(job: Any, relative: str, data: bytes) -> Any:
        published = publish(job, relative, data)
        if relative == build_job.CHECKS_FILE:
            (glb,) = (job.folder / "kernel").rglob("parts/LMP-0004/part.glb")
            glb.unlink()
        return published

    monkeypatch.setattr(build_job, "publish_in_job", then_remove)


def test_a_lost_glb_and_a_pdf_that_cant_be_put_again_leave_outputs_present_failing_and_naming_the_pdf(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1489 delta review, P0: a fresh part's GLB is removed after ``checks.json``, which withdraws the results
    judged from it, so the report is rendered again, but its PDF can't be put. The first PDF was retired, so
    ``outputs_present`` can't go on saying every planned output is present with that PDF's digest: it fails with
    ``output.missing`` naming the PDF, in ``checks.json``."""
    project, version, _ = lamp
    publish_file = build_documents.publish_in_job
    jobs: list[Any] = []
    put: list[str] = []

    def refusing(job: Any, relative: str, data: bytes) -> Any:  # the first PDF is put, the second refused
        jobs.append(job)
        if relative == PDF_PATH and relative in put:
            return error("build.path_refused", relative, f"{relative} can't be put")
        put.append(relative)
        return publish_file(job, relative, data)

    monkeypatch.setattr(build_documents, "publish_in_job", refusing)
    _unlink_fresh_glb(monkeypatch)
    kernel = Launching()
    call = BuildCall(version, new_ulid(), None, processes=Processes(ProcessRegistry.of(FdmPlugin()), kernel))

    done = build_version(project.open(), kernel, call, Accessor())

    assert isinstance(done, Finding)
    assert (done.code, done.path) == ("build.path_refused", PDF_PATH)
    folder = jobs[0].folder
    present = _present_of(folder)
    assert (present["status"], present["reason"]) == ("fail", "output.missing")
    assert PDF_PATH in present["report"]["missing"]
    assert not (folder / PDF_PATH).exists()
    assert not (folder / "receipt.json").exists()


def test_a_report_put_again_after_a_late_loss_is_credited_with_its_new_digests(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1489 delta review, P0: every file put again keeps its credit in ``outputs_present``, with the digest of
    the bytes now on disk, not the first render's."""
    project, version, _ = lamp
    _unlink_fresh_glb(monkeypatch)

    done = _build(project, version)

    assert not (done.job.folder / "receipt.json").exists()
    present = _present(done)
    assert present["status"] == "pass"
    held = {row["role"]: row["sha256"] for row in present["report"]["outputs"]}
    on_disk = {role: hashlib.sha256((done.job.folder / role).read_bytes()).hexdigest() for role in held}
    assert JSON_PATH in held
    assert held == on_disk


def _present_of(folder: Path) -> dict[str, Any]:
    checks = _json(folder / "checks.json")["checks"]
    return next(each for each in checks if each["check"] == "outputs_present")


REPLACED = b"another writer's report, not this build's\n"


def test_a_report_another_writer_put_is_never_removed_when_a_receiptless_build_withdraws_its_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1903 review r1 (P1): the report's PDF can't be put, so the build is due no receipt. Just after
    ``checks.json``, the product GLB and one of a part's print files are removed and ``report/report.json`` is
    replaced with another writer's bytes. Every loss goes in one map: the mount measured over the lost scene is
    withdrawn, ``outputs_present`` lists the GLB missing, and the report rendered again is put around the replaced
    file, which stays as that writer left it. The old code kept the assembly's loss apart, so ``outputs_present``
    never counted the GLB, and it removed the replaced file to put its own."""
    project, version = _mounted(tmp_path)
    put = build_documents.publish_in_job

    def refusing(job: Any, relative: str, data: bytes) -> Any:
        if relative == PDF_PATH:
            return error("build.path_refused", relative, f"{relative} can't be put")
        return put(job, relative, data)

    publish = build_job.publish_in_job

    def then_damage(job: Any, relative: str, data: bytes) -> Any:
        published = publish(job, relative, data)
        if relative == build_job.CHECKS_FILE:
            (job.folder / "viewer" / "product.glb").unlink()
            min((job.folder / "print").glob("*.3mf")).unlink()
            (job.folder / JSON_PATH).write_bytes(REPLACED)
        return published

    monkeypatch.setattr(build_documents, "publish_in_job", refusing)
    monkeypatch.setattr(build_job, "publish_in_job", then_damage)

    done = _build(project, version, kernel=Launching())

    folder = done.job.folder
    assert not (folder / "receipt.json").exists()
    assert (folder / JSON_PATH).read_bytes() == REPLACED
    checks = _json(folder / "checks.json")["checks"]
    mounts = [(each["status"], each.get("reason")) for each in checks if each["check"] == "mount"]
    assert mounts == [("unknown", "build.output_changed")]
    assert [(each.status.value, each.reason) for each in done.checks if each.check == "mount"] == mounts
    present = _present_of(folder)
    assert (present["status"], present["reason"]) == ("fail", "output.missing")
    assert "viewer/product.glb" in present["report"]["missing"]


def test_a_report_another_writer_puts_just_before_its_retirement_stays_as_that_writer_left_it(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-tt5n3: a fresh part's GLB is lost after ``checks.json``, so the report is retired and put again.
    Another writer replaces ``report/report.json`` after the build judged it its own and before it is retired. The
    retirement judges the file it moved, not the one it looked at, so that writer's file keeps its bytes and inode
    and goes in the loss map, and the rest of the report is put again. The old code removed it."""
    project, version, _ = lamp
    _unlink_fresh_glb(monkeypatch)
    retire = build_job.retire_documents
    placed: list[int] = []

    def replaced_first(job: Any, *args: Any) -> Any:
        report = job.folder / JSON_PATH
        report.unlink()
        report.write_bytes(REPLACED)
        placed.append(report.stat().st_ino)
        return retire(job, *args)

    monkeypatch.setattr(build_job, "retire_documents", replaced_first)

    done = _build(project, version)

    folder = done.job.folder
    assert placed
    assert not (folder / "receipt.json").exists()
    assert (folder / JSON_PATH).read_bytes() == REPLACED
    assert (folder / JSON_PATH).stat().st_ino == placed[0]
    assert not list((folder / JSON_PATH).parent.glob(".*.retired"))
    present = _present_of(folder)
    assert (present["status"], present["reason"]) == ("fail", "output.missing")
    assert JSON_PATH in present["report"]["missing"]
    assert (folder / PDF_PATH).is_file()
