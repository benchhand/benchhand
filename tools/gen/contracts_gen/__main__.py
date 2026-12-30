# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Command line: ``python -m contracts_gen {generate,check,validators,breaking,bump,lint-allowed,fixture-scopes}``
(`task contracts`)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .breaking import GitError, check_against, last_release_tag
from .bump import BumpGateError, check_bumps, default_base
from .emit import TypeSpecError, read_source
from .fixture_scopes import write_fixture_scopes
from .generate import drift, generate
from .history import HistoryError
from .lint import unexpected
from .normalise import NormaliseError
from .sources import CONTRACTS_DIR, REPO_ROOT, VALIDATORS_OUT
from .validators import ensure_validators, validators_are_current


def _generate(_args: argparse.Namespace) -> int:
    generate(REPO_ROOT)
    print("contracts: generated")
    return 0


def _check(_args: argparse.Namespace) -> int:
    lines = drift()
    if lines:
        print("contracts: generated files are out of date; run `task contracts`:", file=sys.stderr)
        print("\n".join(f"  {line}" for line in lines), file=sys.stderr)
        return 1
    print("contracts: generated files are up to date")
    return 0


def _validators(args: argparse.Namespace) -> int:
    if args.check:
        folder = Path(args.dir) if args.dir else REPO_ROOT / VALIDATORS_OUT
        if validators_are_current(folder):
            return 0
        print(
            f"contracts: the Ajv validators in {folder} are not those of the contracts as they are now: "
            "run `task contract-validators`",
            file=sys.stderr,
        )
        return 1
    folder = ensure_validators()
    print(f"contracts: the Ajv validators are current in {folder.relative_to(REPO_ROOT).as_posix()}/")
    return 0


def _breaking(args: argparse.Namespace) -> int:
    base = args.base or last_release_tag(REPO_ROOT)
    if base is None:
        print("contracts: no release tag reachable from HEAD; skipping the breaking-change check")
        return 0
    failed = False
    for report in check_against(REPO_ROOT, base):
        if report.allowed:
            continue
        failed = True
        print(
            f"{report.rel_path}: breaking change since {base} without an x-version bump that announces it "
            f"({report.old_version} -> {report.new_version}):",
            file=sys.stderr,
        )
        for change in report.changes:
            print(f"  {change.pointer or '/'}: {change.rule}: {change.detail}", file=sys.stderr)
    if not failed:
        print(f"contracts: no unannounced breaking change since {base}")
    return 1 if failed else 0


def _bump(args: argparse.Namespace) -> int:
    try:
        base = args.base or default_base(REPO_ROOT)
        source = read_source(REPO_ROOT / CONTRACTS_DIR)
        history = {
            rel_path: [entry.version for entry in entries] for rel_path, entries in source.history.items()
        }
        problems = check_bumps(REPO_ROOT, base, history)
    except (BumpGateError, GitError, TypeSpecError, NormaliseError, HistoryError) as error:
        print(f"contracts: version-bump gate can't run: {error}", file=sys.stderr)
        return 1
    for problem in problems:
        print(f"contracts: {problem}", file=sys.stderr)
    if not problems:
        print(f"contracts: every changed contract has the version bump and x-history entry it needs ({base})")
    return 1 if problems else 0


def _fixture_scopes(args: argparse.Namespace) -> int:
    folder = write_fixture_scopes(Path(args.folder))
    print(f"contracts: fixture scopes written to {folder}")
    return 0


def _lint_allowed(_args: argparse.Namespace) -> int:
    new, stale = unexpected(sys.stdin.read())
    for line in new:
        print(f"contracts: lint finding not in contracts_gen.lint.ALLOWED: {line}", file=sys.stderr)
    for line in stale:
        print(f"contracts: lint.ALLOWED lists a finding no longer reported: {line}", file=sys.stderr)
    if new or stale:
        return 1
    print("contracts: every kept lint finding is listed, with its reason")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="contracts_gen", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("generate", help="regenerate every output from contracts/").set_defaults(
        run=_generate
    )
    commands.add_parser("check", help="fail when the generated files differ from a fresh run").set_defaults(
        run=_check
    )
    validators = commands.add_parser(
        "validators",
        help="generate the Ajv validators the tests run into ui/shared/.validators/, unless they are current",
    )
    validators.add_argument(
        "--check", action="store_true", help="generate nothing: exit 1 when the validators are not current"
    )
    validators.add_argument(
        "--dir", help="with --check, the folder to check (default: ui/shared/.validators/)"
    )
    validators.set_defaults(run=_validators)
    breaking = commands.add_parser(
        "breaking", help="fail on a breaking change without a major x-version bump (a minor one on 0.x)"
    )
    breaking.add_argument("--base", help="git revision to compare with (default: the last v* tag)")
    breaking.set_defaults(run=_breaking)
    bump = commands.add_parser(
        "bump", help="fail on a changed contract without the x-version bump and x-history entry it needs"
    )
    bump.add_argument(
        "--base", help="git revision to compare with (default: origin/$GITHUB_BASE_REF or origin/main)"
    )
    bump.set_defaults(run=_bump)
    commands.add_parser(
        "lint-allowed", help="compare a `jsonschema lint --json` report on stdin with the kept findings"
    ).set_defaults(run=_lint_allowed)
    fixture = commands.add_parser(
        "fixture-scopes",
        help="write the test-only scopes of tests/fixtures/cel/test-scopes.yaml into a folder",
    )
    fixture.add_argument("folder", help="the folder to write into; the scopes land in its cel/ folder")
    fixture.set_defaults(run=_fixture_scopes)
    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
