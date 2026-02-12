# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container plugins for RAR files.'''

from __future__ import annotations

try:
    from ._libarchive import LibArchive

    class LibArchiveRAR(
        LibArchive,
        name='RAR archive',
        id='rar-libarchive',
        file_extensions=frozenset({
            '.rar',
        }),
        libarchive_format='rar',
        priority=1000,
    ):
        '''Libarchive-based container class for RAR archives.'''
except ImportError:
    pass
