# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Nintendo 3DS cartridge images in NCSD and Azahar's Z3DS wrapper.'''

import io

from struct import Struct
from typing import TYPE_CHECKING, Any, Final, Self
lazy import zlib

lazy from bisect import bisect_right
lazy from compression.zstd import CompressionParameter, ZstdDecompressor, ZstdError, compress
lazy from pathlib import Path

from .._platform import Platform
from ...rom.base import ROM, ROMFile, ROMMedia
from ...rom.convert import ROMConverter
from ...rom.hash import DeferredHash, RANotSupported
lazy from ...file import open_file
lazy from ...rom.fs.ctr import CTRRomFSImage, ExeFSImage
lazy from ...types.exceptions import FRITException
lazy from ...types.format import FormatMatch, InvalidFormat
lazy from ...util import copy_file_data, preserve_stream_position, stream_lock

if TYPE_CHECKING:
    from collections.abc import Collection, Iterator

    from ...file import FileObjectInfo
    from ...rom.base import ROMFSImage, ROMPart
    from ...types.file import ROBinary

_CCI_ID: Final = 'nintendo-3ds-cci'
_ZCCI_ID: Final = 'nintendo-3ds-zcci'
_ZCCI_HEADER: Final = Struct('<4s4sBxHIQQ')
_SEEK_HEADER: Final = Struct('<II')
_SEEK_FOOTER: Final = Struct('<IBI')
_FRAME_ENTRY: Final = Struct('<II')
_SEEK_MAGIC: Final = 0x184d_2a5e
_FOOTER_MAGIC: Final = 0x8f92_eab1
_FRAME_SIZE: Final = 256 * 1024
_NCSD_HEADER_SIZE: Final = 0x200
_NCCH_HEADER_SIZE: Final = 0x200
_MEDIA_EXTENT: Final = Struct('<II')


def _read_at(file: ROBinary, offset: int, size: int) -> bytes:
    with stream_lock(file):
        previous = file.tell()
        try:
            file.seek(offset)
            data = file.read(size)
        finally:
            file.seek(previous)

    if len(data) != size:
        raise ValueError('Truncated cartridge image')
    return data


def _size(file: ROBinary) -> int:
    with stream_lock(file):
        previous = file.tell()
        try:
            return file.seek(0, 2)
        finally:
            file.seek(previous)


def _validate_ncsd(file: ROBinary) -> tuple[tuple[int, int], ...]:
    header = _read_at(file, 0, _NCSD_HEADER_SIZE)
    if header[0x100:0x104] != b'NCSD':
        raise ValueError('Expected an NCSD cartridge header')

    unit_shift = header[0x18e]
    if unit_shift > 22:
        raise ValueError('Invalid NCSD media unit size')

    size = _size(file)
    media_size = int.from_bytes(header[0x104:0x108], 'little') << (9 + unit_shift)
    partitions = tuple(
        (start << (9 + unit_shift), length << (9 + unit_shift))
        for start, length in _MEDIA_EXTENT.iter_unpack(header[0x120:0x160])
    )

    if not partitions[0][1]:
        raise ValueError('NCSD cartridge has no executable partition')

    for start, length in partitions:
        if length and (not start or start + length > min(size, media_size)):
            raise ValueError('NCSD partition extends beyond the cartridge image')

    executable = partitions[0][0]
    if _read_at(file, executable + 0x100, 4) != b'NCCH':
        raise ValueError('NCSD cartridge is missing its executable NCCH header')
    return partitions


