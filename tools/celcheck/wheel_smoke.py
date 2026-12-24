# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""CI's `celcheck-wheel` smoke (spec 009, research R9, "The wheel in Phase 3"; ADR-0020, Consequences; bead
bhn-mol-rk7c.6): build the `benchhand-celcheck` platform wheel from this folder and prove that `benchhand rules
compile` works from it.

Run it from the repository root with `task celcheck-wheel`. It needs `uv`, `task` and the Go toolchain on the building
host, and no network beyond what `uv pip install` needs for benchhand's own dependencies. It publishes and uploads
nothing: every file it writes is in one scratch folder that it removes.

1. Build: the wheel from `tools/celcheck/`, the wheels of `benchhand` and the workspace packages it needs, and the
   repository build of the tool (`task cel-tool`), the reference for the bundles.
2. Two fresh environments, each with a `PATH` that holds the environment's `bin/` and the system's `/usr/bin` and
   `/bin` only, so it has no Go (refused if it does). The reference one holds the `benchhand` wheels and selects the
   repository build with `BENCHHAND_CELCHECK`; the installed one holds the same wheels and the `benchhand-celcheck`
   wheel, and sets no `BENCHHAND_CELCHECK`.
3. In each, `benchhand rules compile` on the same synthetic policy provider (two lists in a folder that the user's
   `benchhand.toml` lists), then a host load of the same sample project, whose list the host compiles because it has
   no bundle yet (spec 002, FR-040).

It fails unless, in the installed environment, spec 002's lookup chose the wheel's executable, which is that
distribution's version; the compile exits 0 with one `RuleListCompile` per list; and every bundle's bytes and digest
equal the reference's. It writes no bundle beside a project's list but the one the host load wrote, there under
`rules/`, where the host writes a project's bundles."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CELCHECK = ROOT / "tools" / "celcheck"
FIXTURES = ROOT / "tests" / "fixtures" / "cel"
HOST_PACKAGES = ("benchhand", "benchhand-core", "benchhand-contracts", "benchhand-sdk", "benchhand-provider")
"""The workspace packages `benchhand` needs, each built to a wheel. A package it comes to need and this list lacks
makes the install fail: the installer then looks for it on an index, where it isn't."""
DISTRIBUTION = "benchhand-celcheck"
SYSTEM_PATH = "/usr/bin:/bin"
"""Where a child finds `sh`, `env` and the like. No Go is on it, and the smoke refuses a host where there is."""
BUILD_SECONDS = 1200
RUN_SECONDS = 180
LISTS = {
    "dispatch.cel.toml": FIXTURES / "stale" / "dispatch.cel.toml",
    "checks_by_iteration.cel.toml": FIXTURES / "explanations" / "checks-all-explained.cel.toml",
}
"""The synthetic policy provider's lists, by file name: two kinds, so a compile gives one entry for each."""
PROVIDER_MANIFEST = """\
name = "acme-policy"
version = "1.0.0"
kinds = ["policy"]
command = ["python", "provider.py"]
[protocol]
min = 1
max = 1
[[hooks]]
kind = "policy"
id = "evaluate"
[environment]
kind = "system"
[needs]
freecad = false
chromium = false
network = false
"""
APP_NAME = "benchhand"

# Runs in an environment's own interpreter: the folder of the user's configuration, as the CLI finds it.
CONFIG_DIR_SCRIPT = f"from platformdirs import user_config_path; print(user_config_path({APP_NAME!r}))"
# Runs in an environment's own interpreter, with the path of the sample project as `argv[1]`: what the lookup finds,
# then the host's load of the project's list, which compiles it because it has no bundle, as a load does.
LOAD_SCRIPT = """
import json
import sys
from pathlib import Path

from benchhand_contracts.models.cel.bundle_schema import RuleListKind
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_core.cel import CelHost
from benchhand_core.cel import compile as celcompile
from benchhand_core.cel.bundle import Origin, RuleListSource, load_bundle
from benchhand_core.project.open import Opened, open_project

project = Path(sys.argv[1])
opened = open_project(project, init=True)
assert isinstance(opened, Opened), opened
scopes = {ScopeSlot.dispatch: "rule_list.dispatch"}
source = RuleListSource(Origin.project, RuleListKind.dispatch, "dispatch.cel.toml", project)
loaded = load_bundle(CelHost(scopes), source, compiler=celcompile.compile_rule_list)
assert loaded.compiled is not None
print(json.dumps({"tool": str(celcompile.find_celcheck(project)), "compiled": loaded.compiled.model_dump(mode="json")}))
"""
LOOKUP_SCRIPT = (
    "import importlib.metadata, json; from benchhand_core.cel import compile as c;"
    f" print(json.dumps({{'tool': str(c.find_celcheck()), 'installed': any(d.metadata['Name'] == {DISTRIBUTION!r}"
    " for d in importlib.metadata.distributions())}))"
)


