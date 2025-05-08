# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Support code for IPS/IPS32 patches.'''

from __future__ import annotations

import logging
import os
import struct

from dataclasses import dataclass
from pathlib import Path
from shutil import copyfileobj
from typing import Final, Self, cast

from .base import Patch, PatchMeta
from .exceptions import InvalidPatch, InvalidSource, InvalidTarget
from .util import range_overlap
from ...types.file import ROBinaryFile, RWBinaryFile
from ...types.format import FormatMatch
from ...types.info import ObjectInfo, infoprop
from ...util import file_size

_logger: Final = logging.getLogger(__name__)

BE16: Final = struct.Struct('>H')
BE24: Final = struct.Struct('>BH')
BE32: Final = struct.Struct('>L')


def _be16_to_int(b: bytes) -> int:
    return cast(int, BE16.unpack(b)[0])


def _int_to_be16(v: int) -> bytes:
    return BE16.pack(v)


def _be24_to_int(b: bytes) -> int:
    data = BE24.unpack(b)

    return cast(int, (data[0] << 16) + data[1])


def _int_to_be24(v: int) -> bytes:
    assert v in range(0, 2 ** 24)

    return BE24.pack(
        (v & 0xff0000) >> 16,
        v & 0x00ffff,
    )


def _be32_to_int(b: bytes) -> int:
    return cast(int, BE32.unpack(b)[0])


def _int_to_be32(v: int) -> bytes:
    return BE32.pack(v)


@dataclass(kw_only=True, frozen=True, slots=True)
class IPSRecord(ObjectInfo):
    '''Dataclass representing an IPS file record.'''
    offset: int
    size: int
    data: bytes

    @property
    def range(self: Self) -> range:
        return range(self.offset, self.offset + self.size)

    @property
    def info(self: Self) -> dict[str, infoprop]:
        return {
            'type': 'Data',
            'offset': self.offset,
            'size': self.size,
        }


@dataclass(kw_only=True, frozen=True, slots=True)
class IPSRLERecord:
    '''Dataclass representing a run-length encoded IPS file record.'''
    offset: int
    size: int = 0
    rle_size: int
    value: bytes

    @property
    def range(self: Self) -> range:
        return range(self.offset, self.offset + self.rle_size)

    @property
    def data(self: Self) -> bytes:
        return self.value * self.rle_size

    @property
    def info(self: Self) -> dict[str, infoprop]:
        return {
            'type': 'RLE Data',
            'offset': self.offset,
            'size': self.rle_size,
        }


