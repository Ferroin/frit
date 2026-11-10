# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container support code for frit.core.file.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.registry',
    'typing',
)

from typing import TYPE_CHECKING

from . import bzip2, gzip, rar, seven_zip, xz, zip, zstd
from ...registry import CONTAINER_REGISTRY as REGISTRY

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'bzip2',
    'gzip',
    'rar',
    'REGISTRY',
    'seven_zip',
    'xz',
    'zip',
    'zstd',
)