class SmokeFailure(Exception):
    """A check of the smoke that failed: the run ends with its message and exit 1."""


def check(condition: object, message: str) -> None:
    if not condition:
        raise SmokeFailure(message)


def run(command: list[str | Path], *, cwd: Path, env: dict[str, str] | None = None, seconds: int) -> str:
    """``command``'s standard output, which it must give with exit 0 within ``seconds``."""
    try:
        done = subprocess.run(  # noqa: S603  (argv of our own, no shell)
            [str(part) for part in command],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=seconds,
        )
    except subprocess.TimeoutExpired as expired:
        msg = f"{command[0]} {command[1:2]} ran past {seconds} s"
        raise SmokeFailure(msg) from expired
    if done.returncode != 0:
        msg = f"{' '.join(map(str, command))} exited {done.returncode}:\n{done.stdout}{done.stderr}"
        raise SmokeFailure(msg)
    return done.stdout


@dataclass(frozen=True)
class Environment:
    """A fresh environment and the clean process environment that runs in it."""

    name: str
    venv: Path
    home: Path
    selected: Path | None
    """The repository build `BENCHHAND_CELCHECK` selects, or None: no build is selected."""

    @property
    def bin(self) -> Path:
        return self.venv / "bin"

    @property
    def environ(self) -> dict[str, str]:
        """Only the environment's `bin/`, the system folders, a home of its own and, for the reference, the build it
        selects: nothing of the caller's `PATH`, `PYTHONPATH`, `VIRTUAL_ENV`, `BENCHHAND_*` or `XDG_*`."""
        environ = {
            "PATH": f"{self.bin}{os.pathsep}{SYSTEM_PATH}",
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.home / "config"),
            "XDG_STATE_HOME": str(self.home / "state"),
            "XDG_CACHE_HOME": str(self.home / "cache"),
            "XDG_DATA_HOME": str(self.home / "data"),
            "TMPDIR": str(self.home / "tmp"),
        }
        if self.selected is not None:
            environ["BENCHHAND_CELCHECK"] = str(self.selected)
        return environ

    def run(self, *command: str | Path, cwd: Path, seconds: int = RUN_SECONDS) -> str:
        return run(list(command), cwd=cwd, env=self.environ, seconds=seconds)

    def python(self, script: str, *args: str | Path, cwd: Path) -> str:
        return self.run(self.bin / "python", "-I", "-c", script, *args, cwd=cwd)


def build(scratch: Path) -> tuple[Path, Path]:
    """The folder of the built wheels and the repository build of the tool. It also writes ``constraints.txt`` in
    ``scratch``: benchhand's third-party requirements as ``uv.lock`` pins them, so the installs hold what CI tested."""
    wheels = scratch / "wheels"
    export: list[str | Path] = [
        "uv",
        "export",
        "--frozen",
        "--quiet",
        "--package",
        "benchhand",
        "--no-emit-workspace",
    ]
    export += ["--no-hashes", "--no-dev", "--no-annotate", "--output-file", scratch / "constraints.txt"]
    run(export, cwd=ROOT, seconds=RUN_SECONDS)
    tool = scratch / "reference" / "benchhand-celcheck"
    run(["uv", "build", "--wheel", "--quiet", "--out-dir", wheels, CELCHECK], cwd=ROOT, seconds=BUILD_SECONDS)
    for package in HOST_PACKAGES:
        run(
            ["uv", "build", "--wheel", "--quiet", "--out-dir", wheels, ROOT / "packages" / package],
            cwd=ROOT,
            seconds=BUILD_SECONDS,
        )
    run(["task", "cel-tool", "--", tool], cwd=ROOT, seconds=BUILD_SECONDS)
    return wheels, tool


