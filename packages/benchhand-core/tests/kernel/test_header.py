# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The host's reading of a part's inline script header (spec 016, FR-008, FR-010, FR-072; bead bhn-75lt9).

No kernel is installed in this environment, so every case here also shows the parser needs none. The two
``test_scriptenv.py`` cases of the prototype are ported by name."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from benchhand_contracts.models.provider.protocol_schema import KernelName
from benchhand_core.kernel import header
from benchhand_core.kernel.header import HeaderRefused, PartHeader
from benchhand_core.providers.environments.key import ResolvedDistribution
from benchhand_core.providers.environments.lock import parse_resolved_set
from repo_support import CHECKOUT

REPO_ROOT = CHECKOUT
BUILD123D_LOCK = REPO_ROOT / "providers" / "kernel" / "manifests" / "locks" / "kernel-build123d.txt"
CADQUERY_LOCK = REPO_ROOT / "providers" / "kernel" / "manifests" / "locks" / "kernel-cadquery.txt"
PATH = "parts/TST-0001/model.py"

HEADER = """#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#     "cadquery==2.8.0",
#     "cadquery-ocp==7.9.3.1.1",
#     "PyYAML>=6.0",
# ]
# ///
\"\"\"A model.\"\"\"
"""
BUILD123D_HEADER = """# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = ["build123d==0.14.0", "cadquery-ocp-novtk==8.0.1.1.0"]
# ///
"""


LINUX = header.TargetEnvironment("3.12.7", "linux-x86_64")
WINDOWS = header.TargetEnvironment("3.12.7", "win-amd64")


def _locked(lock: Path) -> tuple[ResolvedDistribution, ...]:
    return parse_resolved_set(lock.read_text(encoding="utf-8"), default_index="https://pypi.org/simple")


def _messages(part: PartHeader, target: header.TargetEnvironment, lock: Path = BUILD123D_LOCK) -> list[str]:
    found = header.incompatibilities(part, target, _locked(lock))
    assert {(each.code, each.severity.value, each.path, each.subject) for each in found} <= {
        ("kernel.header_incompatible", "error", part.path, part.pn)
    }
    return [each.message.removeprefix(f"{part.path}: ") for each in found]


def _part(text: str, pn: str = "TST-0001") -> PartHeader:
    return PartHeader(pn, f"parts/{pn}/model.py", header.parse_header(text, f"parts/{pn}/model.py"))


@pytest.mark.parametrize(
    ("text", "blocks"),
    [("print('no header')\n", 0), (HEADER + HEADER, 2)],
    ids=["no block", "two blocks"],
)
def test_a_script_without_one_header_block_is_rejected(text: str, blocks: int) -> None:
    with pytest.raises(HeaderRefused) as refused:
        header.parse_header(text, PATH)

    finding = refused.value.finding
    assert (finding.code, finding.severity.value, finding.path) == ("kernel.header_invalid", "error", PATH)
    assert finding.message == (
        f"{PATH}: it holds {blocks} `# /// script` blocks, and a part needs exactly one"
    )


def test_pins_and_dependency_names_come_from_the_header() -> None:
    parsed = header.parse_header(HEADER, PATH)

    assert parsed.pinned("cadquery_ocp") == "7.9.3.1.1"
    assert parsed.dependency_names() == {"cadquery", "cadquery-ocp", "pyyaml"}
    assert (parsed.requires_python, parsed.kernel) == (">=3.12,<3.13", KernelName.cadquery)
    with pytest.raises(ValueError, match="pyyaml is not an exact pin: >=6.0"):
        parsed.pinned("pyyaml")  # a range, not a pin
    with pytest.raises(ValueError, match="numpy is not a dependency"):
        parsed.pinned("numpy")


def _block(*lines: str) -> str:
    return "# /// script\n" + "".join(f"# {line}\n" for line in lines) + "# ///\n"


