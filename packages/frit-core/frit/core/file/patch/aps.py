# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Support code for APS patches, in both the GBA and N64 variants.

   Layouts follow https://github.com/btimofeev/UniPatcher/wiki/APS-(N64) and
   https://github.com/btimofeev/UniPatcher/wiki/APS-(GBA). For the N64
   variant, the destination size is the four-byte field given by the
   xPSapply.txt erratum quoted there, as also used by RomPatcher.js
   (https://github.com/marcrobledo/RomPatcher.js), so that records start
   at offset 0x3d for simple patches and at offset 0x4e for N64 specific
   patches.

   Where the specifications are silent, application follows
   RomPatcher.js: multi-byte integers are little endian, the output is
   the source truncated or extended with zeros to the size given in the
   header, data written past the end of the output is discarded, and
   the GBA block checksums are CRC-16/CCITT-FALSE over the part of each
   64 KiB block that lies within the file.'''

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Self
lazy import os

lazy from binascii import crc_hqx
lazy from bisect import bisect_left

from .base import CreatablePatch, GenerateFlag, Payload, Reader, check_limit, read_at
from ...types.info import InfoDict, ObjectInfo
lazy from .base import generation_observer
lazy from .exceptions import InvalidPatch, InvalidSource, InvalidTarget
lazy from .util import RecordOverlay, combine_match, diff_runs, patch_stream, range_overlap, read_padded
lazy from ...util import file_size, preserve_stream_position, read_exact, write_all

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from .. import FileObjectInfo
    from ...types.file import ROBinary, RWBinaryFile
    from ...types.format import FormatMatch

_GBA_MAGIC: Final = b'APS1'
_GBA_HEADER_SIZE: Final = 0xc
_GBA_BLOCK_SIZE: Final = 0x10000
_GBA_RECORD_HEADER_SIZE: Final = 4 + 2 + 2
_GBA_RECORD_SIZE: Final = _GBA_RECORD_HEADER_SIZE + _GBA_BLOCK_SIZE
_GBA_MAX_SIZE: Final = 0xffff_ffff
_CRC16_INIT: Final = 0xffff
_APPLY_BLOCK_SIZE: Final = 0x100000

_N64_MAGIC: Final = b'APS10'
_N64_SIMPLE: Final = 0
_N64_SPECIFIC: Final = 1
_N64_HEADER_SIZES: Final = frozendict({_N64_SIMPLE: 0x3d, _N64_SPECIFIC: 0x4e})
_N64_SIMPLE_ENCODING: Final = 0
_N64_DESCRIPTION_OFFSET: Final = 0x7
_N64_DESCRIPTION_SIZE: Final = 50
_N64_IMAGE_FORMAT_OFFSET: Final = 0x39
_N64_IMAGE_FORMATS: Final = frozenset({0, 1})
_N64_CART_ID_OFFSET: Final = 0x3a
_N64_CART_ID_SIZE: Final = 3
_N64_CRC_OFFSET: Final = 0x3d
_N64_CRC_SIZE: Final = 8
_N64_ROM_CART_ID_OFFSET: Final = 0x3c
_N64_ROM_CRC_OFFSET: Final = 0x10
_N64_RECORD_HEADER_SIZE: Final = 5
_N64_RLE_SIZE: Final = 2
_N64_MAX_RECORD: Final = 0xff
_N64_MAX_SIZE: Final = 0xffff_ffff
_N64_MIN_RLE: Final = 3
_N64_MIN_RLE_SPLIT: Final = 8


def _gba_structure(stream: ROBinary) -> bool:
    '''Check for the magic, followed by the sizes and a whole number of 64 KiB block records.'''
    size = file_size(stream)

    if size < _GBA_HEADER_SIZE:
        return False

    stream.seek(0, os.SEEK_SET)
    return read_exact(stream, len(_GBA_MAGIC)) == _GBA_MAGIC and (size - _GBA_HEADER_SIZE) % _GBA_RECORD_SIZE == 0


def _n64_structure(stream: ROBinary) -> bool:
    '''Check the header, and that the records exactly fill the rest of the file.'''
    size = file_size(stream)

    if size < _N64_HEADER_SIZES[_N64_SIMPLE]:
        return False

    stream.seek(0, os.SEEK_SET)
    header = read_exact(stream, _N64_HEADER_SIZES[_N64_SIMPLE])
    patch_type, encoding = header[len(_N64_MAGIC)], header[len(_N64_MAGIC) + 1]

    if header[:len(_N64_MAGIC)] != _N64_MAGIC or patch_type not in _N64_HEADER_SIZES or encoding != _N64_SIMPLE_ENCODING:
        return False

    offset = _N64_HEADER_SIZES[patch_type]

    if offset > size or (patch_type == _N64_SPECIFIC and header[_N64_IMAGE_FORMAT_OFFSET] not in _N64_IMAGE_FORMATS):
        return False

    while offset + _N64_RECORD_HEADER_SIZE <= size:
        stream.seek(offset + _N64_RECORD_HEADER_SIZE - 1, os.SEEK_SET)
        length = read_exact(stream, 1)[0]
        offset += _N64_RECORD_HEADER_SIZE + (length or _N64_RLE_SIZE)

    return offset == size


def _block_crc(file: ROBinary, size: int, offset: int) -> int:
    '''Return the CRC-16/CCITT-FALSE of the part of the 64 KiB block at offset that lies within the first size bytes.'''
    count = max(0, min(_GBA_BLOCK_SIZE, size - offset))
    return crc_hqx(read_at(file, offset, count) if count else b'', _CRC16_INIT)


@dataclass(kw_only=True, frozen=True, slots=True)
class APSGBARecord(ObjectInfo):
    '''A record of an APS (GBA) patch, which XORs the 64 KiB block at offset with its data.'''
    offset: int
    source_crc: int
    target_crc: int
    data: Payload

    @property
    def range(self: Self) -> range:
        return range(self.offset, self.offset + _GBA_BLOCK_SIZE)

    @property
    def info(self: Self) -> InfoDict:
        return {
            'type': 'XOR Block',
            'offset': self.offset,
            'size': _GBA_BLOCK_SIZE,
        }


@dataclass(kw_only=True, frozen=True, slots=True)
class APSN64Record(ObjectInfo):
    '''A record of an APS (N64) patch, which replaces the bytes at offset with its data.'''
    offset: int
    data: bytes

    @property
    def range(self: Self) -> range:
        return range(self.offset, self.offset + len(self.data))

    @property
    def info(self: Self) -> InfoDict:
        return {
            'type': 'Data',
            'offset': self.offset,
            'size': len(self.data),
        }


@dataclass(kw_only=True, frozen=True, slots=True)
class APSN64RLERecord(ObjectInfo):
    '''A run-length encoded record of an APS (N64) patch, which writes count copies of value at offset.'''
    offset: int
    value: int
    count: int

    @property
    def range(self: Self) -> range:
        return range(self.offset, self.offset + self.count)

    @property
    def data(self: Self) -> bytes:
        return bytes((self.value,)) * self.count

    @property
    def info(self: Self) -> InfoDict:
        return {
            'type': 'RLE Data',
            'offset': self.offset,
            'size': self.count,
        }


class APSGBAFormat(
    CreatablePatch, name='APS (GBA) Patch', id='aps-gba', file_extensions=frozenset({'.aps'}),
):
    '''APS patches for Game Boy Advance ROMs, which XOR whole 64 KiB blocks.

       The header holds the source and target sizes, and each record the
       offset of a block, the CRC-16 of the block in the source and the
       target, and the 64 KiB to XOR the source block with. A source
       matches when it has the source size and every source block CRC.

       Instances are not meant to be used from several threads at once.'''
    __slots__ = (
        '_gba_source_size',
        '_records',
        '_starts',
        '_target_size',
    )

    def _parse(self: Self) -> None:
        reader = Reader(self.storage, 0, self._patch_size)

        if self._patch_size < _GBA_HEADER_SIZE or reader.read(len(_GBA_MAGIC)) != _GBA_MAGIC or \
           (self._patch_size - _GBA_HEADER_SIZE) % _GBA_RECORD_SIZE:
            raise InvalidPatch

        self._gba_source_size = int.from_bytes(reader.read(4), 'little')
        target_size = int.from_bytes(reader.read(4), 'little')
        count = (self._patch_size - _GBA_HEADER_SIZE) // _GBA_RECORD_SIZE
        check_limit(count, self._limits.max_records, 'APS record count')
        check_limit(target_size, self._limits.max_output_size, 'APS output')
        self._records: tuple[APSGBARecord, ...] = tuple(
            APSGBARecord(
                offset=int.from_bytes(reader.read(4), 'little'),
                source_crc=int.from_bytes(reader.read(2), 'little'),
                target_crc=int.from_bytes(reader.read(2), 'little'),
                data=reader.payload(_GBA_BLOCK_SIZE),
            )
            for _ in range(count)
        )
        # Every record covers one block, so only records starting less than a block before a region can overlap it.
        self._starts = sorted((record.offset, index) for index, record in enumerate(self._records))

        self._target_size = target_size

        if self._source_size is not None:
            self._size = target_size

    def __eq__(self: Self, other: Any) -> bool:
        if not isinstance(other, self.__class__):
            return False

        return (
            self._gba_source_size == other._gba_source_size and
            self._target_size == other._target_size and
            self._records == other._records
        )

    def __hash__(self: Self) -> int:
        return hash((self._gba_source_size, self._target_size, self._records))

    @property
    def records(self: Self) -> tuple[APSGBARecord, ...]:
        return self._records

    @property
    def source_size(self: Self) -> int:
        '''The size of the source the patch applies to.'''
        return self._gba_source_size

    @property
    def target_size(self: Self) -> int:
        '''The size of the patched file.'''
        return self._target_size

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'patched_file_size': self._target_size,
            'records': len(self._records),
            'source_size': self._gba_source_size,
        }

    @classmethod
    def _match_format(
        cls: type[APSGBAFormat],
        file: Path | FileObjectInfo,
        *,
        ignore_extensions: bool = False,
    ) -> FormatMatch:
        with patch_stream(file) as stream:
            structure = _gba_structure(stream)

        return combine_match(structure, super()._match_format(file, ignore_extensions=ignore_extensions))

    def verify(self: Self, file: ROBinary | None = None) -> bool:
        '''Check the source size and the source CRC of every block.'''
        if file is None:
            if self._source is None:
                return False

            file = self._source

        size = file_size(file)

        if size != self._gba_source_size:
            return False

        return all(_block_crc(file, size, record.offset) == record.source_crc for record in self._records)

    def _block(self: Self, source: ROBinary, source_size: int, start: int, size: int) -> bytes:
        '''Return size bytes of patched data starting at start.'''
        original = read_padded(source, source_size, start, size)
        ret = bytearray(original)
        region = range(start, start + size)
        first = bisect_left(self._starts, (start - _GBA_BLOCK_SIZE + 1, -1))
        last = bisect_left(self._starts, (region.stop, -1))

        # Records are applied in patch order, each to the source block, so later records win where they overlap.
        for index in sorted(index for _, index in self._starts[first:last]):
            record = self._records[index]
            overlap = range_overlap(region, record.range)
            assert overlap is not None

            a1 = overlap.start - start
            a2 = overlap.start - record.offset
            xor = read_at(record.data.file, record.data.offset + a2, len(overlap))
            ret[a1:a1 + len(overlap)] = (
                int.from_bytes(original[a1:a1 + len(overlap)]) ^ int.from_bytes(xor)
            ).to_bytes(len(overlap))

        return bytes(ret)

    def _apply(self: Self, source: ROBinary, target: RWBinaryFile) -> None:
        '''Replace the contents of target with the patched output, written in a single pass.'''
        with preserve_stream_position(source):
            if not self.verify(source):
                raise InvalidSource('Source file size or block checksum does not match APS patch.')

        source_size = file_size(source)
        position = source.tell()
        target.seek(0, os.SEEK_SET)
        target.truncate()

        try:
            for offset in range(0, self._target_size, _APPLY_BLOCK_SIZE):
                write_all(target, self._block(source, source_size, offset, min(_APPLY_BLOCK_SIZE, self._target_size - offset)))
        finally:
            source.seek(position, os.SEEK_SET)

    def _read(self: Self, size: int, /) -> bytes:
        assert self._source is not None

        ret = self._block(self._source, file_size(self._source), self._offset, size)
        self._offset += size

        return ret

    @staticmethod
    def generate(source: ROBinary, target: ROBinary, flags: Mapping[str, bool | int] = frozendict()) -> bytes:
        '''Generate an APS (GBA) patch from the source and target files.

           Source and target sizes must fit in 32-bit unsigned integers.
           Each 64 KiB block where the target differs from the zero-padded
           source is written as a single XOR block record.'''
        APSGBAFormat.check_flags(flags)
        scur: Final = source.tell()
        tcur: Final = target.tell()

        try:
            ssz: Final = file_size(source)
            tsz: Final = file_size(target)

            if ssz > _GBA_MAX_SIZE:
                raise InvalidSource('Source file is too large for APS (GBA) patches')

            if tsz > _GBA_MAX_SIZE:
                raise InvalidTarget('Target file is too large for APS (GBA) patches')

            ret = bytearray(_GBA_MAGIC)
            ret += ssz.to_bytes(4, 'little')
            ret += tsz.to_bytes(4, 'little')
            observer = generation_observer()

            for offset in range(0, tsz, _GBA_BLOCK_SIZE):
                src_len = max(0, min(_GBA_BLOCK_SIZE, ssz - offset))
                tgt_len = min(_GBA_BLOCK_SIZE, tsz - offset)
                src_raw = read_at(source, offset, src_len) if src_len else b''
                tgt_raw = read_at(target, offset, tgt_len)

                if src_raw[:tgt_len].ljust(tgt_len, b'\0') != tgt_raw:
                    src_pad = src_raw.ljust(_GBA_BLOCK_SIZE, b'\0')
                    tgt_pad = tgt_raw.ljust(_GBA_BLOCK_SIZE, b'\0')
                    xor = (int.from_bytes(src_pad) ^ int.from_bytes(tgt_pad)).to_bytes(_GBA_BLOCK_SIZE)
                    ret += offset.to_bytes(4, 'little')
                    ret += crc_hqx(src_raw, _CRC16_INIT).to_bytes(2, 'little')
                    ret += crc_hqx(tgt_raw, _CRC16_INIT).to_bytes(2, 'little')
                    ret += xor

                if observer is not None:
                    observer(offset + tgt_len)

            return bytes(ret)
        finally:
            source.seek(scur, os.SEEK_SET)
            target.seek(tcur, os.SEEK_SET)


def _encode_n64_run(ret: bytearray, start: int, data: bytes) -> None:
    '''Encode a contiguous run of target bytes as APS (N64) data and RLE records.'''
    pos = 0
    total = len(data)

    while pos < total:
        byte = data[pos]
        run_end = pos + 1
        limit = min(total, pos + _N64_MAX_RECORD)

        while run_end < limit and data[run_end] == byte:
            run_end += 1

        if run_end - pos >= _N64_MIN_RLE:
            ret += (start + pos).to_bytes(4, 'little')
            ret += bytes((0, byte, run_end - pos))
            pos = run_end
            continue

        lit_start = pos
        lit_limit = min(total, lit_start + _N64_MAX_RECORD)
        pos = run_end

        while pos < lit_limit:
            byte = data[pos]
            run_end = pos + 1

            while run_end < total and data[run_end] == byte and run_end - pos < _N64_MIN_RLE_SPLIT:
                run_end += 1

            if run_end - pos >= _N64_MIN_RLE_SPLIT:
                break

            pos = min(run_end, lit_limit)

        chunk = data[lit_start:pos]
        ret += (start + lit_start).to_bytes(4, 'little')
        ret += bytes((len(chunk),))
        ret += chunk


class APSN64Format(
    CreatablePatch,
    name='APS (N64) Patch',
    id='aps-n64',
    file_extensions=frozenset({'.aps'}),
    generate_flags=frozendict({
        'n64-specific': GenerateFlag(
            type=bool,
            default=False,
            doc='Write an N64 specific header containing the source ROM cart ID and CRC.',
        ),
        'v64': GenerateFlag(
            type=bool,
            default=False,
            doc='Record Doctor V64 (0) as the original image format instead of CD64/Z64/Wc/SP (1) when n64-specific is set.',
        ),
    }),
):
    '''APS patches, either simple or specific to Nintendo 64 ROMs, with IPS-like records.

       The header holds a description and the size of the patched file,
       and N64 specific patches also hold the original image format and
       the cart ID and CRC of the source ROM. Records are applied to the
       ROM in the byte order it was in when the patch was made, which
       the patch cannot be used to convert, so the cart ID and CRC of N64
       specific patches are compared with the source bytes as stored,
       as RomPatcher.js does. Simple patches match any source.

       Instances are not meant to be used from several threads at once.'''
    __slots__ = (
        '_cart_id',
        '_crc',
        '_description',
        '_image_format',
        '_overlay',
        '_patch_type',
        '_records',
        '_target_size',
    )

    def _parse(self: Self) -> None:
        data = read_at(self.storage, 0, self._patch_size)
        minimum = _N64_HEADER_SIZES[_N64_SIMPLE]

        if len(data) < minimum or data[:len(_N64_MAGIC)] != _N64_MAGIC or \
           data[len(_N64_MAGIC) + 1] != _N64_SIMPLE_ENCODING or data[len(_N64_MAGIC)] not in _N64_HEADER_SIZES:
            raise InvalidPatch

        self._patch_type = data[len(_N64_MAGIC)]
        offset = _N64_HEADER_SIZES[self._patch_type]

        if len(data) < offset:
            raise InvalidPatch

        self._description = data[_N64_DESCRIPTION_OFFSET:_N64_DESCRIPTION_OFFSET + _N64_DESCRIPTION_SIZE]

        if self._patch_type == _N64_SPECIFIC:
            self._image_format: int | None = data[_N64_IMAGE_FORMAT_OFFSET]
            self._cart_id: bytes | None = data[_N64_CART_ID_OFFSET:_N64_CART_ID_OFFSET + _N64_CART_ID_SIZE]
            self._crc: bytes | None = data[_N64_CRC_OFFSET:_N64_CRC_OFFSET + _N64_CRC_SIZE]

            if self._image_format not in _N64_IMAGE_FORMATS:
                raise InvalidPatch
        else:
            self._image_format = self._cart_id = self._crc = None

        self._target_size = int.from_bytes(data[offset - 4:offset], 'little')
        check_limit(self._target_size, self._limits.max_output_size, 'APS output')
        records: list[APSN64Record | APSN64RLERecord] = []

        while offset < len(data):
            if len(data) - offset < _N64_RECORD_HEADER_SIZE:
                raise InvalidPatch

            check_limit(len(records) + 1, self._limits.max_records, 'APS record count')
            position = int.from_bytes(data[offset:offset + 4], 'little')
            length = data[offset + 4]
            offset += _N64_RECORD_HEADER_SIZE
            end = offset + (length or _N64_RLE_SIZE)

            if end > len(data):
                raise InvalidPatch

            if length:
                records.append(APSN64Record(offset=position, data=data[offset:end]))
            else:
                records.append(APSN64RLERecord(offset=position, value=data[offset], count=data[offset + 1]))

            offset = end

        self._records: tuple[APSN64Record | APSN64RLERecord, ...] = tuple(records)
        self._overlay = RecordOverlay(self._records, _N64_MAX_RECORD, str(self.name))

        if self._source_size is not None:
            self._size = self._target_size

    def __eq__(self: Self, other: Any) -> bool:
        if not isinstance(other, self.__class__):
            return False

        return (
            self._patch_type == other._patch_type and
            self._description == other._description and
            self._image_format == other._image_format and
            self._cart_id == other._cart_id and
            self._crc == other._crc and
            self._target_size == other._target_size and
            self._records == other._records
        )

    def __hash__(self: Self) -> int:
        return hash((
            self._patch_type, self._description, self._image_format, self._cart_id, self._crc, self._target_size,
            self._records,
        ))

    @property
    def records(self: Self) -> tuple[APSN64Record | APSN64RLERecord, ...]:
        return self._records

    @property
    def n64_specific(self: Self) -> bool:
        '''Whether the patch is specific to Nintendo 64 ROMs, rather than simple.'''
        return self._patch_type == _N64_SPECIFIC

    @property
    def description(self: Self) -> str:
        '''The description stored in the patch, without trailing padding.'''
        return self._description.split(b'\0', 1)[0].decode('latin-1').rstrip(' ')

    @property
    def image_format(self: Self) -> int | None:
        '''The original image format of N64 specific patches: 0 for Doctor V64, 1 for CD64, Z64, Wc, or SP.'''
        return self._image_format

    @property
    def target_size(self: Self) -> int:
        '''The size of the patched file.'''
        return self._target_size

    @property
    def info(self: Self) -> InfoDict:
        ret: InfoDict = super().info | {
            'description': self.description,
            'patched_file_size': self._target_size,
            'records': len(self._records),
        }

        if self._cart_id is not None and self._crc is not None:
            ret |= {
                'cart_id': self._cart_id.decode('latin-1'),
                'crc': self._crc.hex(),
                'image_format': 'Doctor V64' if self._image_format == 0 else 'CD64/Z64/Wc/SP',
            }

        return ret

    @classmethod
    def _match_format(
        cls: type[APSN64Format],
        file: Path | FileObjectInfo,
        *,
        ignore_extensions: bool = False,
    ) -> FormatMatch:
        with patch_stream(file) as stream:
            structure = _n64_structure(stream)

        return combine_match(structure, super()._match_format(file, ignore_extensions=ignore_extensions))

    def verify(self: Self, file: ROBinary | None = None) -> bool:
        '''Check the cart ID and CRC of N64 specific patches against the source bytes as stored.'''
        if file is None:
            if self._source is None:
                return False

            file = self._source

        if self._cart_id is None or self._crc is None:
            return True

        size = file_size(file)

        if size < _N64_ROM_CART_ID_OFFSET + _N64_CART_ID_SIZE:
            return False

        return (
            read_at(file, _N64_ROM_CART_ID_OFFSET, _N64_CART_ID_SIZE) == self._cart_id and
            read_at(file, _N64_ROM_CRC_OFFSET, _N64_CRC_SIZE) == self._crc
        )

    def _apply(self: Self, source: ROBinary, target: RWBinaryFile) -> None:
        '''Replace the contents of target with the patched output, written in a single pass.'''
        with preserve_stream_position(source):
            if not self.verify(source):
                raise InvalidSource('Source cartridge ID or header CRC does not match APS patch.')

        target.seek(0, os.SEEK_SET)
        target.truncate()
        self._overlay.write(source, target, self._target_size)

    def _read(self: Self, size: int, /) -> bytes:
        assert self._source is not None

        ret = self._overlay.block(self._source, self._offset, size)
        self._offset += size

        return ret

    @staticmethod
    def generate(source: ROBinary, target: ROBinary, flags: Mapping[str, bool | int] = frozendict()) -> bytes:
        '''Generate an APS (N64) patch from the source and target files.

           Target size must fit in a 32-bit unsigned integer. Set
           'n64-specific' to True to write an N64 specific header with the
           source ROM's cart ID (at 0x3c) and CRC (at 0x10), and 'v64' to
           True to record Doctor V64 (0) as the original image format
           instead of CD64/Z64/Wc/SP (1).'''
        options = APSN64Format.check_flags(flags)
        n64_specific = bool(options['n64-specific'])
        v64 = bool(options['v64'])

        scur: Final = source.tell()
        tcur: Final = target.tell()

        try:
            ssz: Final = file_size(source)
            tsz: Final = file_size(target)

            if tsz > _N64_MAX_SIZE:
                raise InvalidTarget('Target file is too large for APS (N64) patches')

            if n64_specific and ssz < _N64_ROM_CART_ID_OFFSET + _N64_CART_ID_SIZE:
                raise InvalidSource('Source file is too small for N64 specific APS patch')

            patch_type = _N64_SPECIFIC if n64_specific else _N64_SIMPLE
            ret = bytearray(_N64_MAGIC)
            ret += bytes((patch_type, _N64_SIMPLE_ENCODING))
            ret += b' ' * _N64_DESCRIPTION_SIZE

            if n64_specific:
                ret += bytes((0 if v64 else 1,))
                ret += read_at(source, _N64_ROM_CART_ID_OFFSET, _N64_CART_ID_SIZE)
                ret += read_at(source, _N64_ROM_CRC_OFFSET, _N64_CRC_SIZE)
                ret += bytes(5)

            ret += tsz.to_bytes(4, 'little')
            observer = generation_observer()

            for run in diff_runs(source, ssz, target, tsz, tsz, progress=observer):
                _encode_n64_run(ret, run.start, read_at(target, run.start, len(run)))

                if observer is not None:
                    observer(run.stop)

            return bytes(ret)
        finally:
            source.seek(scur, os.SEEK_SET)
            target.seek(tcur, os.SEEK_SET)


#: The formats provided by this module.
FORMATS: Final = (
    APSGBAFormat,
    APSN64Format,
)
