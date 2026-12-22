# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Nothing tracked can run the TypeSpec compiler's package download.

``contracts/osv-scanner.toml`` ignores the tar advisories in the contracts lockfile because the only code that
calls tar is ``@typespec/compiler``'s package download. ``tsp install`` and ``tsp init`` run it
(``core/cli/cli.js:272``, ``init/init.js:83``, both through ``install/install.js:61``); ``tsp compile`` and the
``compile()`` API don't. The ignore is honest only while nothing here runs those entry points, so this test scans
every tracked text file, whatever its type, and fails when one does.

The guard is a literal accident check under the single-user threat model (003 FR-063), not a defence against a
writer who means to evade it. It matches the text of a command, so it does not trace variables or build
strings: ``[str(contracts_dir / TSP), "init"]``, with ``TSP`` a path constant, gets past it, and so does a command
built at run time or split over more than 80 characters."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

# Files that may name the forbidden commands: the ignore list that explains them, this test, prose, and the
# generated reference docs.
EXCLUDED = re.compile(
    r"^(?:contracts/osv-scanner\.toml|tests/test_tsp_install_guard\.py|docs/contract/generated/.*|.*\.md)$"
)

# `tsp` as a command word: bare, quoted, or the end of a path (`.bin/tsp`, `cmd/tsp.js`, `tsp.cmd`), but not
# `main.tsp`, `tsp-output` or `@typespec/tsp`.
TSP = r"(?<![\w.@-])(?:[\w.{}~/\\-]*[/\\])?tsp(?:\.js|\.cmd)?(?=[\s\"',;&|)\]]|$)"
SUBCOMMAND = r"(?<![\w./-])[\"']?(?:install|init)[\"']?(?![\w./-])"
# `tsp` then, in the same statement (no `;`, `&`, `|` or newline between), `install` or `init` as a token, quoted
# or not: `pnpm exec "tsp" install`, `tsp --pretty init`.
SHELL_RUN = re.compile(rf"{TSP}[\"']?[^;&|\n]{{0,80}}?{SUBCOMMAND}")
# The same as an argv list, which may wrap lines: `["tsp", "install"]`.
ARGV_RUN = re.compile(rf"{TSP}[\"']?\s*,\s*[\"'](?:install|init)[\"']")
# The CLI entry point, which a script can run under any subcommand.
CLI_ENTRY = re.compile(r"cmd/tsp(?:\.js)?(?![\w-])")
# The compiler's installer, reachable without the CLI.
INSTALLER_API = re.compile(
    r"installTypeSpecDependencies|downloadAndExtractPackage|downloadPackageVersion|npm-package-download"
    r"|@typespec/compiler/(?:dist/src/)?(?:install|init)(?![\w-])"
)
# Policy, not a download: the CLI rejects a bare `tsp`, but a command that says it is a mistake. Only where
# commands live; in prose and strings the word is just a name.
COMMAND_FILE = re.compile(r"(?:^|/)mise\.toml$|\.(?:sh|yml|yaml)$")
BARE_TSP = re.compile(rf"^\s*(?:[-\w]+\s+)*{TSP}\s*(?:[;&|)]|$)", re.MULTILINE)


def installer_runs(text: str) -> list[str]:
    """What in ``text`` can run the compiler's package download."""
    joined = text.replace("\\\n", " ")
    return [
        f"{match.group(0).strip()!r}"
        for pattern in (SHELL_RUN, ARGV_RUN, CLI_ENTRY, INSTALLER_API)
        for match in pattern.finditer(joined)
    ]


def violations(path: str, text: str) -> list[str]:
    """What in ``text`` runs the compiler's package download, or ``tsp`` with no subcommand."""
    found = installer_runs(text)
    if COMMAND_FILE.search(path):
        code = "\n".join(
            line for line in text.replace("\\\n", " ").splitlines() if not line.lstrip().startswith("#")
        )
        found += [f"bare {match.group(0).strip()!r}" for match in BARE_TSP.finditer(code)]
    if path.endswith("package.json"):
        found += script_violations(text)
    return found


def script_violations(text: str) -> list[str]:
    """The ``package.json`` scripts that run the package download or ``tsp`` with no subcommand, matched on the
    decoded commands: raw JSON escapes a quote as ``\\"``, which hides ``pnpm exec "tsp" init``."""
    try:
        scripts = json.loads(text).get("scripts", {})
    except (json.JSONDecodeError, AttributeError):
        return []
    found: list[str] = []
    for value in map(str, scripts.values()):
        found += [f"script {run}" for run in installer_runs(value)]
        found += [f"bare script {value!r}" for _ in BARE_TSP.finditer(value)]
    return found


def scan(root: Path, paths: list[str]) -> dict[str, list[str]]:
    """The violations of each of ``paths`` (relative to ``root``) that is a text file and not excluded."""
    offenders: dict[str, list[str]] = {}
    for name in paths:
        if EXCLUDED.match(name):
            continue
        data = (root / name).read_bytes()
        if b"\0" in data:
            continue
        if found := violations(name, data.decode("utf-8", errors="replace")):
            offenders[name] = found
    return offenders