class IPSPatch(Patch):
    '''Class representing an IPS patch.

       IPS patches start with the exact string 'PATCH', which is then
       followed by one or more patch entries consisting of:

       - A 24-bit big endian integer indicating the offset in the source file to modify.
       - A 16-bit big endian integer indicating the size of the data to replace.
       - The data to replace the contents of the input file at the indicated offset with.

       If the size is 0, the data in the record is an RLE encoded value consisting of:

       - A 16-bit big endian integer indicating the run length.
       - A single byte representing the value of the run.

       The IPS32 format is structured in the same way, except:

       - It uses the exact string 'IPS32' instead of 'PATCH' as it’s file marker.
       - It uses 32-bit big endian integers to indicate offsets instead of 24-bit big endian integers.

       This class supports both formats and auto-detects which to use
       based on the five character magic number at the start of the
       file.'''
    META = PatchMeta(
        name='IPS Patch',
        file_extensions=frozenset({
            '.ips',
        }),
        id='ips',
        create=True,
    )

    def __init__(self: Self, patch: Path, source: ROBinaryFile | None = None) -> None:
        super().__init__(patch, source)

        self._records: list[IPSRecord | IPSRLERecord] = []
        self._size = self._source_size
        self._patched_ranges: list[range] = []

        self._file.seek(0)

        match self._file.read(5):
            case b'PATCH':
                self._off_sz = 3
                decode_off = _be24_to_int
            case b'IPS32':
                self._off_sz = 4
                decode_off = _be32_to_int
            case _:
                raise InvalidPatch

        if self._source is not None:
            if file_size(self._source) >= (1 << (8 * self._off_sz)):
                raise InvalidSource('Source file too large')

        while True:
            offset = self._file.read(self._off_sz)

            if offset in {b'EOF', b'EEOF'}:
                break

            if len(offset) < self._off_sz:
                raise InvalidPatch

            size = self._file.read(2)

            if len(size) < 2:
                raise InvalidPatch

            if size == b'\0\0':
                rle_size = self._file.read(2)

                if len(rle_size) < 2:
                    raise InvalidPatch

                value = self._file.read(1)

                if not value:
                    raise InvalidPatch

                off = decode_off(offset)
                rle = _be16_to_int(rle_size)

                if self._size is not None and off + rle > self._size:
                    self._size = off + rle

                self._records.append(IPSRLERecord(
                    offset=off,
                    size=0,
                    rle_size=rle,
                    value=value,
                ))
            else:
                off = decode_off(offset)
                sz = _be16_to_int(size)

                data = self._file.read(sz)

                if len(data) < sz:
                    raise InvalidPatch

                if self._size is not None and off + sz > self._size:
                    self._size = off + sz

                self._records.append(IPSRecord(
                    offset=off,
                    size=sz,
                    data=data,
                ))

    @property
    def records(self: Self) -> tuple[IPSRecord | IPSRLERecord, ...]:
        return tuple(self._records)

    @property
    def info(self: Self) -> dict[str, infoprop]:
        return super().info | {
            'format': 'IPS Patch' if self._off_sz == 3 else 'IPS32 Patch',
            'records': [
                x.info for x in self._records
            ],
        }

    @classmethod
    def _match_format(cls: type[IPSPatch], file: ROBinaryFile) -> FormatMatch:
        cur = file.tell()
        file.seek(0, os.SEEK_SET)
        magic = file.read(5)
        file.seek(-3, os.SEEK_END)
        eof = file.read(3)
        file.seek(cur, os.SEEK_SET)

        head_match = magic in {b'PATCH', b'IPS32'} and eof == b'EOF'
        ext_match = super()._match_format(file)

        match (head_match, ext_match > FormatMatch.NO_MATCH):
            case (True, True):
                return FormatMatch.FULL_MATCH
            case (True, False):
                return FormatMatch.STRUCTURE_MATCH
            case (False, _):
                return FormatMatch.BAD_STRUCTURE
            case _:
                return FormatMatch.NO_MATCH

    def verify(self: Self, file: ROBinaryFile | None = None) -> bool:
        if file is None:
            if self._source is None:
                return False

            file = self._source

        return file_size(file) < (1 << (8 * self._off_sz))

    def _apply(self: Self, source: ROBinaryFile, target: RWBinaryFile) -> None:
        copyfileobj(source, target)
        self._apply_in_place(target)

    def _apply_in_place(self: Self, source: RWBinaryFile) -> None:
        for idx, record in enumerate(self._records):
            _logger.debug(f'Applying patch {idx} from {self.name} to {source.name}')
            source.seek(record.offset)
            source.write(record.data)

    def _read(self: Self, size: int, /) -> bytes:
        assert self._source is not None
        assert self._size is not None

        region = range(self._offset, self._offset + size)

        self._source.seek(self._offset)
        ret = bytearray(self._source.read(size))

        for idx, record in enumerate(self._records):
            r = range_overlap(region, record.range)

            if r is None:
                continue

            _logger.debug(f'Applying patch {idx} from {self.name} to {self._source.name}')

            a1 = r.start - self._offset
            a2 = r.start - record.range[0]

            ret[a1:len(r)] = record.data[a2:len(r)]

        self._offset += size

        return bytes(ret)

    @staticmethod
    def generate(source: ROBinaryFile, target: ROBinaryFile, flags: dict[str, bool | int] = dict()) -> bytes:
        '''Generate an IPS patch from the source and target files.

           IPS versus IPS32 generation is automatic based on the file
           size, but IPS32 can be forced by setting 'ips32' in the flags
           to True.

           RLE records are handled specially to optimize for patch size.'''
        ips32 = flags.get('ips32', False)
        min_rle_split: Final = 8
        min_rle: Final = 4
        max_record: Final = 65535
        ssz: Final = file_size(source)
        tsz: Final = file_size(target)
        scur: Final = source.tell()
        tcur: Final = target.tell()

        if ssz > (2 ** 32) - 1:
            raise InvalidSource
        elif ssz > (2 ** 24) - 1:
            ips32 = True

        if tsz > ssz + max_record:
            raise InvalidTarget

        regions: list[IPSRecord | IPSRLERecord] = []
        changed_data = bytearray()
        first_changed = -2
        change_end = False
        source.seek(0, os.SEEK_SET)
        target.seek(0, os.SEEK_SET)

        for idx in range(0, tsz):
            if idx >= ssz:
                src_byte = b'\0'
            else:
                src_byte = source.read(1)

            tgt_byte = target.read(1)

            if src_byte != tgt_byte:
                if changed_data == bytearray():
                    first_changed = idx

                changed_data += tgt_byte

                if len(changed_data) >= min_rle_split + 1 and \
                   all(map(lambda x: x == changed_data[-1], changed_data[-min_rle_split:-2])) and \
                   changed_data[-(min_rle_split + 1)] != changed_data[-1]:
                    regions.append(IPSRecord(
                        offset=first_changed,
                        data=changed_data[:-min_rle_split],
                        size=len(changed_data) - min_rle_split,
                    ))

                    first_changed = first_changed + len(changed_data) - min_rle_split
                    changed_data = changed_data[-min_rle_split:]

                if len(changed_data) == max_record:
                    change_end = True
            elif changed_data:
                change_end = True

            if change_end:
                if len(changed_data) >= min_rle and all(map(lambda x: x == changed_data[0], changed_data)):
                    regions.append(IPSRLERecord(
                        offset=first_changed,
                        rle_size=len(changed_data),
                        value=bytes(changed_data[0]),
                    ))
                else:
                    regions.append(IPSRecord(
                        offset=first_changed,
                        size=len(changed_data),
                        data=changed_data,
                    ))

                changed_data = bytearray()
                change_end = False

        ret = bytearray(b'IPS32') if ips32 else bytearray(b'PATCH')
        pack_off = _int_to_be32 if ips32 else _int_to_be24

        for f in regions:
            match f:
                case IPSRecord():
                    ret += (pack_off(f.offset) + _int_to_be16(f.size) + f.data)
                case IPSRLERecord():
                    ret += (pack_off(f.offset) + _int_to_be16(0) + _int_to_be16(f.rle_size) + f.value)
                case _:
                    raise RuntimeError

        ret += bytearray(b'EEOF') if ips32 else bytearray(b'EOF')

        source.seek(scur, os.SEEK_SET)
        target.seek(tcur, os.SEEK_SET)

        return bytes(ret)
