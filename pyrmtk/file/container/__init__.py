# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container support code for pyrmtk.file.'''

from __future__ import annotations

from . import bzip2, gzip, libarchive, xz, zip, zstd
from ...registry import CONTAINER_REGISTRY as REGISTRY

__all__ = (
    'bzip2',
    'gzip',
    'libarchive',
    'REGISTRY',
    'xz',
    'zip',
    'zstd',
)