def _cartridge_filesystems(file: ROBinary, partitions: tuple[tuple[int, int], ...]) -> Iterator[ROMFSImage]:
    for index, (start, length) in enumerate(partitions):
        if length < _NCCH_HEADER_SIZE:
            continue
        try:
            header = _read_at(file, start, _NCCH_HEADER_SIZE)
        except (OSError, ValueError):
            continue
        if header[0x100:0x104] != b'NCCH' or not header[0x18f] & 0x04:
            continue

        unit_shift = header[0x18e]
        if unit_shift > 22:
            continue
        unit = 1 << (9 + unit_shift)
        content_size = int.from_bytes(header[0x104:0x108], 'little') * unit
        limit = min(length, content_size)
        for label, parser, offset in (('ExeFS', ExeFSImage, 0x1a0), ('RomFS', CTRRomFSImage, 0x1b0)):
            if label == 'RomFS' and header[0x18f] & 0x02:
                continue
            offset_units, size_units = _MEDIA_EXTENT.unpack_from(header, offset)
            section_start = offset_units * unit
            section_size = size_units * unit
            if not section_size or section_start < _NCCH_HEADER_SIZE or section_start + section_size > limit:
                continue
            name = f'Partition {index} {label}'
            section = ROMFile(file=file, start=start + section_start, size=section_size, name=name)
            try:
                yield parser(section, name=name)
            except (OSError, ValueError):
                continue


