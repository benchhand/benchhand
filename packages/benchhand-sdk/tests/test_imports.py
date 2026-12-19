# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Every benchhand-sdk module imports without loading a kernel (spec 016, FR-043).

It runs in the workspace environment, which holds no kernel, so a module that imported one at import time fails
there; and in each kernel environment, where the kernels are importable, it shows none was loaded.
"""

from __future__ import annotations

import subprocess
import sys

CHECK = """
import importlib, pkgutil, sys
import benchhand_sdk
names = sorted(info.name for info in pkgutil.walk_packages(benchhand_sdk.__path__, "benchhand_sdk."))
for name in names:
    if name != "benchhand_sdk.threads":  # build123d's only: it imports build123d (FR-048)
        importlib.import_module(name)
print(",".join(names))
print(",".join(sorted(root for root in ("OCP", "cadquery", "build123d") if root in sys.modules)))
"""


def test_the_modules_import_without_kernel() -> None:
    done = subprocess.run(
        [sys.executable, "-c", CHECK], capture_output=True, text=True, timeout=60, check=False
    )
    assert done.returncode == 0, done.stderr[-2000:]
    modules, loaded = done.stdout.splitlines()
    assert {
        "benchhand_sdk._occ",
        "benchhand_sdk.components",
        "benchhand_sdk.fillets",
        "benchhand_sdk.fonts",
        "benchhand_sdk.holes",
        "benchhand_sdk.safe",
        "benchhand_sdk.threads",
        "benchhand_sdk.warnings",
    } <= set(modules.split(","))
    assert loaded == ""


PUBLIC = """
import sys
import benchhand_sdk
print(",".join(benchhand_sdk.__all__))
print(",".join(name for name in ("components", "fillets", "fonts", "holes", "safe", "warnings") if hasattr(benchhand_sdk, name)))
print(",".join(sorted(root for root in ("OCP", "cadquery", "build123d") if root in sys.modules)))
"""


def test_the_public_names_import_from_the_package_without_a_kernel() -> None:
    done = subprocess.run(
        [sys.executable, "-c", PUBLIC], capture_output=True, text=True, timeout=60, check=False
    )
    assert done.returncode == 0, done.stderr[-2000:]
    names, modules, loaded = done.stdout.splitlines()
    assert names.split(",") == [
        "BindingError",
        "FontError",
        "HoleError",
        "SafeEditError",
        "bind",
        "carry_warnings",
        "fillet_edge",
        "font_path",
        "safe_cut",
        "safe_fuse",
        "safe_intersect",
    ]
    assert modules == "components,fillets,fonts,holes,safe,warnings"
    assert loaded == ""
