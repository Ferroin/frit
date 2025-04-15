# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format registry for patch formats for PyRMTK.'''

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from ...types.format import AutodetectionRegistry

if TYPE_CHECKING:
    from .base import Patch

REGISTRY: Final[AutodetectionRegistry[Patch]] = AutodetectionRegistry()

__all__ = (
    'REGISTRY',
)