PYTHON = 'requires-python = ">=3.12,<3.13"'


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (_block(PYTHON, 'dependencies = ["pyyaml>=6.0"]'), "its dependencies name neither kernel"),
        (
            _block(PYTHON, 'dependencies = ["cadquery==2.8.0", "build123d==0.14.0"]'),
            "its dependencies name both kernels",
        ),
        ("# /// script\n# dependencies = [\n# ///\n", "its script block isn't TOML"),
        (_block(PYTHON, 'dependencies = "build123d"'), "its `dependencies` isn't a list"),
        (
            _block('dependencies = ["build123d"]', "requires-python = 3"),
            "its `requires-python` isn't a string",
        ),
        # FR-008: a part pins one Python, so a header that declares none, or an empty one, names no interpreter
        (
            _block('dependencies = ["build123d==0.14.0"]'),
            "it declares no `requires-python`, and a part pins one Python",
        ),
        (
            _block('requires-python = ""', 'dependencies = ["build123d==0.14.0"]'),
            "its `requires-python` is empty, and a part pins one Python",
        ),
        (
            _block('requires-python = "3.12"', 'dependencies = ["build123d==0.14.0"]'),
            "its `requires-python` '3.12' isn't a PEP 440 specifier",
        ),
        (_block(PYTHON, 'dependencies = ["==1.0"]'), "its dependency '==1.0' isn't a PEP 508 requirement"),
        (
            _block(PYTHON, 'dependencies = ["build123d==0.14.0", "numpy>=2 ; python_flavour == \'posix\'"]'),
            "its dependency \"numpy>=2 ; python_flavour == 'posix'\" isn't a PEP 508 requirement",
        ),
    ],
)
def test_a_header_that_names_no_single_kernel_or_isnt_well_formed_is_rejected_with_the_file(
    text: str, message: str
) -> None:
    with pytest.raises(HeaderRefused) as refused:
        header.parse_header(text, PATH)

    assert refused.value.finding.code == "kernel.header_invalid"
    assert refused.value.finding.message.startswith(f"{PATH}: {message}")


def test_the_header_is_read_from_the_file_once_and_a_file_it_cant_read_names_the_file(tmp_path: Path) -> None:
    model = tmp_path / "model.py"
    model.write_text(BUILD123D_HEADER + "def build(params): ...\n", encoding="utf-8")
    assert header.read_header(model, PATH).kernel is KernelName.build123d

    big = tmp_path / "big.py"
    big.write_bytes(BUILD123D_HEADER.encode() + b"#" * header.MAX_MODEL_BYTES)
    binary = tmp_path / "binary.py"
    binary.write_bytes(b"\xff\xfe")
    for file, message in (
        (big, f"{PATH}: it is over 1048576 bytes"),
        (binary, f"{PATH}: it isn't UTF-8 text"),
        (tmp_path / "absent.py", f"{PATH}: it can't be read: No such file or directory"),
    ):
        with pytest.raises(HeaderRefused) as refused:
            header.read_header(file, PATH)
        assert (refused.value.finding.code, refused.value.finding.path, refused.value.finding.message) == (
            "kernel.header_invalid",
            PATH,
            message,
        )


def _with(*extra: str) -> PartHeader:
    """The build123d header with ``extra`` dependencies after its two pins."""
    listed = "".join(f", {json.dumps(each)}" for each in extra)  # a JSON string is a TOML basic string
    pins = '"cadquery-ocp-novtk==8.0.1.1.0"'
    return _part(BUILD123D_HEADER.replace(pins, pins + listed))


def test_a_header_the_manifest_lock_does_not_satisfy_is_refused() -> None:
    locked = header.applied_lock(_locked(BUILD123D_LOCK), LINUX).entries
    assert (locked["build123d"].version, locked["cadquery-ocp-novtk"].version) == ("0.14.0", "8.0.1.1.0")
    # a part written before M3.19 moved the lock to build123d 0.14.0 still pins 0.13.0, and is refused
    wrong_pin = _part(BUILD123D_HEADER.replace("build123d==0.14.0", "build123d==0.13.0"))
    wrong_python = _part(BUILD123D_HEADER.replace(">=3.12,<3.13", ">=3.13"))
    other_kernel = _part(HEADER.replace('#     "PyYAML>=6.0",\n', ""))
    absent = _with("no-such-dist==1.0")

    assert [_messages(each, LINUX) for each in (wrong_pin, wrong_python, other_kernel, absent)] == [
        ["the header pins build123d==0.13.0 and the lock holds 0.14.0"],
        ["the header requires Python >=3.13 and the lock selects 3.12.7"],
        [
            "the header needs cadquery and the lock holds none for Python 3.12.7 on linux-x86_64",
            "the header needs cadquery-ocp and the lock holds none for Python 3.12.7 on linux-x86_64",
        ],
        ["the header needs no-such-dist and the lock holds none for Python 3.12.7 on linux-x86_64"],
    ]
    finding = header.incompatibilities(wrong_pin, LINUX, _locked(BUILD123D_LOCK))[0]
    assert (finding.code, finding.severity.value, finding.path, finding.subject) == (
        "kernel.header_incompatible",
        "error",
        "parts/TST-0001/model.py",
        "TST-0001",
    )


