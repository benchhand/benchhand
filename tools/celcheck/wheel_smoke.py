# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""CI's `celcheck-wheel` smoke (spec 009, research R9, "The wheel in Phase 3"; ADR-0020, Consequences; bead
bhn-mol-rk7c.6): build the `benchhand-celcheck` platform wheel from this folder and prove that `benchhand rules
compile` works from it.

Run it from the repository root with `task celcheck-wheel`. It needs `uv`, `task` and the Go toolchain on the building
host, and no network beyond what `uv pip install` needs for benchhand's own dependencies and what `uv tool run` needs
to fetch the package-contents scanner on its first run. It publishes and uploads nothing: every file it writes is in
one scratch folder that it removes.

1. Build: the wheel and the sdist from `tools/celcheck/`, a second wheel from that sdist, the wheels of `benchhand`
   and the workspace packages it needs, and the repository build of the tool (`task cel-tool`), the reference for the
   bundles. The two `benchhand-celcheck` executables must be the same bytes: the hook builds with the pinned Go and no
   VCS stamp, so a build from the sdist gives what a build from the checkout gives.
2. What the wheel and the sdist ship: ci-workflows' package-contents scanner (`ciwf.package_contents dists`), at the
   commit and resolution date release.yml runs it at, in block mode, must pass on the two archives and list both. So
   that a scanner that passes everything can't give that credit, it must also fail on a copy of each archive with an
   `AGENTS.md` added. Until Phase 7 neither tag build builds the project (`[tool.benchhand.release]` in its
   pyproject.toml), so this job is the only one that checks its archives.
3. Two fresh environments, each with a `PATH` that holds a decoy folder whose `benchhand-celcheck` fails and then a
   folder of links to the programs of the system's `/usr/bin` and `/bin` but Go's (a hosted runner has a Go there),
   and not the environment's `bin/`: a lookup that searched `PATH` would find the decoy or nothing. Neither has Go
   (refused if it does). The reference one holds the `benchhand` wheels, with the `benchhand-celcheck` wheel that
   benchhand's pin needs taken out again after the install, and selects the repository build with
   `BENCHHAND_CELCHECK`; the installed one holds the same wheels and the `benchhand-celcheck` wheel, and sets no
   `BENCHHAND_CELCHECK`.
4. In each, `benchhand rules compile` on the same synthetic policy provider (two lists in a folder that the user's
   `benchhand.toml` lists), then the host's load of the same sample project through `load_project_rule_lists`, with
   its default compiler, from a flow.toml that declares `[rules.dispatch]`; the host compiles the list because it has
   no bundle yet (spec 002, FR-040).

It fails unless, in the installed environment, spec 002's lookup chose the wheel's executable, which is that
distribution's version; the compile exits 0 with one `RuleListCompile` per list; the load compiled the list and
wrote its bundle, which only the wheel's executable can have done there; and every bundle's bytes and digest equal
the reference's. It writes no bundle beside a project's list but the one the host load wrote, there under `rules/`,
where the host writes a project's bundles."""

