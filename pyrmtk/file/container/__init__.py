# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container file handling code for PyRMTK.

   Container files are files that store ROM images. They are used in
   PyRMTK to support things like archives or compressed ROM images.

   Like with patches and ROM formats, the container API is built around
   plugins and supports user-provided formats.'''

from __future__ import annotations

from . import bzip2, gzip, libarchive, xz, zip, zstd
from .base import CanonicalPath, Container
from .registry import REGISTRY

__all__ = (
    'bzip2',
    'gzip',
    'libarchive',
    'xz',
    'zip',
    'zstd',
    'CanonicalPath',
    'Container',
    'REGISTRY',
)
