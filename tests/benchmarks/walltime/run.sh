#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0
#
# The wall-time set in three pytest processes, the macro job's command (.github/workflows/codspeed.yml). CadQuery
# (OCP 7.9) and build123d (OCP 8.0) cannot share an environment, so each gets its own `--with` overlay at the versions
# of providers/kernel/locks, and the rest of the set runs without them. The build123d overlay adds python-fcl and pin,
# which its joint-sweep benchmark needs. Every process writes its own result file, and CodSpeed uploads them together.
# FreeCAD is not provisioned, so its test is not run.
set -euo pipefail

cad=tests/benchmarks/walltime/test_walltime_cad.py

uv run pytest tests/benchmarks/walltime --codspeed --ignore="$cad"
uv run --with cadquery==2.8.0 --with cadquery-ocp==7.9.3.1.1 pytest "$cad" --codspeed -k cadquery
uv run --with build123d==0.14.0 --with cadquery-ocp-novtk==8.0.1.1.0 --with python-fcl==0.7.0.11 --with pin==4.1.0 pytest "$cad" --codspeed -k build123d