class _ZCCIStream:
    '''Seekable decompressed CCI data. Callers sharing an instance must synchronize position changes and reads.'''

    __slots__ = ('__weakref__', '_cached_data', '_cached_index', '_compressed', '_decoded', '_file', '_position')

    def __init__(self: Self, file: ROBinary) -> None:
        magic, image_type, version, header_size, metadata_size, compressed_size, size = _ZCCI_HEADER.unpack(
            _read_at(file, 0, _ZCCI_HEADER.size),
        )
        if magic != b'Z3DS' or image_type != b'NCSD' or version != 1:
            raise ValueError('Expected a version 1 ZCCI header')

        start = header_size + metadata_size
        end = start + compressed_size
        if header_size < _ZCCI_HEADER.size or end != _size(file) or compressed_size < _SEEK_HEADER.size + _SEEK_FOOTER.size:
            raise ValueError('Invalid ZCCI data extent')

        count, descriptor, footer_magic = _SEEK_FOOTER.unpack(_read_at(file, end - _SEEK_FOOTER.size, _SEEK_FOOTER.size))
        if footer_magic != _FOOTER_MAGIC or descriptor & 0x7c:
            raise ValueError('Invalid seekable Zstandard footer')

        # Zstandard validates checksums embedded in the frames themselves. The optional seek-table
        # checksum fields are skipped.
        entry_size = 12 if descriptor & 0x80 else 8
        table_size = entry_size * count + _SEEK_FOOTER.size
        table_start = end - table_size - _SEEK_HEADER.size
        if table_start < start or _SEEK_HEADER.unpack(_read_at(file, table_start, _SEEK_HEADER.size)) != (_SEEK_MAGIC, table_size):
            raise ValueError('Invalid seekable Zstandard table extent')

        table = _read_at(file, table_start + _SEEK_HEADER.size, entry_size * count)
        compressed = [start]
        decoded = [0]
        for offset in range(0, len(table), entry_size):
            packed, unpacked = _FRAME_ENTRY.unpack_from(table, offset)
            if not packed:
                raise ValueError('Empty compressed ZCCI frame')
            compressed.append(compressed[-1] + packed)
            decoded.append(decoded[-1] + unpacked)

        if compressed[-1] != table_start or decoded[-1] != size:
            raise ValueError('ZCCI frame sizes disagree with the header')

        self._file = file
        self._compressed = tuple(compressed)
        self._decoded = tuple(decoded)
        self._position = 0
        self._cached_index = -1
        self._cached_data = b''

    def tell(self: Self) -> int:
        return self._position

    def seek(self: Self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence == io.SEEK_CUR:
            offset += self._position
        elif whence == io.SEEK_END:
            offset += self._decoded[-1]
        elif whence != io.SEEK_SET:
            raise ValueError(f'Invalid whence: {whence}')

        if offset < 0:
            raise ValueError('Negative seek position')
        self._position = offset
        return offset

    def _frame(self: Self, index: int) -> bytes:
        if self._cached_index != index:
            start = self._compressed[index]
            packed = _read_at(self._file, start, self._compressed[index + 1] - start)
            expected = self._decoded[index + 1] - self._decoded[index]
            decoder = ZstdDecompressor()
            try:
                data = decoder.decompress(packed, max_length=expected + 1)
            except ZstdError as exc:
                raise ValueError('Invalid ZCCI frame') from exc
            if len(data) != expected or not decoder.eof or decoder.unused_data:
                raise ValueError('ZCCI frame does not match its seek table entry')
            self._cached_data = data
            self._cached_index = index
        return self._cached_data

    def read(self: Self, size: int = -1) -> bytes:
        position = self._position
        end = self._decoded[-1] if size < 0 else min(position + size, self._decoded[-1])
        data = bytearray()
        while position < end:
            index = bisect_right(self._decoded, position) - 1
            frame_start = self._decoded[index]
            next_position = min(end, self._decoded[index + 1])
            data.extend(self._frame(index)[position - frame_start:next_position - frame_start])
            position = next_position
        self._position = position
        return bytes(data)


def _to_zcci(source: ROM, target: Path) -> None:
    data = source['data']
    with target.open('xb') as output:
        try:
            output.write(bytes(_ZCCI_HEADER.size))
            table = bytearray()
            with stream_lock(data):
                previous = data.tell()
                try:
                    data.seek(0)
                    while chunk := data.read(_FRAME_SIZE):
                        frame = compress(chunk, options={CompressionParameter.checksum_flag: 1})
                        output.write(frame)
                        table.extend(_FRAME_ENTRY.pack(len(frame), len(chunk)))
                    size = data.tell()
                finally:
                    data.seek(previous)

            output.write(_SEEK_HEADER.pack(_SEEK_MAGIC, len(table) + _SEEK_FOOTER.size))
            output.write(table)
            output.write(_SEEK_FOOTER.pack(len(table) // _FRAME_ENTRY.size, 0, _FOOTER_MAGIC))
            compressed_size = output.tell() - _ZCCI_HEADER.size
            output.seek(0)
            output.write(_ZCCI_HEADER.pack(b'Z3DS', b'NCSD', 1, _ZCCI_HEADER.size, 0, compressed_size, size))
        except BaseException:
            output.close()
            target.unlink()
            raise


def _to_cci(source: ROM, target: Path) -> None:
    data = source['data']
    with target.open('xb') as output:
        try:
            with stream_lock(data):
                previous = data.tell()
                try:
                    copy_file_data(data, output)
                finally:
                    data.seek(previous)
        except BaseException as exc:
            output.close()
            target.unlink()
            if isinstance(exc, ValueError):
                raise InvalidFormat(f'Cannot decode ZCCI: {exc}') from exc
            raise


class _Cartridge(ROM, base=True):
    '''Common handling for the stored file and the decoded NCSD image.'''

    __slots__ = ()

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = (), **kwargs: Any) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)
        try:
            opened = open_file(path, skip_container_formats=skip_container_formats)
            try:
                data = self._load(opened.file)
                partitions = _validate_ncsd(data)
                self._parts['raw'] = ROMFile(file=opened.unpatched_file, name=path.name)
                self._parts['data'] = ROMFile(file=data, name='ROM data')
                for index, filesystem in enumerate(_cartridge_filesystems(data, partitions)):
                    self._parts[f'fs{index}'] = filesystem
            except BaseException:
                opened.close()
                raise
        except (FRITException, OSError, ValueError) as exc:
            raise InvalidFormat(f'{path} is not a valid {self.META.name}: {exc}') from exc

    @classmethod
    def _load(cls: type[_Cartridge], file: ROBinary) -> ROBinary:
        return file

    @classmethod
    def _match_format(
        cls: type[_Cartridge],
        file: Path | FileObjectInfo,
        *args: Any,
        skip_container_formats: Collection[str] = (),
        ignore_extensions: bool = False,
        **kwargs: Any,
    ) -> FormatMatch:
        match = super()._match_format(file, skip_container_formats=skip_container_formats, ignore_extensions=ignore_extensions)
        if match is FormatMatch.UNDETECTABLE:
            return match

        try:
            if isinstance(file, Path):
                with open_file(file, skip_container_formats=skip_container_formats) as opened:
                    _validate_ncsd(cls._load(opened.file))
            else:
                _validate_ncsd(cls._load(file.file))
        except (FRITException, OSError, ValueError):
            return FormatMatch.BAD_STRUCTURE

        return FormatMatch.FULL_MATCH if match is FormatMatch.EXTENSION_MATCH else FormatMatch.STRUCTURE_MATCH

    @property
    def _hash_data(self: Self) -> ROMPart:
        return self._parts['data']

    @property
    def _whole_hash_data(self: Self) -> ROMPart:
        return self._parts['data']


def _libretro_product_code(file: ROBinary) -> str | None:
    '''Read the product code the way RetroArch's detect_3ds_game() does, or return None if it would find none.'''
    try:
        header = _read_at(file, 0, _NCCH_HEADER_SIZE)
        if header[0x100:0x104] == b'NCSD':
            ncch = int.from_bytes(header[0x120:0x124], 'little') << (9 + header[0x18e])
            if header[0x18e] > 15 or not ncch:
                return None
            header = _read_at(file, ncch, _NCCH_HEADER_SIZE)
    except ValueError:
        return None

    if header[0x100:0x104] != b'NCCH':
        return None

    code = header[0x150:0x160].split(b'\0', 1)[0]
    if not code or any(byte <= 0x20 or byte > 0x7e for byte in code):
        return None
    return code.decode('ascii')


class LibRetro3DSID(
    DeferredHash,
    name='Product code, or CRC32 of the file',
):
    '''Deferred hash for the libretro playlist ID of a 3DS cartridge image.

       RetroArch's database scanner identifies `.3ds` and `.cci` files by the product code in the header of their
       executable NCCH partition, recorded as `<product code>|serial`. Files with no readable product code, and
       files with other extensions, such as Z3DS images, are identified by the CRC32 of the file as stored,
       recorded as `<CRC32>|crc` with the CRC32 written as 8 uppercase hexadecimal digits.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        data = rom['raw']
        with preserve_stream_position(data):
            if rom.path.suffix.lower() in {'.3ds', '.cci'} and (code := _libretro_product_code(data)) is not None:
                self.__value = f'{code}|serial'
                return

            crc = 0
            data.seek(0)
            while block := data.read(0x10_0000):
                crc = zlib.crc32(block, crc)

        self.__value = f'{crc:08X}|crc'

    @property
    def value(self: Self) -> str:
        return self.__value


class Nintendo3DSCCI(
    _Cartridge,
    name='Nintendo 3DS Cartridge Dump (CCI)',
    id=_CCI_ID,
    file_extensions=frozenset({'.cci', '.3ds'}),
    platform=Platform.NINTENDO_3DS,
    media_types=(ROMMedia.CARTRIDGE,),
    ra_hash=RANotSupported,
    lr_crc=LibRetro3DSID,
    supports_softpatching=False,
    converter=ROMConverter({_ZCCI_ID: _to_cci}),
):
    '''An uncompressed NCSD cartridge image.'''

    __slots__ = ()


class Nintendo3DSZCCI(
    _Cartridge,
    name='Nintendo 3DS Cartridge Dump (ZCCI)',
    id=_ZCCI_ID,
    file_extensions=frozenset({'.zcci', '.z3ds'}),
    platform=Platform.NINTENDO_3DS,
    media_types=(ROMMedia.CARTRIDGE,),
    ra_hash=RANotSupported,
    lr_crc=LibRetro3DSID,
    supports_softpatching=False,
    converter=ROMConverter({_CCI_ID: _to_zcci}),
):
    '''An NCSD cartridge image stored in an Azahar Z3DS wrapper.'''

    __slots__ = ()

    @classmethod
    def _load(cls: type[Nintendo3DSZCCI], file: ROBinary) -> ROBinary:
        return _ZCCIStream(file)


FORMATS: Final = (Nintendo3DSCCI, Nintendo3DSZCCI)
