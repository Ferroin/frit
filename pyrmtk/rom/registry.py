# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format registry for ROM formats for PyRMTK.'''

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from ..types.format import AutodetectionRegistry

if TYPE_CHECKING:
    from .base import ROM, _CompoundROMMeta

REGISTRY: Final[AutodetectionRegistry[ROM, _CompoundROMMeta]] = AutodetectionRegistry()

__all__ = (
    'REGISTRY',
)
