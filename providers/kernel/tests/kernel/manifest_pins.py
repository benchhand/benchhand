# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The exact pins of kernel-build123d's manifest, which the running environment must hold."""

from __future__ import annotations

import tomllib

from repo_support import CHECKOUT

MANIFEST = CHECKOUT / "providers" / "kernel" / "manifests" / "kernel-build123d.toml"


def manifest_pins() -> dict[str, str]:
    """``name -> version`` for each ``==`` dependency, without its environment marker."""
    dependencies = tomllib.loads(MANIFEST.read_text(encoding="utf-8"))["environment"]["dependencies"]
    return {
        name: version.split(";")[0].strip()
        for name, exact, version in (each.partition("==") for each in dependencies)
        if exact
    }
