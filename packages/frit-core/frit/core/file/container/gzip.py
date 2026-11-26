# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container class for gzip-compressed files.'''

from typing import TYPE_CHECKING, Final, Literal, Self, cast, overload
lazy import gzip
lazy import zlib

lazy from shutil import copyfileobj

from ..node import WritableCompressedFile, get_node
from ...types.format import PRIORITY_DIRECTORY
lazy from ...rom.hash import ContainerHash
lazy from ...util import read_exact

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from ...types.file import ROBinary, ROBinaryFile, WRBinaryFile


class GZip(
    WritableCompressedFile,
    name='GZip compressed file',
    id='gzip',
    aliases=frozenset({
        'gz',
    }),
    file_extensions=frozenset({
        '.gz',
    }),
    priority=PRIORITY_DIRECTORY,
):
    '''Container class for handling of GZip compressed files.'''
    __slots__ = ()
    @overload
    def open(self: Self, mode: Literal['r']) -> ROBinaryFile: ...

    @overload
    def open(self: Self, mode: Literal['w']) -> WRBinaryFile: ...

    def open(self: Self, mode: Literal['r'] | Literal['w'] = 'r') -> ROBinaryFile | WRBinaryFile:
        '''Open the compressed data for reading or writing.

           Opening for writing creates a new file, raising FileExistsError
           if the path already exists.'''
        return cast('ROBinaryFile | WRBinaryFile', gzip.open(self.path, 'xb' if mode == 'w' else 'rb'))

    def recorded_hashes(self: Self) -> Mapping[str, ContainerHash]:
        entries: dict[str, ContainerHash] = {}
        with self.open_raw('r') as file:
            while first := file.read(1):
                if first == b'\0':
                    # GZIP allows zero padding after the final member.
                    continue
                crc, valid = _member_crc(file, first)
                entries[f'member{len(entries) + 1:02}:crc32'] = ContainerHash(type='crc32', value=f'{crc:08x}', valid=valid)
        return entries

    @classmethod
    def _structure_match(cls: type[GZip], path: Path) -> bool:
        try:
            with gzip.open(path, 'rb') as file:
                file.read(1)
        except Exception:
            return False

        return True

    @classmethod
    def _create_from_stream(cls: type[GZip], source: ROBinary, target: Path, name: str = '') -> GZip:
        with target.open('xb') as tgt:
            with gzip.GzipFile(filename=name, mode='wb', fileobj=tgt) as gz:
                copyfileobj(source, gz)

        return get_node(target, cls)


def _member_crc(file: ROBinary, first: bytes) -> tuple[int, bool]:
    '''Read one GZIP member and compare the trailer CRC32 with the decoded data.'''
    header = first + read_exact(file, 9)
    if header[:3] != b'\x1f\x8b\x08':
        raise gzip.BadGzipFile('Invalid GZIP member')
    flags = header[3]
    if flags & 4:
        extra_size = int.from_bytes(read_exact(file, 2), 'little')
        read_exact(file, extra_size)
    for flag in (8, 16):
        if flags & flag:
            while read_exact(file, 1) != b'\0':
                pass
    if flags & 2:
        read_exact(file, 2)

    # Decode raw DEFLATE so a bad trailer remains available for reporting.
    decoder = zlib.decompressobj(-15)
    crc = 0
    pending = b''
    while not decoder.eof:
        if not pending:
            pending = file.read(0x1_0000)
            if not pending:
                raise EOFError('Truncated GZIP member')
        crc = zlib.crc32(decoder.decompress(pending, 0x10_0000), crc)
        pending = decoder.unconsumed_tail
    file.seek(-len(decoder.unused_data), 1)
    trailer = read_exact(file, 8)
    stored = int.from_bytes(trailer[:4], 'little')
    return stored, stored == crc


#: The formats provided by this module.
FORMATS: Final = (
    GZip,
)
