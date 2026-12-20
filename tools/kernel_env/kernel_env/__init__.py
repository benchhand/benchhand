# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kernel providers' locks, environments and suites (spec 016, FR-006, FR-063; research R1).

``python -m kernel_env lock [--check]`` writes or checks the locks under ``providers/kernel/locks/`` and
``providers/kernel/manifests/locks/``, ``python -m kernel_env env <provider>`` builds a kernel provider's
environment through spec 010's environment builder, and ``python -m kernel_env test <suite> [-- paths]`` runs a suite in its environment. The justfile's
``kernel-lock``, ``kernel-env`` and ``kernel-test`` recipes call them; ``providers/kernel/README.md`` says how.
"""
