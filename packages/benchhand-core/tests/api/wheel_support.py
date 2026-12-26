# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Helpers of the provider build tests: wheels of a synthetic package, a lock over them and the stand-in for ``uv``.
The ``wheels`` and ``fake_uv`` fixtures that use them are in ``conftest.py``."""

from __future__ import annotations

import base64
import hashlib
import json
import site
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).parent.parent / "fixtures"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def make_wheel(folder: Path, name: str, version: str, *, body: str = "") -> None:
    """A wheel of a synthetic package whose module reports its version and whose console script `synth-tool` prints it, as `<name>-<version>-py3-none-any.whl`. `body` is added to its module, so two wheels of one version can differ."""
    dist = f"{name}-{version}.dist-info"
    files = {
        f"{name}/__init__.py": f"__version__ = '{version}'\n\n\ndef main():\n    print('{name} {version}')\n{body}",
        f"{dist}/entry_points.txt": f"[console_scripts]\nsynth-tool = {name}:main\n",
        f"{dist}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n",
        f"{dist}/WHEEL": "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    record = ""
    for member, text in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(text.encode()).digest()).rstrip(b"=").decode()
        record += f"{member},sha256={digest},{len(text.encode())}\n"
    with zipfile.ZipFile(folder / f"{name}-{version}-py3-none-any.whl", "w") as archive:
        for member, text in files.items():
            archive.writestr(member, text)
        archive.writestr(f"{dist}/RECORD", record + f"{dist}/RECORD,,\n")


def dist_wheel(folder: Path, dist: str, version: str, files: dict[str, str]) -> str:
    """A ``py3-none-any`` wheel of ``dist`` at ``version`` holding ``files``, and its sha256."""
    info = f"{dist}-{version}.dist-info"
    members = {
        **files,
        f"{info}/METADATA": f"Metadata-Version: 2.1\nName: {dist}\nVersion: {version}\n",
        f"{info}/WHEEL": "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    record = ""
    for member, text in members.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(text.encode()).digest()).rstrip(b"=").decode()
        record += f"{member},sha256={digest},{len(text.encode())}\n"
    path = folder / f"{dist}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(path, "w") as archive:
        for member, text in members.items():
            archive.writestr(member, text)
        archive.writestr(f"{info}/RECORD", record + f"{info}/RECORD,,\n")
    return sha(path.read_bytes())


def kernel_main(fixture: Path, versions: dict[str, str], search: list[str]) -> str:
    """A ``__main__`` that runs ``fixture`` as the kernel the installed ``benchhand-kernel`` version names in
    ``versions`` (kernel name to version), with this interpreter's site folders and ``search`` on the import path."""
    folders = [*site.getsitepackages(), site.getusersitepackages()]
    names = {version: name for name, version in versions.items()}
    return (
        "import runpy, site, sys\nfrom importlib.metadata import version\n"
        f"name = {names!r}[version('benchhand-kernel')]\n"
        f"for folder in {folders!r}:\n    site.addsitedir(folder)\n"
        f"sys.path[:0] = {search!r}\n"
        f"sys.argv = [{str(fixture)!r}, name, 'measured']\n"
        f"runpy.run_path({str(fixture)!r}, run_name='__main__')\n"
    )


def wheel_sha(folder: Path, version: str) -> str:
    return sha((folder / f"synthpkg-{version}-py3-none-any.whl").read_bytes())


@dataclass
class FakeUv:
    """The stand-in for `uv` (`fixtures/fake_uv.py`): its path, and what it saw."""

    path: Path
    log: Path
    pids: Path
    set: Callable[..., None]
    argv: Path | None = None

    def commands(self) -> list[str]:
        return self.log.read_text().splitlines() if self.log.exists() else []

    def arguments(self) -> list[dict[str, Any]]:
        """Each command's arguments and the text of the files they named when it ran (``FAKE_UV_ARGV``)."""
        return [json.loads(line) for line in self.argv.read_text().splitlines()] if self.argv else []

    def processes(self) -> list[int]:
        return [int(line) for line in self.pids.read_text().split()] if self.pids.exists() else []


def lock_for(wheels: Path, version: str) -> str:
    """A lock of `synthpkg` at `version`, with its wheel's sha256, the folder as find-links and an index that is
    never reached."""
    return (
        f"--index-url https://index.test/simple\n--find-links {wheels}\n"
        f"synthpkg=={version} \\\n    --hash=sha256:{wheel_sha(wheels, version)}\n"
    )
