# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container plugins for RAR archives.'''

from __future__ import annotations

try:
    from ._libarchive import LibArchive

    class LibArchiveSevenZip(
        LibArchive,
        name='7-Zip Archive',
        id='7z-libarchive',
        aliases=frozenset({
            '7-zip-libarchive',
            '7zip-libarchive',
        }),
        file_extensions=frozenset({
            '.7z',
        }),
        libarchive_format='7zip',
        priority=900,
    ):
        '''Libarchive-based container class for 7-Zip archives.'''
except ImportError:
    pass
