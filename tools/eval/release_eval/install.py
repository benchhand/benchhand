# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Install a candidate for a round (spec 017 FR-001, FR-002, FR-004, FR-005; research R2, R4; plan "How a round
runs", steps 2 to 4).

The round downloads the prerelease's wheels and ``SHA256SUMS`` with ``gh release download``, and refuses a wheel
whose sum is missing from the file or differs from it. The owner's 2026-12-06 cut removed the per-wheel
attestation, so no attestation check runs (SEC-009). It then installs every host wheel by path into a fresh Python
3.12 environment outside the checkout, with the test dependencies at the versions ``uv.lock`` pins, and refuses when
``benchhand version`` doesn't print the tag's version. ``benchhand-flatmat``, ``benchhand-solver-calculix`` and
``benchhand-topopt-scikit``, the built-in providers built from a folder of their own, stay in the verified wheel folder
only: the host builds each provider's own environment from its lock, with that folder as ``BENCHHAND_WHEELHOUSE``, so
flatmat, OCP and scikit-topt never enter the host's. The suites run from a scratch copy of ``tests/eval/`` and
``tests/fuzz/`` beside a copy of this package. ``python -m pytest`` from that copy puts it on the path, since
the environment clears ``PYTHONPATH``.

The round manifest goes to ``.git/agent-scratch/eval/<round>/manifest.json``, and each result line carries the
manifest's digest, with the helpers of ``release_eval.results``."""

from __future__ import annotations

import hashlib
import json
import platform
import shutil
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from release_gate.gate import release_repo
from release_gate.tags import parse_tag

from release_eval.runner import child_environment

SUMS_FILE = "SHA256SUMS"
PROVIDER_ONLY = ("benchhand_flatmat-", "benchhand_solver_calculix-", "benchhand_topopt_scikit-")
"""The wheels a provider's own environment installs from the wheel folder, which the host environment leaves out."""
PYTHON_VERSION = "3.12"
COMMAND_SECONDS = 900
CHECKOUT = Path(__file__).resolve().parents[3]
PACKAGE = Path(__file__).resolve().parent
MANIFEST_SCHEMA = PACKAGE.parent / "round-manifest.schema.json"
SUITES = ("tests/eval", "tests/fuzz")
KERNEL_DISTRIBUTIONS = ("build123d", "cadquery")
HOST_COMMANDS = {
    "claude": ("claude", "--version"),
    "codex": ("codex", "--version"),
    "pi": ("pi", "--version"),
}
FREECAD_COMMAND = ("freecadcmd", "--version")

Command = Callable[[Sequence[str | Path], Path], str]
"""Run ``argv`` in a folder and give its stdout; raise ``CommandFailedError`` when it fails."""


class InstallRefusedError(RuntimeError):
    """The candidate can't be installed for a round: a sum, a version or a placement is wrong (FR-001)."""


class CommandFailedError(RuntimeError):
    """A command the install ran exited non-zero or ran past its time."""


def run_command(argv: Sequence[str | Path], cwd: Path, seconds: float = COMMAND_SECONDS) -> str:
    """``argv`` in ``cwd`` with ``PYTHONPATH`` and ``VIRTUAL_ENV`` cleared, its stdout on success."""
    try:
        done = subprocess.run(
            [str(part) for part in argv],
            cwd=cwd,
            env=child_environment(),
            capture_output=True,
            text=True,
            check=False,
            timeout=seconds,
        )
    except subprocess.TimeoutExpired as error:
        raise CommandFailedError(f"{argv[0]} ran past {seconds} s") from error
    if done.returncode != 0:
        raise CommandFailedError(
            f"{' '.join(map(str, argv))} exited {done.returncode}: {done.stderr[-2000:]}"
        )
    return done.stdout


def read_sums(text: str) -> dict[str, str]:
    """The ``sha256sum`` lines of ``SHA256SUMS``: each file name to its lowercase hex digest."""
    sums = {}
    for line in text.splitlines():
        digest, _, name = line.strip().partition(" ")
        if digest and name:
            sums[name.strip().lstrip("*")] = digest.lower()
    return sums


def verify_wheels(folder: Path) -> dict[str, str]:
    """Each wheel in ``folder`` with its SHA-256, refused when ``SHA256SUMS`` lacks it or gives another sum."""
    sums_path = folder / SUMS_FILE
    if not sums_path.is_file():
        raise InstallRefusedError(f"the release has no {SUMS_FILE}")
    sums = read_sums(sums_path.read_text(encoding="utf-8"))
    wheels = sorted(folder.glob("*.whl"))
    if not wheels:
        raise InstallRefusedError("the release has no wheel")
    verified = {}
    for wheel in wheels:
        digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
        if wheel.name not in sums:
            raise InstallRefusedError(f"{wheel.name} is missing from {SUMS_FILE}")
        if sums[wheel.name] != digest:
            raise InstallRefusedError(
                f"{wheel.name} has sha256 {digest}, and {SUMS_FILE} says {sums[wheel.name]}"
            )
        verified[wheel.name] = digest
    return verified


@dataclass(frozen=True)
class Installation:
    """A candidate installed for a round: its environment, the scratch copy of the suites, and the manifest."""

    environment: Path
    suite: Path
    manifest: RoundManifest

    @property
    def python(self) -> Path:
        """The candidate environment's interpreter, which starts every benchhand child (FR-002)."""
        return self.environment / "bin" / "python"

    @property
    def benchhand(self) -> Path:
        return self.environment / "bin" / "benchhand"


