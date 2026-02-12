# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container class for 7-Zip archives.'''

from __future__ import annotations

from .base import LibArchive


class SevenZip(
    LibArchive,
    name='7-Zip Archive',
    id='7z',
    aliases=frozenset({
        '7-zip',
        '7zip',
    }),
    file_extensions=frozenset({
        '.7z',
    }),
    libarchive_format='7zip',
    priority=1000,
):
    '''Container class for 7-Zip archives.'''
