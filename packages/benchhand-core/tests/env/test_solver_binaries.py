# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The real gmsh and CalculiX of the pinned archives (design-v8.7 §6 Install; bead bhn-ni4ib.30).

``test_solver_setup`` runs setup over archives it builds itself. Nothing there says that the pinned URL, the pinned
SHA-256 and the pinned member name are upstream's own: this does. It downloads each Linux x86_64 archive from upstream
with the real download, extracts its member with setup's own extraction and checks it is the executable the pin names.
On Linux x86_64 it also starts the program with setup's own version read and compares what it reports with the pin.
Upstream's programs are dynamically linked against libraries a stock host may lack (ccx wants ``libgfortran.so.4``,
gmsh the X11 and GL libraries): a host that lacks one gets an ``xfail`` that names it, since the program can't start
there, and setup then refuses the download with a fix that says so. It uses the network, so it runs only when
selected: ``task solver-binaries``, in CI's provider-conformance job.
"""

from __future__ import annotations

import platform
import subprocess
import sys
import time
from pathlib import Path

import pytest
from benchhand_contracts.models.provider.manifest_schema import PinnedFile
from benchhand_core.env import limits, solvers
from benchhand_core.env.solvers import load_pins
from benchhand_core.freecad.unpack import extract_tar

ON_LINUX_X86_64 = sys.platform == "linux" and platform.machine().lower() in {"x86_64", "amd64"}
ELF_MAGIC = b"\x7fELF"

pytestmark = [pytest.mark.solver_binaries, pytest.mark.enable_socket]


@pytest.mark.parametrize("name", ["gmsh", "ccx"])
def test_the_pinned_linux_x86_64_archive_is_upstreams_own_and_its_program_reports_the_pinned_version(
    tmp_path: Path, name: str
) -> None:
    """Whatever the host: extracting needs no x86_64 machine, only the real archive's real layout."""
    (pin,) = [each for each in load_pins() if each.name == name]
    archive = pin.hosts["linux-x86_64"]
    (tmp_path / "download").mkdir()
    (tmp_path / "unpacked").mkdir()
    solvers.download_from_upstream(
        PinnedFile(name=archive.name, url=archive.url, sha256=archive.sha256),
        tmp_path / "download",
        archive.size_bytes,
    )
    extract_tar(
        tmp_path / "download" / archive.name,
        tmp_path / "unpacked",
        sha256=archive.sha256,
        deadline=time.monotonic() + limits.DOWNLOAD_TIMEOUT_S,
    )
    member = tmp_path / "unpacked" / archive.member
    assert member.is_file() and not member.is_symlink(), archive.member
    assert member.read_bytes()[:4] == ELF_MAGIC
    if not ON_LINUX_X86_64:
        pytest.skip("upstream's program is for Linux x86_64: it can be extracted here but not started")
    member.chmod(0o755)
    lacking = _missing_libraries(member)
    if lacking:
        pytest.xfail(f"{name} needs {', '.join(lacking)}, which this host lacks (bead bhn-u9dh5)")
    version = solvers.reported_version(name, member, {"PATH": "/usr/bin:/bin"})
    assert version == pin.version


def _missing_libraries(program: Path) -> list[str]:
    """The shared libraries of ``program`` that ``ldd`` can't find on this host."""
    done = subprocess.run(  # noqa: S603 - a fixed argv
        ["ldd", str(program)], capture_output=True, text=True, check=False, timeout=30
    )
    return sorted(line.split()[0] for line in done.stdout.splitlines() if "not found" in line)
