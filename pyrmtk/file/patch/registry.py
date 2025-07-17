# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format registry for patch formats for PyRMTK.'''

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from ...types.format import LiteAutodetectionRegistry

if TYPE_CHECKING:
    from .base import CreatablePatch, Patch

REGISTRY: Final[LiteAutodetectionRegistry[CreatablePatch | Patch]] = LiteAutodetectionRegistry()

__all__ = (
    'REGISTRY',
)
