# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format registry for container formats for PyRMTK.'''

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from ...types.format import AutodetectionRegistry

if TYPE_CHECKING:
    from .base import Container

REGISTRY: Final[AutodetectionRegistry[Container]] = AutodetectionRegistry()

__all__ = (
    'REGISTRY',
)