def test_a_pin_the_lock_holds_only_for_another_platform_is_refused_on_this_one() -> None:
    """FR-072: the build123d lock holds ``colorama==0.4.6 ; sys_platform == 'win32'``, so on Linux no colorama is
    installed and a header that needs it is refused; on Windows the same entry applies and satisfies it."""
    part = _with("colorama==0.4.6")

    assert _messages(part, LINUX) == [
        "the header needs colorama and the lock holds none for Python 3.12.7 on linux-x86_64"
    ]
    assert _messages(part, header.TargetEnvironment("3.12.7", "macosx-14.0-arm64")) == [
        "the header needs colorama and the lock holds none for Python 3.12.7 on macosx-14.0-arm64"
    ]
    assert _messages(part, WINDOWS) == []


def test_a_requirement_whose_marker_is_false_in_the_environment_does_not_apply_and_a_true_one_is_checked() -> (
    None
):
    windows_only = _with("colorama==0.4.6 ; sys_platform == 'win32'")
    wrong_on_windows = _with("colorama==0.4.5 ; sys_platform == 'win32'")
    old_python = _with("no-such-dist==1.0 ; python_version < '3.12'")

    assert _messages(windows_only, LINUX) == []
    assert _messages(windows_only, WINDOWS) == []
    assert _messages(wrong_on_windows, LINUX) == []
    assert _messages(wrong_on_windows, WINDOWS) == [
        "the header pins colorama==0.4.5 and the lock holds 0.4.6"
    ]
    assert _messages(old_python, LINUX) == []


def test_a_header_whose_only_kernel_pin_does_not_apply_on_the_target_is_refused() -> None:
    """FR-072: an inactive dependency is skipped, but the kernel the header selects must have a pin that applies,
    or the lock's build123d 0.14.0 would build a part that pins 0.12.0 on Windows only."""
    default = header.default_header()
    windows_pin = _part(
        default.replace('"build123d==0.14.0"', "\"build123d==0.12.0; sys_platform == 'win32'\"")
    )
    assert windows_pin.header.kernel is KernelName.build123d

    assert _messages(windows_pin, LINUX) == [
        "the header selects build123d and no pin of it applies on linux-x86_64"
    ]
    assert _messages(windows_pin, WINDOWS) == ["the header pins build123d==0.12.0 and the lock holds 0.14.0"]


def test_a_requirement_the_checker_cannot_verify_is_refused_not_dropped() -> None:
    url = _part(
        BUILD123D_HEADER.replace('"build123d==0.14.0"', '"build123d @ https://example.invalid/b.whl"')
    )
    extra = _part(BUILD123D_HEADER.replace('"build123d==0.14.0"', '"build123d[docs]==0.14.0"'))
    unknown_variable = _with("numpy>=1 ; platform_release >= '6'")
    unknown_platform = _with("numpy>=1 ; sys_platform == 'linux'")

    assert _messages(url, LINUX) == [
        "the header gives build123d as a direct URL, which can't be checked against the lock"
    ]
    assert _messages(extra, LINUX) == ["the header asks for build123d[docs] and the lock names no such extra"]
    assert _messages(unknown_variable, LINUX) == [
        'the marker of numpy, platform_release >= "6", reads what Python 3.12.7 on linux-x86_64 doesn\'t fix'
    ]
    assert _messages(unknown_platform, header.TargetEnvironment("3.12.7", "freebsd-14.1-amd64")) == [
        'the marker of numpy, sys_platform == "linux", reads what Python 3.12.7 on freebsd-14.1-amd64 doesn\'t fix'
    ]


def test_a_lock_entry_whose_marker_cannot_be_decided_or_that_applies_twice_is_not_credited() -> None:
    source = _locked(BUILD123D_LOCK)[0].source
    lock = (
        ResolvedDistribution("build123d", "0.14.0", ("0" * 64,), source),
        ResolvedDistribution(
            "cadquery-ocp-novtk", "8.0.1.1.0", ("1" * 64,), source, "platform_release >= '6'"
        ),
        ResolvedDistribution("numpy", "2.0.0", ("2" * 64,), source, "sys_platform == 'linux'"),
        ResolvedDistribution("numpy", "2.1.0", ("3" * 64,), source, "platform_machine == 'x86_64'"),
    )
    part = _with("numpy>=2")

    assert [each.message.split(": ", 1)[1] for each in header.incompatibilities(part, LINUX, lock)] == [
        "the lock's entries for cadquery-ocp-novtk can't be decided for Python 3.12.7 on linux-x86_64",
        "the lock's entries for numpy can't be decided for Python 3.12.7 on linux-x86_64",
    ]


