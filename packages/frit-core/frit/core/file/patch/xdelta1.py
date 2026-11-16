# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read legacy xdelta 1.x patches.

Wire layouts follow the restored xdelta1/xdmain.c, xd.ser, xdelta.c, and
libedsio/default.c at https://github.com/jmacd/xdelta/tree/main/xdelta1.
The compatibility decoder accepts the 1.0, 1.0.4, and 1.1/1.2 encodings.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'dataclasses', 'frit.core.file.patch.base', 'frit.core.file.patch.exceptions',
    'frit.core.file.tempfile', 'frit.core.types.format', 'frit.core.util',
    'hashlib', 'pathlib', 'typing', 'zlib',
)

import zlib

from dataclasses import dataclass
from hashlib import md5
from pathlib import Path
from typing import TYPE_CHECKING

from .base import Patch, Reader, check_limit, read_at
from .exceptions import ApplyFailed, InvalidPatch, InvalidSource
from ..tempfile import SpooledCompressedTempFile
from ...types.format import FormatMatch
from ...util import copy_file_data, file_size, write_all

if TYPE_CHECKING:
    from typing import Final, Self

    from .. import FileObjectInfo
    from ...types.file import ROBinary, RWBinaryFile
    from ...types.info import InfoDict

_MAGIC: Final = (b'%XDZ002%', b'%XDZ003%', b'%XDZ004%')


class _Reader(Reader):
    __slots__ = ()

    def uint(self: Self) -> int:
        value = 0
        for shift in range(0, 35, 7):
            byte = self.read(1)[0]
            value |= (byte & 127) << shift
            if not byte & 128:
                if value > 0xffff_ffff:
                    break
                return value
        raise InvalidPatch('Invalid xdelta 1 unsigned integer')

    def boolean(self: Self) -> bool:
        return bool(self.read(1)[0])

    def string(self: Self, maximum: int | None) -> str:
        size = self.uint()
        check_limit(size, maximum, 'xdelta 1 metadata')
        return self.read(size).decode('latin-1')


@dataclass(frozen=True, slots=True, kw_only=True)
class _Source:
    name: str
    digest: bytes
    size: int
    data: bool = False
    sequential: bool = False


def _digest(file: ROBinary, offset: int, size: int) -> bytes:
    result = md5(usedforsecurity=False)
    for start in range(0, size, 65536):
        result.update(read_at(file, offset + start, min(65536, size - start)))
    return result.digest()


def _inflate(reader: Reader, storage: RWBinaryFile, maximum: int | None, decoded: int) -> int:
    '''Append one bounded gzip member to storage, validating its footer.'''
    decoder = zlib.decompressobj(31)
    size = 0
    pending = b''
    try:
        while not decoder.eof:
            if not pending:
                if reader.offset == reader.end:
                    raise InvalidPatch('Incomplete xdelta 1 gzip stream')
                pending = reader.read(min(65536, reader.end - reader.offset))
            block = decoder.decompress(pending, 65536)
            pending = decoder.unconsumed_tail
            size += len(block)
            check_limit(decoded + size, maximum, 'Decoded xdelta 1 data')
            storage.seek(0, 2)
            write_all(storage, block)
        if decoder.unused_data or reader.offset != reader.end:
            raise InvalidPatch('Trailing xdelta 1 gzip data')
    except zlib.error as error:
        raise InvalidPatch('Invalid xdelta 1 gzip stream') from error
    return size


