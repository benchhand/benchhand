# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Two contract changes made in parallel merge with no conflict (bead bhn-3y56y).

Each branch adds a kernel inspect operation the way a contract pull request does: its input and output with their
union variants and the operation's name, an example of each, a finding code and a version note. The two branches
start from HEAD, in a bare clone that shares this repository's objects and writes none into it, and `git merge-tree` merges them. Only the
hand-written sources are edited: a pull request regenerates the generated files (`task contracts`), and a re-cut does
so again, so a conflict there is resolved by regeneration and never by hand.

The operations are of two families, one beside `interference` and one beside `joint_sweep`, as `provider/protocol.tsp`
asks a new definition to sit beside the operation it is grouped with. Two operations that insert at the same place
still touch the same lines.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
INSPECT = "contracts/provider/protocol/kernel/inspect.tsp"
KERNEL_CODES = "packages/benchhand-core/src/benchhand_core/codes/kernel.py"
NOTES = "docs/contract/versions/provider/protocol"


@dataclass(frozen=True)
class Operation:
    name: str  # snake_case, as `operation` holds it
    model: str  # the TypeSpec stem, Kernel<model>Input and Kernel<model>Output
    beside: str  # the existing operation it sits beside
    beside_model: str


CLEARANCE = Operation("pair_clearance", "PairClearance", "interference", "Interference")
REACH = Operation("joint_reach", "JointReach", "joint_sweep", "JointSweep")


def _git(
    cwd: Path, *args: str, check: bool = True, env: dict[str, str] | None = None, stdin: str | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=check,
        capture_output=True,
        text=True,
        input=stdin,
        timeout=60,
        env={**os.environ, **(env or {})},
    )


def _end(lines: list[str], start: int) -> int:
    """The line that closes the declaration or example starting at ``start``, at the margin."""
    return next(i for i in range(start, len(lines)) if lines[i] in ("}", ");"))


def _one(lines: list[str], line: str, start: int = 0) -> int:
    found = [i for i in range(start, len(lines)) if lines[i] == line]
    assert found, line
    return found[0]


def _insert(lines: list[str], at: int, insert: str) -> list[str]:
    return [*lines[:at], insert, *lines[at:]]


def _add_operation(text: str, op: Operation) -> str:
    """kernel/inspect.tsp with ``op``: its variants, its name in a refusal, its models and the example of its
    output, each after those of the operation it sits beside."""
    model_in, model_out = f"Kernel{op.model}Input", f"Kernel{op.model}Output"
    lines = text.split("\n")
    for union, variant in (("KernelInspectInput", model_in), ("KernelInspectOutput", model_out)):
        beside = _one(
            lines,
            f"  Kernel{op.beside_model}{variant.removeprefix(f'Kernel{op.model}')},",
            _one(lines, f"union {union} {{"),
        )
        lines = _insert(lines, beside + 1, f"  {variant},")
    lines = _insert(lines, _one(lines, f'    | "{op.beside}"') + 1, f'    | "{op.name}"')
    declarations = (
        (
            f"model Kernel{op.beside_model}Input {{",
            f'model {model_in} {{\n  operation: "{op.name}";\n  ...KernelVersionGeometry;\n}}',
        ),
        (
            f"model Kernel{op.beside_model}Output {{",
            f'model {model_out} {{\n  operation: "{op.name}";\n  kernel: KernelIdentity;\n}}',
        ),
    )
    for first, declaration in declarations:
        lines = _insert(lines, _end(lines, _one(lines, first)) + 1, f"\n/** A {op.name} */\n{declaration}")
    examples = [
        i
        for i in range(len(lines) - 1)
        if lines[i] == "@@example(" and lines[i + 1] == f"  Kernel{op.beside_model}Output,"
    ]
    example = (
        f'@@example({model_out}, #{{ operation: "{op.name}", kernel: #{{ name: "build123d", version: "0.9.1" }} }});'
    )
    lines = _insert(lines, _end(lines, examples[-1]) + 1, f"\n{example}")
    return "\n".join(lines)


def _add_code(text: str, code: str) -> str:
    """codes/kernel.py with ``code`` after the last code that sorts before it."""
    lines = text.split("\n")
    entries = [i for i, line in enumerate(lines) if line.startswith('    "kernel.')]
    before = [i for i in entries if lines[i].split('"')[1] < code]
    at = (before[-1] if before else entries[0] - 1) + 1
    return "\n".join([*lines[:at], f'    "{code}": "a synthetic code of a parallel change",', *lines[at:]])


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """A bare clone of this repository that shares its objects, so the test writes none into it."""
    target = tmp_path / "clone.git"
    _git(tmp_path, "clone", "-q", "--bare", "--shared", str(REPO_ROOT), str(target))
    return target


def _branch(clone: Path, base: str, op: Operation, code: str) -> str:
    """A commit on ``base`` that adds ``op``, ``code`` and a version note, written with plumbing: its id."""
    changed = {
        INSPECT: _add_operation(_git(clone, "show", f"{base}:{INSPECT}").stdout, op),
        KERNEL_CODES: _add_code(_git(clone, "show", f"{base}:{KERNEL_CODES}").stdout, code),
        f"{NOTES}/{op.name}.md": f"# `provider/protocol` 2.1.0: {op.name}\n\n`provider/protocol` 2.1.0 adds `{op.name}`.\n",
    }
    index = {"GIT_INDEX_FILE": str(clone / f"index-{op.name}")}
    _git(clone, "read-tree", base, env=index)
    for path, text in changed.items():
        blob = _git(clone, "hash-object", "-w", "--stdin", stdin=text).stdout.strip()
        _git(clone, "update-index", "--add", "--cacheinfo", f"100644,{blob},{path}", env=index)
    tree = _git(clone, "write-tree", env=index).stdout.strip()
    return _git(clone, "commit-tree", tree, "-p", base, "-m", op.name).stdout.strip()


def test_two_kernel_operations_added_in_parallel_merge_with_no_conflict(clone: Path) -> None:
    """The owner's acceptance for bhn-3y56y: contract pull requests stop colliding. A change that brings a shared
    line back fails here before it merges."""
    base = _git(REPO_ROOT, "rev-parse", "HEAD").stdout.strip()
    first = _branch(clone, base, CLEARANCE, "kernel.pair_clearance_unknown")
    second = _branch(clone, base, REACH, "kernel.joint_reach_unknown")
    merged = _git(clone, "merge-tree", "--write-tree", "--name-only", first, second, check=False)
    assert merged.returncode == 0, merged.stdout
    tree = merged.stdout.split("\n")[0]
    inspect = _git(clone, "show", f"{tree}:{INSPECT}").stdout
    for op in (CLEARANCE, REACH):
        assert f"  Kernel{op.model}Input," in inspect
        assert f"model Kernel{op.model}Output {{" in inspect
        assert f'@@example(Kernel{op.model}Output, #{{ operation: "{op.name}"' in inspect
        assert _git(clone, "cat-file", "-e", f"{tree}:{NOTES}/{op.name}.md", check=False).returncode == 0
    codes = _git(clone, "show", f"{tree}:{KERNEL_CODES}").stdout
    assert '"kernel.pair_clearance_unknown"' in codes
    assert '"kernel.joint_reach_unknown"' in codes