def install(scratch: Path, name: str, wheels: list[Path], selected: Path | None) -> Environment:
    """A fresh environment named ``name`` that holds ``wheels`` and, for the reference, selects ``selected``."""
    home = scratch / name
    (home / "tmp").mkdir(parents=True)
    venv = home / "venv"
    run(["uv", "venv", "--quiet", "--python", sys.executable, venv], cwd=scratch, seconds=RUN_SECONDS)
    run(
        ["uv", "pip", "install", "--quiet", "--python", venv / "bin" / "python"]
        + ["--constraint", scratch / "constraints.txt", *wheels],
        cwd=scratch,
        seconds=BUILD_SECONDS,
    )
    found = shutil.which("go", path=f"{venv / 'bin'}{os.pathsep}{SYSTEM_PATH}")
    check(found is None, f"{name}: a Go toolchain is on the environment's PATH at {found}")
    return Environment(name, venv, home, selected)


def write_provider(environment: Environment, cwd: Path) -> Path:
    """The synthetic policy provider in the environment's user configuration folder, listed in its
    ``benchhand.toml`` through a link as a listed location lies under the file that lists it (spec 002, FR-046)."""
    config = Path(environment.python(CONFIG_DIR_SCRIPT, cwd=cwd).strip())
    provider = config / "acme"
    provider.mkdir(parents=True)
    (provider / "benchhand-provider.toml").write_text(PROVIDER_MANIFEST, encoding="utf-8")
    for name, source in LISTS.items():
        shutil.copy(source, provider / name)
    (config / "providers").mkdir()
    (config / "providers" / "acme").symlink_to(provider)
    location = "providers/acme/benchhand-provider.toml"
    (config / "benchhand.toml").write_text(
        f"[providers]\nmanifests = [{json.dumps(location)}]\n", encoding="utf-8"
    )
    return provider


def compile_provider(environment: Environment, cwd: Path) -> tuple[list[dict[str, str]], dict[str, bytes]]:
    """``benchhand rules compile`` on the provider: its payload's entries and the bundle files it wrote."""
    provider = write_provider(environment, cwd)
    out = environment.run(environment.bin / "benchhand", "rules", "compile", provider, "--json", cwd=cwd)
    envelope = json.loads(out)
    check(envelope["status"] == "ok", f"{environment.name}: rules compile gave {envelope['status']}: {out}")
    bundles: list[dict[str, str]] = envelope["payload"]["bundles"]
    check(
        [(entry["file"], entry["reason"]) for entry in bundles]
        == [(name, "requested") for name in sorted(LISTS)],
        f"{environment.name}: not one RuleListCompile per list, with reason requested: {bundles}",
    )
    files = {path.name: path.read_bytes() for path in sorted(provider.glob("*.celbundle.json"))}
    check(
        sorted(files) == [entry["bundle"] for entry in bundles],
        f"{environment.name}: the bundle files {sorted(files)} aren't the entries' {bundles}",
    )
    return bundles, files


def load_project(environment: Environment, cwd: Path) -> tuple[dict[str, object], bytes]:
    """A host load of the sample project: the tool it chose, the compile it ran and the bundle it wrote."""
    project = cwd / f"project-{environment.name}"
    (project / "rules").mkdir(parents=True)
    shutil.copy(LISTS["dispatch.cel.toml"], project / "rules" / "dispatch.cel.toml")
    report: dict[str, object] = json.loads(environment.python(LOAD_SCRIPT, project, cwd=cwd))
    written = project / "rules" / "dispatch.celbundle.json"
    check(written.is_file(), f"{environment.name}: the load wrote no bundle at {written}")
    stray = sorted(path.name for path in project.rglob("*.celbundle.json") if path != written)
    check(not stray, f"{environment.name}: the load wrote another bundle: {stray}")
    return report, written.read_bytes()


