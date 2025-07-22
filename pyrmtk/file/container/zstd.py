# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container class for zstd-compressed files.'''

from __future__ import annotations

from .base import SimpleCompressed
from .. import zstd


class Zstd(
    SimpleCompressed,
    name='Zstandard compressed file',
    id='zstd',
    aliases=frozenset({
        'zst',
        'zstandard',
    }),
    file_extensions=frozenset({
        '.zst',
        '.zstd',
    }),
    module=zstd,
):
    '''Container class for handling of zstd compressed files.'''
