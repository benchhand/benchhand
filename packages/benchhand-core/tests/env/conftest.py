# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The fixtures of the provider checks and the provider-environment step: offline wheels and the stand-in for
``uv``, which the provider build tests share (``api/conftest.py``)."""

from __future__ import annotations

from api.conftest import fake_uv, wheels

__all__ = ["fake_uv", "wheels"]
