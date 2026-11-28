# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Random access to streams that are only efficient to read sequentially.'''

import os

from typing import TYPE_CHECKING

from ..types.file import ROFileBase
lazy from .tempfile import SpooledCompressedTempFile

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final, Self

    from ..types.file import ROBinaryFile

#: Minimum number of bytes read from the source stream at once.
FILL_SIZE: Final = 1024 * 1024


class SpooledSequentialFile(ROFileBase):
    '''Random-access read-only file over a stream that is only efficient to read sequentially.

       Streams that decompress their data on the fly, such as the member
       streams of the zipfile and rarfile modules, implement seeking
       backwards by starting to decompress again from the beginning, and
       seeking forwards by decompressing up to the new position. Random
       access to them can therefore decompress the same data many times
       over.

       This reads the source stream strictly sequentially, and only as
       far as reads require, keeping the data read in a
       SpooledCompressedTempFile so that it can be read again without
       touching the source stream. The size of the data SHOULD be given
       when it is known in advance, such as from the directory of an
       archive, so that seeking relative to the end does not require
       reading the whole stream. If `size` is None, the first seek
       relative to the end, or read of the remaining data, reads the rest
       of the stream to find it.

       If the source stream ends before `size` bytes, reads past its end
       return no data. The source stream is closed along with this file.'''
    __slots__ = (
        '__filled',
        '__name',
        '__pos',
        '__size',
        '__source',
        '__spool',
    )

    def __init__(self: Self, source: ROBinaryFile, size: int | None, /) -> None:
        self.__source: ROBinaryFile | None = source
        self.__name = source.name
        self.__size = size
        self.__spool = SpooledCompressedTempFile()
        self.__filled = 0
        self.__pos = 0

    def __check(self: Self) -> ROBinaryFile:
        if self.__source is None:
            raise ValueError('I/O operation on closed file.')

        return self.__source

    def __fill(self: Self, end: int) -> None:
        '''Read the source stream until at least `end` bytes have been read or it ends.'''
        source = self.__check()

        while self.__filled < end:
            data = source.read(max(end - self.__filled, FILL_SIZE))

            if not data:
                # The source ended early, so reads past this point return no data.
                self.__size = self.__filled
                return

            self.__spool.seek(self.__filled)
            self.__spool.write(data)
            self.__filled += len(data)

    def __total(self: Self) -> int:
        '''The size of the data, reading the rest of the source stream to find it if it is not known yet.'''
        while self.__size is None:
            self.__fill(self.__filled + FILL_SIZE)

        return self.__size

    def read(self: Self, size: int = -1) -> bytes:
        self.__check()
        end = self.__total() if size < 0 else self.__pos + size

        if self.__size is not None:
            end = min(end, self.__size)

        if end <= self.__pos:
            return b''

        self.__fill(end)
        end = min(end, self.__filled)
        self.__spool.seek(self.__pos)
        ret = self.__spool.read(end - self.__pos)
        self.__pos += len(ret)
        return ret

    def seek(self: Self, offset: int, whence: int = os.SEEK_SET) -> int:
        self.__check()

        match whence:
            case os.SEEK_SET:
                position = offset
            case os.SEEK_CUR:
                position = self.__pos + offset
            case os.SEEK_END:
                position = self.__total() + offset
            case _:
                raise ValueError(f'Invalid whence value: {whence}')

        if position < 0:
            raise ValueError(f'Negative seek position {position}')

        self.__pos = position
        return position

    def tell(self: Self) -> int:
        self.__check()
        return self.__pos

    def close(self: Self) -> None:
        if self.__source is not None:
            source = self.__source
            self.__source = None

            try:
                source.close()
            finally:
                self.__spool.close()

    @property
    def closed(self: Self) -> bool:
        return self.__source is None

    @property
    def name(self: Self) -> str | Path:
        return self.__name


__all__: Final = (
    'FILL_SIZE',
    'SpooledSequentialFile',
)
