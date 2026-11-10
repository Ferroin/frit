# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Optional decompression of CHD hunks with libchdr.

   When the optional frit.native.chd package is installed, CHDFile uses it
   to decompress hunks, which is much faster than the pure Python codecs.
   It is strictly an accelerator: headers, hunk maps, and metadata are
   always parsed in Python, every hunk it returns is still verified against
   the checksum in the hunk map, and anything it cannot open or decode is
   handled by the pure Python codecs instead, which also produce the errors
   for corrupt data. Results therefore do not depend on whether the package
   is installed.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'functools',
    'logging',
    'typing',
)

import logging

from functools import cache
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Final, Self

    from frit.native.chd import ChdError, ChdReader

    from ...types.file import ROBinary

_LOGGER: Final = logging.getLogger(__name__)


@cache
def _load() -> tuple[type[ChdReader], type[ChdError]] | None:
    '''Return the reader and error types of frit.native.chd, or None if it is not installed.'''
    try:
        from frit.native.chd import ChdError, ChdReader
    except ImportError as exc:
        _LOGGER.debug('libchdr backend unavailable: %s', exc)
        return None
    return ChdReader, ChdError


class NativeHunks:
    '''Hunks of a CHD file as decompressed by libchdr.'''
    __slots__ = ('_reader', '_error')

    def __init__(self: Self, reader: ChdReader, error: type[ChdError]) -> None:
        self._reader = reader
        self._error = error

    @classmethod
    def open(cls: type[Self], file: ROBinary, *, hunk_bytes: int, hunk_count: int, parent: NativeHunks | None, has_parent: bool) -> Self | None:
        '''Open a CHD file with libchdr, returning None if that is not possible.

           `hunk_bytes` and `hunk_count` are the values from the parsed
           header, which libchdr has to agree with. `parent` is the result
           of this method for the parent CHD, which libchdr requires in
           order to open a CHD that has one.'''
        loaded = _load()
        if loaded is None or (has_parent and parent is None):
            return None
        reader_type, error = loaded
        try:
            reader = reader_type(file, parent=parent._reader if has_parent and parent is not None else None)
        except error as exc:
            _LOGGER.debug('libchdr cannot open CHD: %s', exc)
            return None
        if reader.hunk_bytes != hunk_bytes or reader.hunk_count != hunk_count:
            reader.close()
            return None
        return cls(reader, error)

    def read(self: Self, index: int) -> bytes | None:
        '''Return the contents of a hunk, or None if libchdr cannot decode it.'''
        try:
            return self._reader.read_hunk(index)
        except self._error:
            return None
