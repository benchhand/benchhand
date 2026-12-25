# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The environment lock a build writes, ``env/lock.txt`` (design-v8.7 §2 Required outputs, §9; M4.3a, bead
bhn-ne7t2).

The builds are the saved lamp-fdm built through ``build_version`` on the in-process kernel of
``kernel/test_build_process.py``, with the preflight accessor of ``kernel/test_build_reuse.py``: the parts build on
``kernel-cadquery`` and the joint sweep runs on ``kernel-build123d``, so those are the two environments the lock
holds. Each test reads back what the build wrote into the job directory."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.process_stage import Processes
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers import Preflight
from benchhand_core.providers.environments.key import IndexSource, ResolvedDistribution
from project.save_support import World, saved, world

from kernel.test_build_process import ProcessFake
from kernel.test_build_reuse import BUILD123D, CADQUERY, KEYS, LINUX, Accessor

INDEX = IndexSource("https://pypi.org/simple")
RESOLVED = (
    ResolvedDistribution("ocp", "7.8.1.1", ("cc",), INDEX),
    ResolvedDistribution(
        "build123d",
        "0.9.1",
        ("bb", "aa"),
        INDEX,
        marker='python_version >= "3.10"',
        extras=("shapely", "ocp"),
    ),
)
"""A resolved set in the wrong order, with a marker, extras and two wheels: the lock sorts all of it."""
HEADER = (
    "# benchhand env/lock.txt: the locked requirements of each provider environment this build ran in\n"
    "# One section for each provider, by name; each requirement is as `uv export` writes it.\n"
)


def _section(name: str, key: str) -> str:
    return (
        f"\n# provider: {name}\n# environment-key: {key}\n# interpreter: 3.12.7\n# platform: linux-x86_64\n"
        'build123d[ocp,shapely]==0.9.1 ; python_version >= "3.10" \\\n'
        "    --hash=sha256:aa \\\n    --hash=sha256:bb\n"
        "ocp==7.8.1.1 \\\n    --hash=sha256:cc\n"
    )


EXPECTED = HEADER + _section("kernel-build123d", BUILD123D) + _section("kernel-cadquery", CADQUERY)


@dataclass
class Environments(Accessor):
    """:class:`Accessor` over :data:`RESOLVED`, which records each provider it is asked about."""

    resolved: tuple[ResolvedDistribution, ...] = RESOLVED
    asked: list[str] = field(default_factory=list)

    def preflight(self, name: str) -> Preflight:
        self.asked.append(name)
        return super().preflight(name)


@pytest.fixture
def lamp(tmp_path: Path) -> tuple[World, str, pygit2.Oid]:
    """A project of its own for each test: a build reuses the parts an earlier build of the same project stored, and
    a reused part isn't run, so its print files aren't written."""
    found = world(tmp_path, lamp=True)
    version = saved(found.save("the lamp"))
    return found, version.version, version.version_commit


def _build(project: World, version: str, keys: Accessor | None) -> BuildDone:
    kernel = ProcessFake()
    call = BuildCall(version, new_ulid(), processes=Processes(ProcessRegistry.of(FdmPlugin()), kernel))
    done = build_version(project.open(), kernel, call, keys)
    assert isinstance(done, BuildDone), done
    return done


def _json(path: Path) -> Any:
    return json.loads(path.read_bytes())


def _present(done: BuildDone) -> dict[str, Any]:
    checks = _json(done.job.folder / "checks.json")["checks"]
    return next(each for each in checks if each["check"] == "outputs_present")