def wheel_version() -> str:
    """The version the wheel's `pyproject.toml` gives."""
    document = tomllib.loads((CELCHECK / "pyproject.toml").read_text(encoding="utf-8"))
    return str(document["project"]["version"])


def check_installed_lookup(installed: Environment, reference: Environment, cwd: Path) -> None:
    """Spec 002's lookup chose the wheel's executable in one environment and the selected build in the other."""
    chosen = json.loads(installed.python(LOOKUP_SCRIPT, cwd=cwd))
    wheel_binary = (installed.bin / DISTRIBUTION).resolve()
    check(
        chosen["installed"] and Path(chosen["tool"]).resolve() == wheel_binary,
        f"the installed environment's lookup chose {chosen['tool']}, not the wheel's {wheel_binary}",
    )
    check(
        "BENCHHAND_CELCHECK" not in installed.environ,
        "the installed environment selects a build, so its lookup proves nothing",
    )
    other = json.loads(reference.python(LOOKUP_SCRIPT, cwd=cwd))
    check(
        not other["installed"]
        and reference.selected is not None
        and other["tool"] == str(reference.selected),
        f"the reference environment's lookup chose {other['tool']}, not the selected build",
    )
    versions = {
        environment.name: json.loads(environment.run(path, "version", cwd=cwd))
        for environment, path in ((installed, wheel_binary), (reference, reference.selected or wheel_binary))
    }
    check(
        versions["installed"] == versions["reference"],
        f"the wheel's binary and the repository build differ: {versions}",
    )
    check(
        versions["installed"]["version"] == wheel_version(),
        f"the wheel is {wheel_version()} but its tool is {versions['installed']['version']}",
    )


def smoke(scratch: Path) -> None:
    wheels, tool = build(scratch)
    host = [path for path in sorted(wheels.glob("*.whl")) if not path.name.startswith("benchhand_celcheck-")]
    celcheck = sorted(wheels.glob("benchhand_celcheck-*.whl"))
    check(len(celcheck) == 1, f"expected one {DISTRIBUTION} wheel, found {[path.name for path in celcheck]}")
    print(f"built: {celcheck[0].name}, {len(host)} host wheels, repository build {tool.name}")
    reference = install(scratch, "reference", host, tool)
    installed = install(scratch, "installed", [*host, *celcheck], None)
    work = scratch / "work"
    work.mkdir()
    check_installed_lookup(installed, reference, work)
    print(
        "lookup: the installed environment chose the wheel's executable, which is the tool's pinned version"
    )
    expected, expected_files = compile_provider(reference, work)
    actual, actual_files = compile_provider(installed, work)
    check(actual == expected, f"the entries differ from the repository build's:\n{actual}\n{expected}")
    check(actual_files == expected_files, "a bundle's bytes differ from the repository build's")
    print(f"rules compile: {len(actual)} lists, digests equal to the repository build's")
    expected_load, expected_bundle = load_project(reference, work)
    actual_load, actual_bundle = load_project(installed, work)
    check(actual_bundle == expected_bundle, "the sample project's bundle differs from the repository build's")
    check(actual_load["compiled"] == expected_load["compiled"], f"the load's compile differs: {actual_load}")
    print(
        f"load: the host compiled the sample project with {Path(str(actual_load['tool'])).name} and wrote its bundle"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="wheel_smoke", description=(__doc__ or "").split("\n\n")[0])
    parser.parse_args(argv)
    for tool in ("uv", "task", "go"):
        if shutil.which(tool) is None:
            print(f"wheel_smoke: `{tool}` isn't on PATH", file=sys.stderr)
            return 2
    with tempfile.TemporaryDirectory(prefix="benchhand-celcheck-wheel-") as scratch:
        try:
            smoke(Path(scratch).resolve())
        except (SmokeFailure, OSError, ValueError, KeyError) as failure:
            print(f"wheel_smoke: FAILED: {type(failure).__name__}: {failure}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
