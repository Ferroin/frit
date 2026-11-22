# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container plugin for LHA/LZH archives.

   LHA archives are read through libarchive, so the LibArchiveLHA plugin
   is only available when the optional frit.native.archive package is
   installed.'''

from typing import Final

try:
    from ._libarchive import LibArchive

    class LibArchiveLHA(
        LibArchive,
        name='LHA archive',
        id='lha-libarchive',
        aliases=frozenset({
            'lzh-libarchive',
        }),
        file_extensions=frozenset({
            '.lha',
            '.lzh',
        }),
        libarchive_format='lha',
        priority=1000,
    ):
        '''Libarchive-based container class for LHA/LZH archives.'''
        __slots__ = ()
except ImportError:
    pass


#: The formats provided by this module, in the order they are registered. Formats whose backend is not available are
#: not defined, and are left out.
FORMATS: Final = tuple(fmt for name in ('LibArchiveLHA',) if (fmt := globals().get(name)) is not None)
