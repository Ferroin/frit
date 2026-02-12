# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container class for RAR archives.'''

from __future__ import annotations

from .base import LibArchive


class RAR(
    LibArchive,
    name='RAR Archive',
    id='rar',
    file_extensions=frozenset({
        '.rar',
    }),
    libarchive_format='rar',
    priority=1000,
):
    '''Container class for RAR archives.'''
