# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""`python -m release_gate <command>`: the gate, and the steps the release workflows run (docs/release/)."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path

from . import dist, gate, inventory, provenance, published, pypi
from .tags import parse_tag


def _gate(args: argparse.Namespace) -> int:
    if args.commands_only and args.full:
        print(
            "release-gate: --commands-only and --full conflict: commands-only runs no scenario",
            file=sys.stderr,
        )
        return 2
    if not args.commands_only and args.tag is None:
        print("release-gate: full mode needs --tag (rc/vX.Y.Z-rc.N or vX.Y.Z)", file=sys.stderr)
        return 2
    try:
        config = tomllib.loads(args.config.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as err:
        print(f"release-gate: {args.config}: {err}", file=sys.stderr)
        return 2
    results = gate.run_gate(
        config,
        gate.run_process,
        args.evidence,
        commands_only=args.commands_only,
        tag=args.tag,
        full=args.full,
    )
    print(json.dumps([asdict(r) for r in results], indent=2) if args.json else gate.render_markdown(results))
    return gate.exit_code(results)


def _check_config(args: argparse.Namespace) -> int:
    """Run the gate's two items that run no command: the trusted commands are configured, and the tag names a
    configured candidate with its metadata. Any result but a pass exits 1."""
    try:
        config = tomllib.loads(args.config.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as err:
        print(f"release-gate: {args.config}: {err}", file=sys.stderr)
        return 1
    results = [gate.check_commands_configured(config), gate.check_candidate(config, args.tag)]
    for result in results:
        print(f"{result.id} {result.status} {result.evidence}")
    return 0 if all(result.status == gate.PASS for result in results) else 1


def _inventory(args: argparse.Namespace) -> int:
    """The behaviour inventory check (release_gate.inventory): exit 0, 1 with the failing rows, 2 when it can't tell."""
    code, text = inventory.report(args.root.resolve())
    print(text)
    return code


def _tag(args: argparse.Namespace) -> int:
    """Print the tag's kind and versions as `key=value` lines, the form GITHUB_OUTPUT reads."""
    try:
        tag = parse_tag(args.name)
    except ValueError as err:
        print(f"release-gate: {err}", file=sys.stderr)
        return 1
    print(
        f"tag={tag.name}\nkind={tag.kind}\nbase={tag.base}\nversion={tag.python_version}\n"
        f"prerelease={str(tag.prerelease).lower()}"
    )
    return 0


def _stamp(args: argparse.Namespace) -> int:
    try:
        written = dist.stamp(args.root, args.version)
    except ValueError as err:
        print(f"release-gate: {err}", file=sys.stderr)
        return 1
    for path in written:
        print(f"stamped {args.version}: {path.relative_to(args.root)}")
    return 0


RUNTIME_CHILD = "RELEASE_GATE_RUNTIME_CHILD"
"""Set in the ``uv run`` child of ``check-dist``, which must not start another."""


def _in_workspace(args: argparse.Namespace) -> int:
    """``check-dist`` again, under ``uv run`` in the workspace at ``args.root``, where the FreeCAD lock's runtime
    parser (``benchhand_core``) imports. The release workflow calls ``check-dist`` with a bare ``python3``."""
    uv = shutil.which("uv")
    if uv is None or os.environ.get(RUNTIME_CHILD):
        print(
            "release-gate: benchhand_core doesn't import, so the FreeCAD lock can't be read", file=sys.stderr
        )
        return 1
    root = args.root.resolve()
    command = [uv, "run", "--frozen", "--package", "benchhand-core", "python", "-m", "release_gate"]
    command += ["check-dist", str(args.dist.resolve()), args.version, "--root", str(root)]
    env = {**os.environ, RUNTIME_CHILD: "1", "PYTHONPATH": str(root / "tools" / "release")}
    return subprocess.run(command, cwd=root, env=env, check=False).returncode  # noqa: S603 - a fixed argv


def _check_dist(args: argparse.Namespace) -> int:
    freecad = (args.root / dist.CORE_SOURCE / dist.FREECAD_BUILTIN / dist.MANIFEST_FILE).is_file()
    # Each PyPI project built from a folder of its own (benchhand-flatmat among them) is in `dist` at its own version.
    own = {
        source.project: source.version
        for source in pypi.inventory(args.root)
        if source.kind == pypi.OWN and source.version is not None
    }
    providers = _own_providers(args.root, own)
    packages = set(dist.workspace_packages(args.root))
    # The kernel providers' manifests and locks ship in the benchhand-kernel wheel (spec 016, FR-063), on a tree
    # that has them, as the stamp stamps them.
    kernel = any(
        (args.root / dist.KERNEL_MANIFESTS / f"{name}.toml").is_file() for name in dist.KERNEL_PROVIDERS
    )
    if (freecad or providers or kernel) and importlib.util.find_spec("benchhand_core") is None:
        return _in_workspace(args)
    problems = dist.check_dist(args.dist, args.version, packages, own, pypi.WHEEL_PLATFORMS)
    if freecad:
        problems += dist.check_freecad_dist(args.dist, args.version)
    if kernel:
        problems += dist.check_kernel_dist(args.dist, args.version)
    problems += _own_provider_problems(args, providers, own)
    for problem in problems:
        print(f"release-gate: {problem}", file=sys.stderr)
    if not problems:
        print(f"dist: one wheel and one sdist of each of {len(packages) + len(own)} packages, as stamped")
    return 1 if problems else 0


def _own_providers(root: Path, own: dict[str, str]) -> list[dist.OwnProvider]:
    """The built-in providers of ``OWN_PROVIDERS`` that ``check-dist`` checks: each whose built-in manifest is in the
    source, and, on a tree whose benchhand-core holds the built-in providers' package, each whose distribution is a
    PyPI project of its own there, whose manifest and lock must then be there too. A provider whose project has no
    package on this tree, and no manifest, isn't in the release (#1082)."""
    ships = (root / dist.CORE_SOURCE / dist.BUILTIN_PACKAGE).is_dir()
    return [
        provider
        for provider in dist.OWN_PROVIDERS
        if (ships and provider.project in own)
        or (root / dist.CORE_SOURCE / provider.builtin / dist.MANIFEST_FILE).is_file()
    ]


def _own_provider_problems(
    args: argparse.Namespace, providers: list[dist.OwnProvider], own: dict[str, str]
) -> list[str]:
    """What is wrong with each built-in provider of ``providers`` in the dist: refused when its distribution is no
    PyPI project of its own on the tree, so nothing gives its lock's own pin, and when its project is there but its
    built-in manifest or lock isn't in the source, so an installed host couldn't discover it."""
    problems = []
    for provider in providers:
        if provider.project not in own:
            problems.append(
                f"{provider.folder}: no {provider.project} project for the {provider.name} lock to pin"
            )
            continue
        for name in (dist.MANIFEST_FILE, dist.OWN_LOCK_FILE):
            path = dist.CORE_SOURCE / provider.builtin / name
            if not (args.root / path).is_file():
                problems.append(f"{path}: missing, but the {provider.project} project is on the tree")
        problems += dist.check_own_dist(args.dist, args.version, own[provider.project], provider)
    return problems


def _report(problems: list[str], done: str) -> int:
    for problem in problems:
        print(f"release-gate: {problem}", file=sys.stderr)
    if not problems:
        print(done)
    return 1 if problems else 0


def _check_pypi(args: argparse.Namespace) -> int:
    problems = pypi.check_pypi(args.dist, args.version, args.root, complete=args.complete)
    every = "every PyPI project of benchhand, each with its sdist and wheels" if args.complete else "files"
    return _report(
        problems, f"pypi: {args.dist} holds {every}, each a wheel or sdist of a benchhand PyPI project"
    )


def _pypi_inventory(args: argparse.Namespace) -> int:
    """Print `<project> <kind> <folder>` for each PyPI project: kind workspace, own, build-only or
    none. The tag builds build the `own` ones from their folders."""
    for source in pypi.inventory(args.root):
        print(f"{source.project} {source.kind} {source.folder.as_posix()}")
    return 0


def _wheel_platforms(args: argparse.Namespace) -> int:
    """Print each platform `project` ships a wheel for, one per line (pypi.WHEEL_PLATFORMS); nothing for a project
    that builds one wheel on the building host."""
    for platform in pypi.WHEEL_PLATFORMS.get(args.project, {}):
        print(platform)
    return 0


def _pypi_plan(args: argparse.Namespace) -> int:
    """Copy into `out` the built files PyPI lacks; write nothing when any file conflicts or PyPI can't be asked."""
    try:
        found = pypi.plan(args.dist, pypi.json_api(args.index))
    except (RuntimeError, ValueError) as err:
        print(f"release-gate: {err}; nothing goes to PyPI", file=sys.stderr)
        return 1
    if found.problems:
        return _report([*found.problems, "nothing goes to PyPI"], "")
    args.out.mkdir()
    for path in found.upload:
        shutil.copy2(path, args.out / path.name)
    for path in found.present:
        print(f"pypi: {path.name} is already on PyPI with the same sha256")
    print(f"pypi: {len(found.upload)} file(s) to upload, {len(found.present)} already there")
    return 0


def _check_published(args: argparse.Namespace) -> int:
    """Exit 1 when a project of its own would build other bytes than PyPI holds for its version, or when a build or
    PyPI can't be asked: a check that couldn't run never passes."""
    try:
        checked, problems = published.check(args.root, pypi.json_api(), published.build_project)
    except (RuntimeError, ValueError) as err:
        print(f"release-gate: {err}", file=sys.stderr)
        return 1
    return _report(
        problems,
        f"published: the {checked} project(s) of their own build here no other bytes than PyPI holds for their version; "
        "an early warning, not proof: the release build's pypi-plan stays the check of record",
    )


def _pypi_confirm(args: argparse.Namespace) -> int:
    try:
        problems = pypi.confirm(args.dist, pypi.json_api(args.index))
    except (RuntimeError, ValueError) as err:
        problems = [str(err)]
    return _report(problems, f"pypi: PyPI holds exactly the files of {args.dist}, byte for byte")


def _check_stable(args: argparse.Namespace) -> int:
    try:
        candidate = provenance.check_stable(args.tag, args.repo, args.sha)
    except (RuntimeError, ValueError) as err:
        print(f"release-gate: {err}", file=sys.stderr)
        return 1
    print(
        f"{args.tag} is proved by {candidate}: same tree, and its push run of "
        f"{provenance.candidate_workflow_names()} passed"
    )
    return 0


def _check_tag_target(args: argparse.Namespace) -> int:
    try:
        provenance.check_tag_target(args.tag, args.repo, args.sha)
    except (RuntimeError, ValueError) as err:
        print(f"release-gate: {err}", file=sys.stderr)
        return 1
    print(f"{args.tag} still points at {args.sha}")
    return 0


def _check_rulesets(args: argparse.Namespace) -> int:
    """Exit 0 when a known-safe tag ruleset protects the release tags, 1 when none does, 2 when unreadable."""
    results = gate.tag_ruleset_results(gate.run_process, args.repo)
    print(gate.render_markdown(results))
    return gate.exit_code(results)


def _pypi_commands(commands: argparse._SubParsersAction) -> None:
    check = commands.add_parser("check-pypi", help="every built file belongs to a benchhand PyPI project")
    check.add_argument("dist", type=Path)
    check.add_argument("version")
    check.add_argument("--root", type=Path, default=gate.REPO_ROOT)
    check.add_argument("--complete", action="store_true", help="every PyPI project must be there too")
    check.set_defaults(handler=_check_pypi)

    listed = commands.add_parser("pypi-inventory", help="each PyPI project and where its package comes from")
    listed.add_argument("--root", type=Path, default=gate.REPO_ROOT)
    listed.set_defaults(handler=_pypi_inventory)

    platforms = commands.add_parser("wheel-platforms", help="each platform a PyPI project ships a wheel for")
    platforms.add_argument("project", choices=sorted(pypi.PROJECTS))
    platforms.set_defaults(handler=_wheel_platforms)

    planned = commands.add_parser("pypi-plan", help="copy the built files PyPI lacks; stop on any conflict")
    planned.add_argument("dist", type=Path)
    planned.add_argument("out", type=Path, help="a new directory for the files to upload")
    planned.add_argument("--index", default=pypi.JSON_API, help="PyPI's JSON API")
    planned.set_defaults(handler=_pypi_plan)

    changed = commands.add_parser(
        "check-published",
        help="each project of its own builds the bytes PyPI holds for its version, or has a new version",
    )
    changed.add_argument("--root", type=Path, default=gate.REPO_ROOT)
    changed.set_defaults(handler=_check_published)

    confirmed = commands.add_parser("pypi-confirm", help="PyPI holds exactly the built files")
    confirmed.add_argument("dist", type=Path)
    confirmed.add_argument("--index", default=pypi.JSON_API, help="PyPI's JSON API")
    confirmed.set_defaults(handler=_pypi_confirm)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="release_gate", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("gate", help="run the release-readiness gate")
    run.add_argument("--config", type=Path, default=gate.CONFIG)
    run.add_argument("--evidence", type=Path, default=gate.EVIDENCE, help="the owner's recorded sign-offs")
    run.add_argument("--json", action="store_true", help="print JSON instead of a table")
    run.add_argument("--commands-only", action="store_true", help="skip the tracker and sign-off items (CI)")
    run.add_argument(
        "--full",
        action="store_true",
        help="run every covered candidate's acceptance and owner scenario, as a stable tag does",
    )
    run.add_argument("--tag", help="the tag the run is for: rc/vX.Y.Z-rc.N or vX.Y.Z")
    run.set_defaults(handler=_gate)

    configured = commands.add_parser(
        "check-config", help="the trusted commands and the tag's candidate are configured; runs no command"
    )
    configured.add_argument("tag", help="rc/vX.Y.Z-rc.N or vX.Y.Z")
    configured.add_argument("--config", type=Path, default=gate.CONFIG)
    configured.set_defaults(handler=_check_config)

    checked = commands.add_parser(
        "inventory",
        help="every test module in scope has one behaviour-inventory row, and every row's module exists",
    )
    checked.add_argument("--root", type=Path, default=gate.REPO_ROOT)
    checked.set_defaults(handler=_inventory)

    tag = commands.add_parser("tag", help="print a release tag's kind and versions")
    tag.add_argument("name")
    tag.set_defaults(handler=_tag)

    stamp = commands.add_parser("stamp", help="stamp a version into the workspace packages")
    stamp.add_argument("version")
    stamp.add_argument("--root", type=Path, default=gate.REPO_ROOT)
    stamp.set_defaults(handler=_stamp)

    check = commands.add_parser("check-dist", help="check the built wheels and sdists")
    check.add_argument("dist", type=Path)
    check.add_argument("version")
    check.add_argument("--root", type=Path, default=gate.REPO_ROOT)
    check.set_defaults(handler=_check_dist)

    _pypi_commands(commands)

    stable = commands.add_parser("check-stable", help="a stable tag needs a passed candidate with its tree")
    stable.add_argument("tag")
    stable.add_argument("--repo", required=True, help="owner/name")
    stable.add_argument("--sha", required=True, help="the commit the workflow runs on")
    stable.set_defaults(handler=_check_stable)

    target = commands.add_parser("check-tag-target", help="the tag still points at the validated commit")
    target.add_argument("tag")
    target.add_argument("--repo", required=True, help="owner/name")
    target.add_argument("--sha", required=True, help="the commit the release run validated and built")
    target.set_defaults(handler=_check_tag_target)

    protected = commands.add_parser(
        "check-rulesets", help="a tag ruleset nobody can bypass protects the tags"
    )
    protected.add_argument("--repo", required=True, help="owner/name")
    protected.set_defaults(handler=_check_rulesets)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    return args.handler(args)