def test_a_build_publishes_the_lock_of_each_environment_it_ran_in_and_outputs_present_passes(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """The lock holds one section for each provider the build credited, sorted by name and, within one, by
    distribution, each with its environment key, its interpreter and platform and every wheel hash. The receipt lists
    it with its sha256 and size, produced by the core, and ``outputs_present`` passes with nothing missing."""
    project, version, _ = lamp

    done = _build(project, version, Environments())

    data = (done.job.folder / "env" / "lock.txt").read_bytes()
    assert data.decode() == EXPECTED
    present = _present(done)
    assert present["status"] == "pass"
    assert "env/lock.txt" in {row["role"] for row in present["report"]["outputs"]}
    listed = {row["role"]: row for row in _json(done.job.folder / "receipt.json")["outputs"]}["env/lock.txt"]
    assert (listed["sha256"], listed["size"], listed["producer"]) == (
        hashlib.sha256(data).hexdigest(),
        len(data),
        "benchhand",
    )


def test_the_bytes_are_the_same_for_two_builds_of_one_version_and_the_second_reuses_every_part(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """The lock is written in every build, not kept in the part cache: the second build reuses each part from the
    first's entries and still writes the same bytes."""
    project, version, _ = lamp
    first = _build(project, version, Environments())

    second = _build(project, version, Environments())

    sources = {row["source"] for row in _json(second.job.folder / "receipt.json")["parts"]}
    assert sources == {"reused"}
    assert (second.job.folder / "env" / "lock.txt").read_bytes() == EXPECTED.encode()
    assert (first.job.folder / "env" / "lock.txt").read_bytes() == EXPECTED.encode()


@pytest.mark.parametrize(
    ("changed", "expected_section"),
    [
        pytest.param(
            Environments({**KEYS, "kernel-cadquery": "d" * 64}),
            _section("kernel-cadquery", "d" * 64),
            id="a new environment key",
        ),
        pytest.param(
            Environments(resolved=(*RESOLVED, ResolvedDistribution("zlib-ng", "1.0.0", ("ee",), INDEX))),
            "zlib-ng==1.0.0 \\\n    --hash=sha256:ee\n",
            id="a new distribution",
        ),
    ],
)
def test_a_changed_provider_environment_changes_the_bytes(
    lamp: tuple[World, str, pygit2.Oid], changed: Environments, expected_section: str
) -> None:
    """A provider whose key or locked set changed gives other bytes, and the text of the other is what it gave."""
    project, version, _ = lamp

    done = _build(project, version, changed)

    text = (done.job.folder / "env" / "lock.txt").read_text()
    assert text != EXPECTED
    assert expected_section in text
    assert _present(done)["status"] == "pass"


def test_the_lock_is_the_pins_alone_when_the_host_gives_no_resolved_set(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """A host that answers with the pinned distributions only gives each as its name, version and wheel hash."""
    project, version, _ = lamp

    done = _build(project, version, Accessor())

    text = (done.job.folder / "env" / "lock.txt").read_text()
    assert text.count("benchhand-kernel==0.3.0 \\\n    --hash=sha256:" + "1" * 64 + "\n") == 2
    assert f"# environment-key: {CADQUERY}\n# interpreter: 3.12.7\n# platform: {LINUX[1]}\n" in text


def test_a_provider_with_no_environment_leaves_the_lock_unpublished_and_says_which(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """The sweep's provider has no environment key, so a lock of the cadquery environment alone would credit a build
    with a record it doesn't hold: nothing is published, the role is missing and the error names the provider."""
    project, version, _ = lamp

    done = _build(project, version, Environments({"kernel-cadquery": CADQUERY}))

    assert not (done.job.folder / "env" / "lock.txt").exists()
    present = _present(done)
    assert (present["status"], present["reason"]) == ("fail", "output.missing")
    assert "env/lock.txt" in present["report"]["missing"]
    unlocked = [each for each in done.findings if each.code == "build.environment_unlocked"]
    assert [(each.severity.value, each.path) for each in unlocked] == [("error", "env/lock.txt")]
    assert "kernel-build123d: " in unlocked[0].message
    assert "kernel-cadquery" not in unlocked[0].message


def test_a_file_at_the_lock_s_role_that_this_build_didn_t_publish_counts_for_nothing(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """A file there first stays as it is, is refused with ``build.path_refused``, and the role is missing and unlisted."""
    project, version, _ = lamp
    foreign = b"bytes no build of this job published\n"

    class Planting(ProcessFake):
        def build_parts(self, kernel: Any, out_dir: Path, stage: Any) -> Any:
            reply = super().build_parts(kernel, out_dir, stage)
            role = out_dir.parents[1] / "env" / "lock.txt"
            role.parent.mkdir(parents=True, exist_ok=True)
            role.write_bytes(foreign)
            return reply

    kernel = Planting()
    call = BuildCall(version, new_ulid(), processes=Processes(ProcessRegistry.of(FdmPlugin()), kernel))
    done = build_version(project.open(), kernel, call, Environments())

    assert isinstance(done, BuildDone)
    assert (done.job.folder / "env" / "lock.txt").read_bytes() == foreign
    assert [each.code for each in done.findings if each.path == "env/lock.txt"][0] == "build.path_refused"
    assert "env/lock.txt" in _present(done)["report"]["missing"]
    assert "env/lock.txt" not in {row["role"] for row in _json(done.job.folder / "receipt.json")["outputs"]}


def test_a_build_with_no_accessor_publishes_no_lock(lamp: tuple[World, str, pygit2.Oid]) -> None:
    """With no provider host to ask, no environment is known: the role is missing and nothing is written."""
    project, version, _ = lamp

    done = _build(project, version, None)

    assert not (done.job.folder / "env" / "lock.txt").exists()
    assert "env/lock.txt" in _present(done)["report"]["missing"]


def test_the_accessor_is_asked_of_the_providers_the_build_used_and_no_other(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """Only the providers whose replies the build credited: the lamp's parts and joint sweep, no solver, no
    FreeCAD document."""
    project, version, _ = lamp
    keys = Environments()
    _build(project, version, keys)

    assert sorted(set(keys.asked)) == ["kernel-build123d", "kernel-cadquery"]