def test_a_header_the_lock_satisfies_gives_no_finding_and_the_cadquery_lock_takes_a_cadquery_header() -> None:
    build123d = _part(BUILD123D_HEADER.replace('"build123d==0.14.0"', '"build123d>=0.14,<0.15"'))
    cadquery = _part(HEADER.replace('#     "PyYAML>=6.0",\n', ""))

    assert _messages(build123d, LINUX) == []
    assert _messages(cadquery, LINUX, CADQUERY_LOCK) == []


def test_the_default_header_is_build123d() -> None:
    text = header.default_header()
    parsed = header.parse_header(text, PATH)

    assert text == BUILD123D_HEADER.replace(
        'dependencies = ["build123d==0.14.0", "cadquery-ocp-novtk==8.0.1.1.0"]',
        'dependencies = [\n#     "build123d==0.14.0",\n#     "cadquery-ocp-novtk==8.0.1.1.0",\n# ]',
    )
    assert parsed.kernel is KernelName.build123d
    assert (parsed.requires_python, parsed.pinned("build123d"), parsed.pinned("cadquery-ocp-novtk")) == (
        ">=3.12,<3.13",
        "0.14.0",
        "8.0.1.1.0",
    )
    # the pins are the kernel-build123d lock's, so the lock moving without the default header fails here
    assert (
        header.incompatibilities(PartHeader("TST-0001", PATH, parsed), LINUX, _locked(BUILD123D_LOCK)) == ()
    )


def test_an_explicit_kernel_that_differs_from_a_part_is_refused_before_any_kernel_runs() -> None:
    parts = [_part(HEADER, "TST-0001"), _part(BUILD123D_HEADER, "TST-0002"), _part(HEADER, "TST-0003")]

    refused = header.kernel_mismatches(KernelName.build123d, parts)

    assert [(f.code, f.severity.value, f.path, f.subject) for f in refused] == [
        ("kernel.kernel_mismatch", "error", "parts/TST-0001/model.py", "TST-0001"),
        ("kernel.kernel_mismatch", "error", "parts/TST-0003/model.py", "TST-0003"),
    ]
    assert refused[0].message == (
        "TST-0001: the call names build123d and the header of parts/TST-0001/model.py names cadquery"
    )
    assert header.kernel_mismatches(KernelName.cadquery, [parts[0], parts[2]]) == ()


def test_a_record_that_mixes_kernels_is_split_by_what_each_header_names() -> None:
    new_part = header.default_header()
    parts = [_part(HEADER, "TST-0001"), _part(new_part, "TST-0002"), _part(HEADER, "TST-0003")]

    grouped = header.group_by_kernel(parts)

    assert {kernel.value: [each.pn for each in found] for kernel, found in grouped.items()} == {
        "cadquery": ["TST-0001", "TST-0003"],
        "build123d": ["TST-0002"],
    }


@pytest.mark.parametrize(
    ("version", "specifier", "met"),
    [
        ("3.12.7", ">=3.12,<3.13", True),
        ("3.13.0", ">=3.12,<3.13", False),
        ("3.12.7", "==3.12.*", True),
        ("3.13.1", "==3.12.*", False),
        ("3.12.7", "!=3.12.*", False),
        ("0.13.0", "==0.13", True),
        ("0.13.0", "==0.13.1", False),
        ("2.8.0", "~=2.8", True),
        ("3.0.0", "~=2.8", False),
        ("2.7.9", "~=2.8", False),
        ("7.9.3.1.1", "===7.9.3.1.1", True),
        ("6.0.3", ">=6.0", True),
        ("6.0.3", ">= 6.0, <7", True),
        ("6.0.3", "", True),
        ("1.0rc1", "==1.0", False),
        ("1.0", "==1.0rc1", False),
        ("1.0rc1", ">=0.9", True),
        ("3.12.7", "", True),
        ("not a version", ">=1", False),
        ("1.0", "~=1", False),
        ("1.0", ">>1", False),
    ],
)
def test_a_specifier_is_met_by_the_versions_it_allows_and_never_by_one_it_cant_read(
    version: str, specifier: str, met: bool
) -> None:
    assert header.satisfies(version, specifier) is met


def test_the_parser_imports_no_kernel() -> None:
    code = (
        "import sys\n"
        "from benchhand_core.kernel import header\n"
        f"header.parse_header({BUILD123D_HEADER!r}, 'm.py')\n"
        "print(sorted(m for m in ('cadquery', 'build123d', 'OCP', 'bd_warehouse') if m in sys.modules))\n"
    )

    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=120
    )

    assert done.stdout.strip() == "[]"