def tracked_files() -> list[str]:
    listing = subprocess.run(
        ["git", "ls-files", "-z"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout
    return [name for name in listing.split("\0") if name and (REPO_ROOT / name).is_file()]


def write(root: Path, path: str, text: str) -> None:
    (root / path).parent.mkdir(parents=True, exist_ok=True)
    (root / path).write_text(text, encoding="utf-8")


REGRESSIONS = {
    "quoted tsp after pnpm exec": ("Taskfile.yml", 'build:\n    pnpm exec "tsp" install\n'),
    "node on the CLI entry point": (
        "scripts/setup.sh",
        "node node_modules/@typespec/compiler/cmd/tsp.js install\n",
    ),
    "python argv": ("tools/setup.py", 'subprocess.run(["tsp","install"], check=True)\n'),
    "python argv across lines": ("tools/setup.py", 'run([\n    "tsp",\n    "init",\n])\n'),
    "mjs calling the installer": (
        "contracts/scripts/prepare.mjs",
        'import { installTypeSpecDependencies } from "@typespec/compiler";\n'
        "await installTypeSpecDependencies(host, { directory: '.' });\n",
    ),
    "mjs importing the download": (
        "contracts/scripts/prepare.mjs",
        'import { downloadAndExtractPackage } from "@typespec/compiler/dist/src/install/install.js";\n',
    ),
    "specify shell script": (
        ".specify/scripts/bash/setup.sh",
        "#!/usr/bin/env bash\ncd contracts && npx tsp init\n",
    ),
    "continued shell line": ("Taskfile.yml", "build:\n    pnpm exec tsp \\\n      install\n"),
    "workflow step": (".github/workflows/ci.yml", "      - run: pnpm --dir contracts exec tsp install\n"),
    "package.json script": ("contracts/package.json", '{"scripts": {"prepare": "tsp"}}\n'),
    "package.json script with an escaped quote": (
        "contracts/package.json",
        '{"scripts": {"prepare": "pnpm exec \\"tsp\\" init"}}\n',
    ),
    "test file": ("tests/helper.py", 'COMMAND = ["tsp", "install"]\n'),
}


@pytest.mark.parametrize(("path", "text"), REGRESSIONS.values(), ids=REGRESSIONS.keys())
def test_a_file_that_can_run_the_package_download_is_flagged(path: str, text: str, tmp_path: Path) -> None:
    write(tmp_path, path, text)
    assert scan(tmp_path, [path]).get(path)


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("Taskfile.yml", "build:\n    ../node_modules/.bin/tsp compile . --warn-as-error\n"),
        ("Taskfile.yml", 'fmt:\n    tsp format --check "**/*.tsp"\n'),
        ("Taskfile.yml", "for tool in tsp jsonschema; do\n"),
        ("Taskfile.yml", "build:\n    ls contracts/tsp-output\n"),
        ("tools/emit.py", 'raise Error(f"{tsp} not found: run `pnpm install`")\n'),
        ("tools/emit.py", 'command = [str(tsp), "compile", ".", "--output-dir", "out"]\n'),
        ("contracts/scripts/declarations.mjs", 'import { compile } from "@typespec/compiler";\n'),
        ("notes.txt", "node main.tsp\n"),
    ],
)
def test_a_file_that_compiles_formats_or_only_names_the_tool_is_not_flagged(
    path: str, text: str, tmp_path: Path
) -> None:
    write(tmp_path, path, text)
    assert scan(tmp_path, [path]) == {}


def test_the_excluded_files_may_name_the_commands(tmp_path: Path) -> None:
    paths = ["contracts/osv-scanner.toml", "docs/contract/generated/x.txt", "docs/notes.md"]
    for path in paths:
        write(tmp_path, path, "tsp install\n")
    assert scan(tmp_path, paths) == {}


def test_a_binary_file_is_skipped(tmp_path: Path) -> None:
    (tmp_path / "blob.bin").write_bytes(b"\0tsp install")
    assert scan(tmp_path, ["blob.bin"]) == {}


def test_the_checkout_has_files_to_scan() -> None:
    tracked = set(tracked_files())
    assert {
        "Taskfile.yml",
        "mise.toml",
        "contracts/package.json",
        "contracts/scripts/declarations.mjs",
    } <= tracked
    assert any(name.startswith(".specify/") for name in tracked)


def test_no_tracked_file_can_run_tsp_install_or_tsp_init() -> None:
    offenders = scan(REPO_ROOT, tracked_files())
    assert not offenders, (
        "These tracked files can run `tsp install` or `tsp init`, the compiler's package download through tar, "
        "or run a bare `tsp` (the CLI rejects it; banned as policy so a missing subcommand is never a "
        "silent install). contracts/osv-scanner.toml ignores tar's advisories on the grounds that nothing "
        f"does: {offenders}"
    )
