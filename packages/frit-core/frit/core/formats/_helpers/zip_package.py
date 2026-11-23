# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Helpers for ROM formats that store game files in a ZIP package.'''

import re
import zipfile
import zlib

from contextlib import contextmanager
from typing import TYPE_CHECKING

from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import FieldType, HeaderFieldMeta
lazy from ...util import stream_lock

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Final, Self

    from ...rom.header.core import BaseHeader
    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary

ZIP_SIGNATURE: Final = re.compile(rb'PK\x03\x04')
ZIP_SIGNATURE_FIELDS: Final = (HeaderFieldMeta(name='Signature', type=FieldType.FIXED_STRING, size=4),)
ZIP_ERRORS: Final = (zipfile.BadZipFile, zlib.error, OSError, ValueError, EOFError, NotImplementedError, RuntimeError)


class _ZipStream:
    '''Expose seekability on a ROM stream for zipfile's member reader.

       The wrapper has no independent stream position. Its caller holds
       the source stream lock for the lifetime of the ZIP reader.
    '''
    __slots__ = ('_file',)

    def __init__(self: Self, file: ROBinary) -> None:
        self._file = file

    def read(self: Self, size: int = -1) -> bytes:
        return self._file.read(size)

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        return self._file.seek(offset, whence)

    def tell(self: Self) -> int:
        return self._file.tell()

    def seekable(self: Self) -> bool:
        return True


@contextmanager
def open_rom_zip(file: ROBinary) -> Iterator[zipfile.ZipFile]:
    '''Open a ZIP backed by a ROM stream without taking ownership of the stream.'''
    with stream_lock(file), zipfile.ZipFile(_ZipStream(file)) as archive:
        yield archive


def script_members(*scripts: str) -> HeaderDataMeta[list[str] | None]:
    '''Describe the ZIP directory of a package with a required root script.'''
    def parse(_header: BaseHeader, file: ROBinary) -> list[str] | None:
        try:
            with open_rom_zip(file) as archive:
                return [member.filename for member in archive.infolist() if not member.is_dir()]
        except ZIP_ERRORS:
            return None

    def validate(names: list[str] | None) -> ValidationStatus:
        if names is None:
            return (False, 'Invalid ZIP directory')
        if not any(script in names for script in scripts):
            return (False, f'Package is missing an entry script ({", ".join(scripts)})')
        return (True, '')

    return HeaderDataMeta(name='Members', parser=parse, validator=validate, must_validate=True)