from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import zipfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CELCHECK = ROOT / "tools" / "celcheck"
FIXTURES = ROOT / "tests" / "fixtures" / "cel"
HOST_PACKAGES = (
    "packages/benchhand",
    "packages/benchhand-core",
    "packages/benchhand-contracts",
    "packages/benchhand-sdk",
    "packages/benchhand-provider",
    "providers/kernel",
)
"""The workspace folders of the packages `benchhand` needs, each built to a wheel (benchhand depends on
benchhand-kernel since bhn-ph5oq). A package it comes to need and this list lacks
makes the install fail: the installer then looks for it on an index, where it isn't."""
DISTRIBUTION = "benchhand-celcheck"
SYSTEM_FOLDERS = (Path("/usr/bin"), Path("/bin"))
"""Where a child finds `sh`, `env`, `git` and the like, through the links of `system_folder`."""
GO_PROGRAMS = frozenset({"go", "gofmt"})
"""The programs of a Go toolchain that `system_folder` leaves out."""
DECOY = "#!/bin/sh\necho 'the decoy benchhand-celcheck on PATH ran' >&2\nexit 3\n"
"""The `benchhand-celcheck` first on each environment's `PATH`: a lookup that searched `PATH` would run it."""
SCANNER_REF = "70a57447d20a9e13739aa0889ac987508c11a16c"  # v3.17.0
"""The ci-workflows commit of the package-contents scanner, the one release.yml and ci.yml run. Renovate bumps it with
the version comment (renovate.json)."""
SCANNER_RESOLUTION = "2026-12-21T00:00:00Z"
"""The scanner's `--exclude-newer`, as release.yml's."""
SCANNER: tuple[str, ...] = (
    "uv",
    "tool",
    "run",
    "--python",
    "3.12",
    "--exclude-newer",
    SCANNER_RESOLUTION,
    "--from",
    f"git+https://github.com/sjors-agentic/ci-workflows@{SCANNER_REF}",
    "python",
    "-m",
    "ciwf.package_contents",
    "dists",
)
INJECTED = "AGENTS.md"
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
# Runs in an environment's own interpreter, with the path of the sample project as `argv[1]`: the host's load of the
# project's lists through `load_project_rule_lists` and its default compiler, which compiles the dispatch list because
# it has no bundle, as a load does.
LOAD_SCRIPT = """
import json
import sys
from pathlib import Path

from benchhand_contracts.models.cel.bundle_schema import RuleListKind
from benchhand_core.cel import CelHost
from benchhand_core.flow.cel import ScopeSlot
from benchhand_core.flow.project_lists import load_project_rule_lists
from benchhand_core.project.open import Opened, open_project

project = Path(sys.argv[1])
opened = open_project(project, init=True)
assert isinstance(opened, Opened), opened
host = CelHost({ScopeSlot(kind.value): f"rule_list.{kind.value}" for kind in RuleListKind})
lists = load_project_rule_lists(host, project, (project / "flow.toml").read_bytes())
assert sorted(kind.value for kind in lists) == ["dispatch"], sorted(lists)
loaded = lists[RuleListKind.dispatch]
assert loaded.compiled is not None
print(json.dumps({"compiled": loaded.compiled.model_dump(mode="json")}))
"""
PROJECT_FLOW = '[rules.dispatch]\npath = "rules/dispatch.cel.toml"\n'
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
    decoy: Path
    """The folder first on `PATH`, whose `benchhand-celcheck` fails."""
    system: Path
    """The folder of links to the system's programs, after the decoy on `PATH`."""
    selected: Path | None
    """The repository build `BENCHHAND_CELCHECK` selects, or None: no build is selected."""

    @property
    def bin(self) -> Path:
        return self.venv / "bin"

    @property
    def environ(self) -> dict[str, str]:
        """The decoy and the system folders on `PATH`, not the environment's `bin/`, whose programs run by their
        path; a home of its own and, for the reference, the build it selects: nothing of the caller's `PATH`,
        `PYTHONPATH`, `VIRTUAL_ENV`, `BENCHHAND_*` or `XDG_*`."""
        environ = {
            "PATH": f"{self.decoy}{os.pathsep}{self.system}",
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


@dataclass(frozen=True)
class Built:
    """What the smoke built: the host's wheels, the tool's wheel and sdist, and the repository build of the tool."""

    host: list[Path]
    wheel: Path
    sdist: Path
    tool: Path


def only(folder: Path, pattern: str) -> Path:
    """The one file of ``folder`` that ``pattern`` matches."""
    found = sorted(folder.glob(pattern))
    check(len(found) == 1, f"expected one {pattern} in {folder}, found {[path.name for path in found]}")
    return found[0]


def executable(wheel: Path) -> bytes:
    """The bytes of the ``benchhand-celcheck`` script that ``wheel`` installs."""
    with zipfile.ZipFile(wheel) as archive:
        names = [name for name in archive.namelist() if name.endswith(f".data/scripts/{DISTRIBUTION}")]
        check(len(names) == 1, f"{wheel.name} doesn't hold one {DISTRIBUTION} script: {names}")
        return archive.read(names[0])


def build_tool(scratch: Path) -> tuple[Path, Path]:
    """The tool's wheel and sdist from the checkout, once a wheel built from that sdist holds the same executable."""
    tool_dist, rebuilt = scratch / "celcheck", scratch / "celcheck-from-sdist"
    run(
        ["uv", "build", "--sdist", "--wheel", "--quiet", "--out-dir", tool_dist, CELCHECK],
        cwd=ROOT,
        seconds=BUILD_SECONDS,
    )
    wheel, sdist = only(tool_dist, "*.whl"), only(tool_dist, "*.tar.gz")
    run(["uv", "build", "--wheel", "--quiet", "--out-dir", rebuilt, sdist], cwd=ROOT, seconds=BUILD_SECONDS)
    again = only(rebuilt, "*.whl")
    check(again.name == wheel.name, f"the sdist's wheel is {again.name}, the checkout's {wheel.name}")
    check(
        executable(again) == executable(wheel),
        f"the {DISTRIBUTION} executable built from the sdist differs from the checkout's",
    )
    return wheel, sdist


def build(scratch: Path) -> Built:
    """Every build of the smoke. It also writes ``constraints.txt`` in ``scratch``: benchhand's third-party
    requirements as ``uv.lock`` pins them, so the installs hold what CI tested."""
    wheels = scratch / "wheels"
    export: list[str | Path] = [
        "uv",
        "export",
        "--frozen",
        "--quiet",
        "--package",
        "benchhand",
        "--no-emit-workspace",
        "--no-emit-package",
        DISTRIBUTION,  # a path source outside the workspace: the install takes the wheel built here
    ]
    export += ["--no-hashes", "--no-dev", "--no-annotate", "--output-file", scratch / "constraints.txt"]
    run(export, cwd=ROOT, seconds=RUN_SECONDS)
    wheel, sdist = build_tool(scratch)
    tool = scratch / "reference" / "benchhand-celcheck"
    for package in HOST_PACKAGES:
        run(
            ["uv", "build", "--wheel", "--quiet", "--out-dir", wheels, ROOT / package],
            cwd=ROOT,
            seconds=BUILD_SECONDS,
        )
    run(["task", "cel-tool", "--", tool], cwd=ROOT, seconds=BUILD_SECONDS)
    return Built(sorted(wheels.glob("*.whl")), wheel, sdist, tool)


# --- what the archives ship ---


def scan(folder: Path, scratch: Path) -> tuple[int, dict[str, str]]:
    """The scanner's exit code on the archives in ``folder``, in block mode, and the outputs it wrote. It writes them
    to a file of its own, so a control run adds no output, summary or annotation to the CI step."""
    outputs = scratch / f"{folder.name}.outputs"
    environ = {key: value for key, value in os.environ.items() if not key.startswith("GITHUB_")}
    environ |= {
        "CIWF_MODE": "block",
        "CIWF_DIST_DIR": str(folder),
        "GITHUB_OUTPUT": str(outputs),
        "PYTHONPATH": "",
    }
    try:
        done = subprocess.run(  # noqa: S603  (argv of our own, no shell)
            list(SCANNER),
            cwd=ROOT,
            env=environ,
            capture_output=True,
            text=True,
            check=False,
            timeout=BUILD_SECONDS,
        )
    except subprocess.TimeoutExpired as expired:
        msg = f"the package-contents scanner ran past {BUILD_SECONDS} s"
        raise SmokeFailure(msg) from expired
    found: dict[str, str] = {}
    text = outputs.read_text(encoding="utf-8") if outputs.is_file() else ""
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            found[key] = value
    if done.returncode not in (0, 1) or "results" not in found:
        msg = f"the package-contents scanner exited {done.returncode} without its results:\n{done.stdout}{done.stderr}"
        raise SmokeFailure(msg)
    return done.returncode, found


def denied(outputs: dict[str, str]) -> dict[str, list[str]]:
    """Each archive the scanner listed, with the paths it denied."""
    return {
        entry["package"]: [item["path"] for item in entry.get("denied", [])]
        for entry in json.loads(outputs["results"])
    }


def inject(archive: Path, into: Path) -> Path:
    """A copy of ``archive`` in ``into`` with an ``AGENTS.md`` added: at the wheel's root, or in the sdist's folder."""
    into.mkdir()
    copy = into / archive.name
    if archive.suffix == ".whl":
        shutil.copy(archive, copy)
        with zipfile.ZipFile(copy, "a") as wheel:
            wheel.writestr(INJECTED, "injected\n")
        return copy
    with tarfile.open(archive, "r:gz") as source, tarfile.open(copy, "w:gz") as target:
        members = source.getmembers()
        for member in members:
            target.addfile(member, source.extractfile(member) if member.isfile() else None)
        top = members[0].name.split("/")[0]
        data = b"injected\n"
        info = tarfile.TarInfo(f"{top}/{INJECTED}")
        info.size = len(data)
        target.addfile(info, io.BytesIO(data))
    return copy


def check_contents(built: Built, scratch: Path) -> None:
    """The scanner passes the wheel and the sdist, listing both, and fails a copy of each with an ``AGENTS.md``."""
    folder = scratch / "contents"
    folder.mkdir()
    for archive in (built.wheel, built.sdist):
        shutil.copy(archive, folder / archive.name)
    code, outputs = scan(folder, scratch)
    listed = denied(outputs)
    check(
        code == 0
        and outputs.get("verdict") == "pass"
        and listed == {built.wheel.name: [], built.sdist.name: []},
        f"the package-contents scanner didn't pass exactly the wheel and the sdist: exit {code}, {outputs}",
    )
    for archive in (built.wheel, built.sdist):
        injected = inject(archive, scratch / f"injected-{archive.name}")
        code, outputs = scan(injected.parent, scratch)
        paths = denied(outputs).get(archive.name, [])
        check(
            code == 1 and outputs.get("verdict") == "fail" and any(path.endswith(INJECTED) for path in paths),
            f"the package-contents scanner didn't fail {archive.name} with an {INJECTED} added: exit {code}, {outputs}",
        )


def system_folder(scratch: Path) -> Path:
    """A folder of links to each program of ``SYSTEM_FOLDERS`` but Go's, the first folder's where both have one."""
    folder = scratch / "system-bin"
    folder.mkdir()
    for source in SYSTEM_FOLDERS:
        if not source.is_dir():
            continue
        for program in sorted(source.iterdir()):
            link = folder / program.name
            if program.name not in GO_PROGRAMS and not link.is_symlink():
                link.symlink_to(program)
    return folder


def install(scratch: Path, name: str, wheels: list[Path], selected: Path | None, system: Path) -> Environment:
    """A fresh environment named ``name`` that holds ``wheels`` and, for the reference, selects ``selected``, with
    ``system`` (``system_folder``'s) on its ``PATH``. benchhand depends on ``benchhand-celcheck`` pinned to this folder's
    version (bhn-1nxul), so the install needs the tool's wheel among ``wheels``; the reference has it removed again, so
    that its lookup can only choose the selected build."""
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
    if selected is not None:
        run(
            ["uv", "pip", "uninstall", "--quiet", "--python", venv / "bin" / "python", DISTRIBUTION],
            cwd=scratch,
            seconds=RUN_SECONDS,
        )
    decoy = home / "decoy"
    decoy.mkdir()
    (decoy / DISTRIBUTION).write_text(DECOY, encoding="utf-8")
    (decoy / DISTRIBUTION).chmod(0o755)
    environment = Environment(name, venv, home, decoy, system, selected)
    found = shutil.which("go", path=environment.environ["PATH"])
    check(found is None, f"{name}: a Go toolchain is on the environment's PATH at {found}")
    return environment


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
    """The host's load of the sample project: the compile it ran and the bundle it wrote."""
    project = cwd / f"project-{environment.name}"
    (project / "rules").mkdir(parents=True)
    (project / "flow.toml").write_text(PROJECT_FLOW, encoding="utf-8")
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
    built = build(scratch)
    host = [path for path in built.host if not path.name.startswith("benchhand_celcheck-")]
    print(
        f"built: {built.wheel.name} and {built.sdist.name}, the same executable from the sdist, {len(host)} host"
        f" wheels, repository build {built.tool.name}"
    )
    check_contents(built, scratch)
    print(f"contents: the scanner passes both archives and fails each with an {INJECTED} added")
    system = system_folder(scratch)
    reference = install(scratch, "reference", [*host, built.wheel], built.tool, system)
    installed = install(scratch, "installed", [*host, built.wheel], None, system)
    work = scratch / "work"
    work.mkdir()
    check_installed_lookup(installed, reference, work)
    print(
        "lookup: with only a failing decoy on PATH, the installed environment chose the wheel's executable, which"
        " is the tool's pinned version"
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
    print("load: load_project_rule_lists compiled the sample project's list with its default compiler")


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