@dataclass(frozen=True)
class RoundManifest:
    """FR-004's fields, as ``round-manifest.schema.json`` checks them."""

    round: str
    tag: str
    commit: str
    wheels: Mapping[str, str]
    harness_revision: str
    platform: str
    found: Mapping[str, Any]
    benchhand: str | None = None
    """The candidate's executable, which ``run_round`` names once it has installed it."""
    frozen: Mapping[str, Any] | None = None
    """The plan the cut froze in the tag's tree, which ``run_round`` reads before any step runs."""

    def document(self) -> dict[str, Any]:
        document = {key: value for key, value in asdict(self).items() if value is not None}
        Draft202012Validator(json.loads(MANIFEST_SCHEMA.read_text(encoding="utf-8"))).validate(document)
        return document


def create_environment(scratch: Path, wheels: Sequence[Path], command: Command) -> Path:
    """A fresh Python 3.12 environment under ``scratch`` with every wheel by path and the locked test
    dependencies."""
    environment = scratch / "venv"
    requirements = scratch / "test-requirements.txt"
    command(["uv", "venv", "--quiet", "--python", PYTHON_VERSION, environment], scratch)
    export = [
        "uv",
        "export",
        "--frozen",
        "--only-group",
        "dev",
        "--no-emit-workspace",
        "--no-hashes",
        "--quiet",
    ]
    command([*export, "--output-file", requirements], CHECKOUT)
    python = environment / "bin" / "python"
    command(["uv", "pip", "install", "--quiet", "--python", python, *wheels, "-r", requirements], scratch)
    return environment


def check_version(benchhand: Path, expected: str, command: Command) -> None:
    printed = command([benchhand, "version"], benchhand.parent).strip()
    if printed != expected:
        raise InstallRefusedError(
            f"benchhand version printed {printed!r}, and the tag's version is {expected!r}"
        )


def copy_suites(checkout: Path, scratch: Path) -> Path:
    """The scratch copy the suites run from: ``tests/eval/``, ``tests/fuzz/`` and this package (R2)."""
    suite = scratch / "suite"
    for relative in SUITES:
        if (checkout / relative).is_dir():
            shutil.copytree(
                checkout / relative, suite / relative, ignore=shutil.ignore_patterns("__pycache__")
            )
    shutil.copytree(PACKAGE, suite / PACKAGE.name, ignore=shutil.ignore_patterns("__pycache__"))
    return suite


def _probe(argv: Sequence[str | Path], command: Command) -> str | None:
    try:
        lines = command(argv, CHECKOUT).strip().splitlines()
    except (CommandFailedError, FileNotFoundError, PermissionError):
        return None
    return lines[0] if lines else None


def found_versions(python: Path, command: Command) -> dict[str, Any]:
    """The FreeCAD, kernel and host versions on the runner; None where it has none."""
    kernel = "import importlib.metadata as m, sys; print(m.version(sys.argv[1]))"
    return {
        "freecad": _probe(FREECAD_COMMAND, command),
        "kernels": {name: _probe([python, "-c", kernel, name], command) for name in KERNEL_DISTRIBUTIONS},
        "hosts": {name: _probe(argv, command) for name, argv in HOST_COMMANDS.items()},
    }


def install_candidate(tag_name: str, scratch: Path, command: Command = run_command) -> Installation:
    """Download, verify and install ``tag_name`` into ``scratch``, and make the round's manifest."""
    tag = parse_tag(tag_name)
    if tag.candidate is None:
        raise InstallRefusedError(f"{tag_name} isn't a candidate tag rc/vX.Y.Z-rc.N")
    if scratch.resolve().is_relative_to(CHECKOUT):
        raise InstallRefusedError(f"{scratch} is inside the checkout; the environment must be outside it")
    wheels = scratch / "wheels"
    wheels.mkdir(parents=True)
    download = ["gh", "release", "download", tag.name, "-R", release_repo(), "-p", "*.whl", "-p", SUMS_FILE]
    command([*download, "-D", wheels], scratch)
    sums = verify_wheels(wheels)
    host = [wheels / name for name in sums if not name.startswith(PROVIDER_ONLY)]
    environment = create_environment(scratch, host, command)
    installation_python = environment / "bin" / "python"
    check_version(environment / "bin" / "benchhand", tag.python_version, command)
    manifest = RoundManifest(
        round=f"rc{tag.candidate}",
        tag=tag.name,
        commit=command(["git", "rev-list", "-n", "1", tag.name], CHECKOUT).strip(),
        wheels=sums,
        harness_revision=command(["git", "rev-parse", "HEAD"], CHECKOUT).strip(),
        platform=f"{platform.system()}-{platform.machine()} {platform.platform()}",
        found=found_versions(installation_python, command),
    )
    return Installation(environment, copy_suites(CHECKOUT, scratch), manifest)


def eval_root(checkout: Path = CHECKOUT, command: Command = run_command) -> Path:
    """``.git/agent-scratch/eval`` of the checkout's main repository, where every round keeps its files."""
    common = Path(
        command(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], checkout).strip()
    )
    return common / "agent-scratch" / "eval"


def write_manifest(root: Path, manifest: RoundManifest) -> Path:
    """Write the manifest, checked against its schema, to ``<root>/<round>/manifest.json``."""
    path = root / manifest.round / "manifest.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest.document(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path