class XDelta1Patch(
    Patch, name='xdelta 1 Patch', id='xdelta1', aliases=frozenset({'xdelta'}),
    file_extensions=frozenset({'.xdelta'}),
):
    '''Read legacy xdelta patches with configurable resource budgets.

    Names are metadata only and are decoded as Latin-1. Patches with
    compressed source or target flags are rejected.
    '''
    __slots__ = ('_version', '_flags', '_from_name', '_to_name', '_sources', '_records', '_data', '_output_digest')

    def _parse(self: Self) -> None:
        reader = _Reader(self.storage, 0, self._patch_size)
        magic = reader.read(8)
        self._version = {b'%XDZ002%': '1.0', b'%XDZ003%': '1.0.4', b'%XDZ004%': '1.1'}[magic]
        self._flags = int.from_bytes(reader.read(4), 'big')
        if self._flags & ~15:
            raise InvalidPatch('Unknown xdelta 1 flags')
        if self._flags & 6:
            raise InvalidPatch('xdelta 1 compressed source or target files are unsupported')
        lengths = int.from_bytes(reader.read(4), 'big')
        reader.skip(16)
        names = []
        for size in (lengths >> 16, lengths & 0xffff):
            check_limit(size, self._limits.max_metadata_size, 'xdelta 1 filename')
            names.append(reader.read(size).decode('latin-1'))
        self._from_name, self._to_name = names
        end = self._patch_size - (4 if magic == _MAGIC[0] else 12)
        trailer = _Reader(self.storage, end, self._patch_size - end)
        control_offset = int.from_bytes(trailer.read(4), 'big')
        if magic != _MAGIC[0] and trailer.read(8) != magic:
            raise InvalidPatch('Invalid xdelta 1 trailer')
        if not reader.offset <= control_offset <= end:
            raise InvalidPatch('Invalid xdelta 1 control offset')
        sections = []
        decoded = 0
        for start, stop in ((reader.offset, control_offset), (control_offset, end)):
            length = stop - start
            if self._flags & 8:
                self.storage.seek(0, 2)
                offset = self.storage.tell()
                length = _inflate(Reader(self.storage, start, length), self.storage, self._limits.max_decoded_size, decoded)
            else:
                offset = start
                check_limit(decoded + length, self._limits.max_decoded_size, 'Decoded xdelta 1 data')
            decoded += length
            sections.append(_Reader(self.storage, offset, length))
        data, control = sections
        self._data = data.payload(data.end - data.offset)
        tag = int.from_bytes(control.read(4), 'big')
        control.skip(4)  # Deprecated allocation hint, present in all restored encodings.
        if tag == 0x8003:
            sources, records = self._modern(control)
        elif tag == 0x2003:
            sources, records = self._legacy(control)
        else:
            raise InvalidPatch('Unknown xdelta 1 control type')
        if control.offset != control.end:
            raise InvalidPatch('Trailing xdelta 1 control data')
        if sum(not source.data for source in sources) > 1 or sum(source.data for source in sources) > 1:
            raise InvalidPatch('xdelta 1 patch requires multiple input files')
        for source in sources:
            if source.data and source.size != self._data.size:
                raise InvalidPatch('xdelta 1 literal data size mismatch')
        assert self._size is not None
        positions = [0] * len(sources)
        output = 0
        unpacked = []
        for index, offset, length in records:
            if index >= len(sources):
                raise InvalidPatch('Invalid xdelta 1 source index')
            source = sources[index]
            offset = positions[index] if source.sequential else offset
            if offset + length > source.size:
                raise InvalidPatch('xdelta 1 instruction exceeds source')
            positions[index] = offset + length
            output += length
            if output > self._size:
                raise InvalidPatch('xdelta 1 instructions exceed output size')
            unpacked.append((index, offset, length))
        if output != self._size:
            raise InvalidPatch('xdelta 1 output size mismatch')
        self._sources = tuple(sources)
        self._records = tuple(unpacked)

    def _count(self: Self, reader: _Reader) -> int:
        count = reader.uint()
        check_limit(count, self._limits.max_records, 'xdelta 1 record count')
        return count

    def _output(self: Self, digest: bytes, size: int) -> None:
        check_limit(size, self._limits.max_output_size, 'xdelta 1 output')
        self._output_digest, self._size = digest, size

    def _modern(self: Self, reader: _Reader) -> tuple[list[_Source], list[tuple[int, int, int]]]:
        digest, size = reader.read(16), reader.uint()
        self._output(digest, size)
        has_data = reader.boolean()
        sources = []
        for _ in range(self._count(reader)):
            sources.append(_Source(
                name=reader.string(self._limits.max_metadata_size), digest=reader.read(16), size=reader.uint(),
                data=reader.boolean(), sequential=reader.boolean(),
            ))
        if has_data != any(source.data for source in sources):
            raise InvalidPatch('Inconsistent xdelta 1 data flag')
        records = [(reader.uint(), reader.uint(), reader.uint()) for _ in range(self._count(reader))]
        return sources, records

    def _legacy(self: Self, reader: _Reader) -> tuple[list[_Source], list[tuple[int, int, int]]]:
        if reader.boolean():
            raise InvalidPatch('Normalized xdelta 1.0 patches are unsupported by the restored decoder')
        data_size = reader.uint()
        reader.skip(16)  # Historical data checksum; not used by the compatibility decoder.
        digest, size = reader.read(16), reader.uint()
        self._output(digest, size)
        sources = [_Source(name='(patch data)', digest=b'', size=data_size, data=True)]
        for _ in range(self._count(reader)):
            digest = reader.read(16)
            reader.skip(16)  # Original-file checksum, before historical normalization.
            sources.append(_Source(name='unnamed', digest=digest, size=reader.uint()))
        records = []
        for _ in range(self._count(reader)):
            offset, packed = reader.uint(), reader.uint()
            kind = packed & 3
            if kind not in (2, 3) or (kind == 2 and (packed >> 2) & 4):
                raise InvalidPatch('Unsupported xdelta 1.0 instruction')
            records.append((1 if kind == 2 else 0, offset, packed >> 6))
        return sources, records

    @classmethod
    def _match_format(
        cls: type[XDelta1Patch], file: Path | FileObjectInfo, *, ignore_extensions: bool = False,
    ) -> FormatMatch:
        if isinstance(file, Path):
            with file.open('rb') as stream:
                magic = stream.read(8)
        else:
            position = file.file.tell()
            try:
                magic = read_at(file.file, 0, min(8, file_size(file.file)))
            finally:
                file.file.seek(position)
        if magic not in _MAGIC:
            return FormatMatch.NO_MATCH
        extension = super()._match_format(file, ignore_extensions=ignore_extensions)
        return FormatMatch.FULL_MATCH if extension > FormatMatch.NO_MATCH else FormatMatch.STRUCTURE_MATCH

    def __eq__(self: Self, other: object) -> bool:
        return isinstance(other, XDelta1Patch) and self._identity() == other._identity()

    def __hash__(self: Self) -> int:
        return hash(self._identity())

    def _identity(self: Self) -> tuple[object, ...]:
        return (self._version, self._flags, self._from_name, self._to_name,
                self._sources, self._records, self._data, self._size, self._output_digest)

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'version': self._version, 'source_name': self._from_name, 'target_name': self._to_name,
            'records': len(self._records), 'output_md5': self._output_digest.hex(),
            'checksums_enabled': not bool(self._flags & 1),
            'source_compressed': bool(self._flags & 2), 'target_compressed': bool(self._flags & 4),
            'patch_compressed': bool(self._flags & 8),
        }

    def verify(self: Self, file: ROBinary | None = None) -> bool:
        self._check_closed()
        file = self._source if file is None else file
        if file is None:
            return False
        position = file.tell()
        try:
            return all(source.data or (
                file_size(file) == source.size and
                (bool(self._flags & 1) or _digest(file, 0, source.size) == source.digest)
            ) for source in self._sources)
        finally:
            file.seek(position)

    def _attach(self: Self) -> None:
        if self._source is not None and not self.verify():
            raise InvalidSource('Source does not match xdelta 1 size or MD5')

    def _apply(self: Self, source: ROBinary, target: RWBinaryFile) -> None:
        if not self.verify(source):
            raise InvalidSource('Source does not match xdelta 1 size or MD5')
        position = source.tell()
        digest = md5(usedforsecurity=False)
        try:
            with SpooledCompressedTempFile() as staged:
                for index, offset, length in self._records:
                    isdata = self._sources[index].data
                    stream = self.storage if isdata else source
                    offset += self._data.offset if isdata else 0
                    for start in range(0, length, 65536):
                        block = read_at(stream, offset + start, min(65536, length - start))
                        digest.update(block)
                        write_all(staged, block)
                if not self._flags & 1 and digest.digest() != self._output_digest:
                    raise ApplyFailed('xdelta 1 output MD5 mismatch')
                copy_file_data(staged, target, buffer_size=65536, truncate=True)
                target.seek(0)
        finally:
            source.seek(position)
