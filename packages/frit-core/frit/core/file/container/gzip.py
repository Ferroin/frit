# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container class for gzip-compressed files.'''

from typing import TYPE_CHECKING, Final, Literal, Self, cast, overload
lazy import gzip
lazy import zlib

from ..node import WritableCompressedFile, get_node
from ...types.format import PRIORITY_DIRECTORY
lazy from ..expansion import check_expanded_size, get_max_expanded_size, open_shared_decoder
lazy from ..sequential import SpooledSequentialFile
lazy from ...rom.hash import ContainerHash
lazy from ...util import copy_file_data, new_output, open_shared, read_exact, refuse_existing_path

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

           Data opened for reading is decompressed only once, however it is
           read, as described for SpooledSequentialFile. GZip files do not
           reliably record the size of their data, so finding it reads all
           of the data. Opening for writing creates a new file, raising
           FileExistsError if the path already exists.'''
        if mode == 'w':
            refuse_existing_path(self.path)
            return cast('WRBinaryFile', gzip.open(self.path, 'xb'))

        return SpooledSequentialFile(self.open_sequential(), None)

    def open_sequential(self: Self) -> ROBinaryFile:
        return open_shared_decoder(self.path, lambda file: cast('ROBinaryFile', gzip.open(file, 'rb')))

    def recorded_hashes(self: Self) -> Mapping[str, ContainerHash]:
        return {name: checksum for name, checksum in self._verification_hashes().items() if checksum.type == 'crc32'}

    def _verification_hashes(self: Self) -> Mapping[str, ContainerHash]:
        entries: dict[str, ContainerHash] = {}
        with self.open_raw('r') as file:
            first = file.read(1)
            index = 0
            total = 0
            if not first:
                raise gzip.BadGzipFile('Missing GZip member')
            while first:
                index += 1
                checks, total = _member_checks(file, first, total)
                for name, checksum in checks.items():
                    entries[f'member{index:02}:{name}'] = checksum
                first = file.read(1)
                while first == b'\0':
                    first = file.read(1)
        return entries

    @classmethod
    def _structure_match(cls: type[GZip], path: Path) -> bool:
        try:
            with open_shared(path) as source, gzip.open(source, 'rb') as file:
                file.read(1)
        except Exception:
            return False

        return True

    @classmethod
    def _create_from_stream(cls: type[GZip], source: ROBinary, target: Path, name: str = '') -> GZip:
        with new_output(target) as tgt:
            with gzip.GzipFile(filename=name, mode='wb', fileobj=tgt) as gz:
                copy_file_data(source, gz, source_offset=None, target_offset=None)

        return get_node(target, cls)


def _member_checks(file: ROBinary, first: bytes, total: int) -> tuple[dict[str, ContainerHash], int]:
    '''Check the optional header CRC, payload CRC, and uncompressed size of one GZip member.'''
    header = first + read_exact(file, 9)
    if header[:3] != b'\x1f\x8b\x08' or header[3] & 0xE0:
        raise gzip.BadGzipFile('Invalid GZip member header')
    flags = header[3]
    header_crc = zlib.crc32(header)
    if flags & 4:
        extra_size = read_exact(file, 2)
        header_crc = zlib.crc32(extra_size, header_crc)
        header_crc = zlib.crc32(read_exact(file, int.from_bytes(extra_size, 'little')), header_crc)
    for flag in (8, 16):
        if flags & flag:
            while True:
                byte = read_exact(file, 1)
                header_crc = zlib.crc32(byte, header_crc)
                if byte == b'\0':
                    break
    result: dict[str, ContainerHash] = {}
    if flags & 2:
        expected = int.from_bytes(read_exact(file, 2), 'little')
        result['header_crc16'] = ContainerHash(type='crc16', value=f'{expected:04x}', valid=expected == header_crc & 0xFFFF)

    # Decode raw DEFLATE so a bad trailer remains available for reporting.
    decoder = zlib.decompressobj(-15)
    crc = 0
    size = 0
    pending = b''
    limit = get_max_expanded_size()
    while not decoder.eof:
        if not pending:
            pending = file.read(0x1_0000)
            if not pending:
                raise EOFError('Truncated GZIP member')
        remaining = 0x10_0000 if limit is None else min(0x10_0000, limit - total - size + 1)
        data = decoder.decompress(pending, max(1, remaining))
        crc = zlib.crc32(data, crc)
        size += len(data)
        check_expanded_size(total + size)
        pending = decoder.unconsumed_tail
    file.seek(-len(decoder.unused_data), 1)
    trailer = read_exact(file, 8)
    stored = int.from_bytes(trailer[:4], 'little')
    expected_size = int.from_bytes(trailer[4:], 'little')
    result['crc32'] = ContainerHash(type='crc32', value=f'{stored:08x}', valid=stored == crc)
    result['size'] = ContainerHash(type='size', value=str(expected_size), valid=expected_size == size & 0xFFFF_FFFF)
    return result, total + size


#: The formats provided by this module.
FORMATS: Final = (
    GZip,
)
