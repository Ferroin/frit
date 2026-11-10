# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format registry objects for frit.

   This module exists as a separate module to avoid import loops between
   components within frit, as some components need to care about the
   registries of other components.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.types.format',
    'typing',
)

from typing import TYPE_CHECKING

from .types.format import AutodetectionRegistry, LiteAutodetectionRegistry

if TYPE_CHECKING:
    from typing import Final

    from .file.node import Container
    from .file.patch.base import CreatablePatch, Patch
    from .rom.base import ROM, _CompoundROMMeta

CONTAINER_REGISTRY: Final[LiteAutodetectionRegistry[Container]] = LiteAutodetectionRegistry()
FORMAT_REGISTRY: Final[AutodetectionRegistry[ROM, _CompoundROMMeta]] = AutodetectionRegistry()
PATCH_REGISTRY: Final[LiteAutodetectionRegistry[CreatablePatch | Patch]] = LiteAutodetectionRegistry()

__all__: Final = (
    'CONTAINER_REGISTRY',
    'FORMAT_REGISTRY',
    'PATCH_REGISTRY',
)
