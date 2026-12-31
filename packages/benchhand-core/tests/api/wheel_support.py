# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Helpers of the provider build tests: wheels of a synthetic package, a lock over them and the stand-in for ``uv``.
The ``wheels`` and ``fake_uv`` fixtures that use them are in ``conftest.py``."""

from __future__ import annotations

import base64
import functools
import hashlib
import json
import site
import threading
import zipfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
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


LISTING = "python list"


@dataclass
class FakeUv:
    """The stand-in for `uv` (`fixtures/fake_uv.py`): its path, and what it saw."""

    path: Path
    log: Path
    pids: Path
    set: Callable[..., None]
    argv: Path | None = None
    ready: Path | None = None

    def commands(self) -> list[str]:
        """Each build tool command, in order. The ``python list`` that checks a provider's ``requires-python`` against
        the supported range is a query, not a step of the build: ``listings`` counts it."""
        return [each for each in self._logged() if each != LISTING]

    def listings(self) -> int:
        """How many ``uv python list`` reads the supported-range check made."""
        return self._logged().count(LISTING)

    def _logged(self) -> list[str]:
        return self.log.read_text().splitlines() if self.log.exists() else []

    def arguments(self) -> list[dict[str, Any]]:
        """Each command's arguments and the text of the files they named when it ran (``FAKE_UV_ARGV``)."""
        return [json.loads(line) for line in self.argv.read_text().splitlines()] if self.argv else []

    def processes(self) -> list[int]:
        return [int(line) for line in self.pids.read_text().split()] if self.pids.exists() else []

    def ready_pids(self, command: str) -> list[int]:
        """The pid of each run of ``command`` that has published its readiness (``FAKE_UV_READY``): its name is in
        the log and its pid in ``processes()``. A line still being written is not read."""
        if self.ready is None or not self.ready.exists():
            return []
        lines = [line for line in self.ready.read_text().splitlines(keepends=True) if line.endswith("\n")]
        return [int(pid) for name, pid in (line.split("\t") for line in lines) if name == command]


def simple_index(wheels: Path, root: Path) -> str:
    """A simple index (PEP 503) at ``root`` of each wheel in ``wheels`` now, linked by its ``file:`` URL and with no
    sha256, so uv hashes the file it reads: the URL of ``root``, which ``UV_DEFAULT_INDEX`` names as the one index a
    build that names none takes (``sources.py``). Call it again after adding a wheel."""
    projects: dict[str, list[Path]] = {}
    for wheel in sorted(wheels.glob("*.whl")):
        projects.setdefault(wheel.name.split("-")[0].replace("_", "-").lower(), []).append(wheel)
    for project, files in projects.items():
        links = "".join(f'<a href="{wheel.as_uri()}">{wheel.name}</a>\n' for wheel in files)
        (root / project).mkdir(parents=True, exist_ok=True)
        (root / project / "index.html").write_text(f"<html><body>\n{links}</body></html>\n", encoding="utf-8")
    return root.as_uri()


class _Quiet(SimpleHTTPRequestHandler):
    basic: str | None = None
    """The ``Authorization`` header a request needs, or None for none."""

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - the handler's own signature
        """No request log on the test's stderr."""

    def do_GET(self) -> None:
        if self.basic is not None and self.headers.get("Authorization") != self.basic:
            self.send_response(401)
            self.send_header("WWW-Authenticate", "Basic")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        super().do_GET()


@contextmanager
def served_folder(root: Path, *, credentials: str | None = None) -> Iterator[str]:
    """``root`` served over HTTP on a loopback port while the block runs: its ``http://127.0.0.1:<port>`` URL. With
    ``credentials``, ``user:password``, a request without them gets 401."""
    basic = None if credentials is None else f"Basic {base64.b64encode(credentials.encode()).decode()}"
    handler = type("_Served", (_Quiet,), {"basic": basic})
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(handler, directory=str(root)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def served_index(wheels: Path, root: Path) -> None:
    """A simple index (PEP 503) at ``root`` of each wheel in ``wheels``, each copied beside its page and linked
    relatively with its sha256, for ``served_folder`` to serve; an empty ``wheels`` gives an empty index."""
    root.mkdir(parents=True, exist_ok=True)
    for wheel in sorted(wheels.glob("*.whl")):
        project = root / wheel.name.split("-")[0].replace("_", "-").lower()
        project.mkdir(exist_ok=True)
        (project / wheel.name).write_bytes(wheel.read_bytes())
        links = "".join(
            f'<a href="{each.name}#sha256={sha(each.read_bytes())}">{each.name}</a>\n'
            for each in sorted(project.glob("*.whl"))
        )
        (project / "index.html").write_text(f"<html><body>\n{links}</body></html>\n", encoding="utf-8")


def lock_for(wheels: Path, version: str) -> str:
    """A lock of `synthpkg` at `version`, with its wheel's sha256, the folder as find-links and an index that is
    never reached."""
    return (
        f"--index-url https://index.test/simple\n--find-links {wheels}\n"
        f"synthpkg=={version} \\\n    --hash=sha256:{wheel_sha(wheels, version)}\n"
    )
