# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for Microsoft Xbox game disc images.

   Xbox game discs (XGD) hold a DVD-Video partition followed by a game partition holding an XDVDFS filesystem, which
   starts 0x18300000 bytes into the disc, as probed by extract-xiso (https://github.com/XboxDev/extract-xiso) and
   RetroArch (libretro-common/formats/xdvdfs/xdvdfs.c). Images of the whole disc (ISO images, as catalogued by Redump)
   and images of only the game partition (XISO images) are supported, along with CCI images holding either.

   A disc is recognized when its game partition holds an XDVDFS filesystem whose root directory holds a `default.xbe`
   file, matched without regard to ASCII case, that starts with the XBE magic `XBEH` and holds the first 0xB0 bytes of
   its certificate. The XBE header and certificate layouts follow the Xbox Development Wiki (https://xboxdevwiki.net/Xbe)
   and the .XBE File Format document by Caustik (http://www.caustik.com/cxbx/download/xbe.htm).
'''

import re
import struct
import sys

from dataclasses import dataclass
from enum import StrEnum, unique
from typing import TYPE_CHECKING, cast
lazy from array import array
lazy from bisect import bisect_right
lazy from pathlib import Path

lazy from lz4.block import LZ4BlockError, compress as lz4_compress, decompress as lz4_decompress

from ..platform import Platform
from ...rom.base import CompoundROMFormat, ROMFile, ROMFSFile
from ...rom.convert import ROMConverter
from ...rom.hash import DeferredHash, RANotSupported
from ...rom.optical.base import OPTICAL_MEDIA_TYPES, LibRetroDescriptorCRC, OpticalMedia, OpticalROM, SiblingFiles, _OpticalROMMeta
from ...types.exceptions import FRITException
from ...types.format import PRIORITY_MULTI_FILE
lazy from ...file import open_file, retain_loaded_resources, retain_opened_file
lazy from ...file.expansion import check_expanded_size
lazy from ...rom.fs.xdvdfs import XDVDFSImage, has_volume_descriptor, lookup
lazy from ...rom.optical.block import BlockImage, read_extents
lazy from ...rom.optical.convert import open_output
lazy from ...types.format import FormatMatch, InvalidFormat
lazy from ...util import copy_file_data, stream_lock

if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping, Sequence
    from typing import Any, BinaryIO, Final, Self

    from ...file import FileObjectInfo
    from ...file.patch import Patch
    from ...rom.base import ROM, ROMPart
    from ...types.file import ROBinary
    from ...types.info import InfoDict, InfoProp

# Reading and writing of CCI (Cerbios Compressed Image) Xbox disc images.
#  The layout follows the reader and writer in Team Resurgent's XboxToolkit (https://github.com/Team-Resurgent/XboxToolkit,
# XboxToolkit/CCIContainerReader.cs, XboxToolkit/Internal/Decoders/CCISectorDecoder.cs, and
# XboxToolkit/ContainerUtility.cs). All integers are little-endian.
#  - A 32-byte header holds the magic `CCIM`, the header size (32), the decoded size of the image in bytes, the offset
#   of the index, the block size (2048), the version (1), and the index alignment (2), followed by two reserved bytes.
# - The index holds one 32-bit entry per block and a final entry marking the end of the last block. The low 31 bits of
#   each entry are the offset of the block shifted right by the index alignment, and the top bit marks the block as
#   LZ4-compressed.
# - A block that is not marked as compressed and is exactly 2048 bytes long is stored as is. Any other block holds a
#   byte giving the number of padding bytes at its end, a raw LZ4 block, and the padding.
#  Images may be split into several files, named with `.1`, `.2`, and so on before the extension, each with its own
# header and index, whose decoded data is joined in order of the numbers.

CCI_MAGIC: Final = b'CCIM'
BLOCK_SIZE: Final = 0x800

_HEADER: Final = struct.Struct('<4sIQQIBBH')
_ALIGNMENT: Final = 2
_VERSION: Final = 1
_COMPRESSED: Final = 0x8000_0000
_OFFSET: Final = 0x7fff_ffff
# XboxToolkit keeps a compressed block only if it is shorter than this, leaving room for the padding byte and padding.
_MAX_COMPRESSED: Final = BLOCK_SIZE - (4 + (1 << _ALIGNMENT))
_ZERO_BLOCK: Final = bytes(BLOCK_SIZE)
_SPLIT_NAME: Final = re.compile(r'(?s)(.*)\.([0-9]+)(\.[^.]*)')


def split_part_name(name: str) -> tuple[str, int, str] | None:
    '''Split the name of a file of a split image into the name before its part number, the number, and its extension.

       None is returned for names without a part number before the extension.'''
    match = _SPLIT_NAME.fullmatch(name)
    return None if match is None else (match[1], int(match[2]), match[3])


class _Part:
    '''The header and index of one file of a CCI image.'''
    __slots__ = ('blocks', 'index', 'stream')

    def __init__(self: _Part, stream: ROBinary) -> None:
        self.stream = stream
        with stream_lock(stream):
            file_size = stream.seek(0, 2)
            stream.seek(0)
            header = stream.read(_HEADER.size)

        if len(header) != _HEADER.size:
            raise ValueError('Truncated CCI header')

        magic, header_size, size, index_offset, block_size, version, alignment, _ = _HEADER.unpack(header)

        if (magic != CCI_MAGIC or header_size != _HEADER.size or block_size != BLOCK_SIZE or version != _VERSION
                or alignment != _ALIGNMENT or not size or size % BLOCK_SIZE):
            raise ValueError('Invalid or unsupported CCI header')

        self.blocks = size // BLOCK_SIZE
        table_size = (self.blocks + 1) * 4

        if index_offset < _HEADER.size or index_offset + table_size > file_size:
            raise ValueError('CCI index outside file')

        with stream_lock(stream):
            stream.seek(index_offset)
            table = stream.read(table_size)

        self.index = array('I', table)

        if self.index.itemsize != 4:  # pragma: no cover - all supported platforms have 32-bit unsigned ints.
            raise ValueError('Unsupported platform integer size')

        if sys.byteorder == 'big':  # pragma: no cover - the test platforms are little-endian.
            self.index.byteswap()

        if (self.index[0] & _OFFSET) << _ALIGNMENT < _HEADER.size or (self.index[-1] & _OFFSET) << _ALIGNMENT > index_offset:
            raise ValueError('Invalid CCI block offsets')

    def read_blocks(self: _Part, first: int, count: int) -> Iterator[bytes]:
        indices = range(first, first + count)
        offsets = tuple((entry & _OFFSET) << _ALIGNMENT for entry in self.index[first:first + count + 1])
        extents = ((start, max(0, end - start)) for start, end in zip(offsets, offsets[1:]))
        for index, data in zip(indices, read_extents(self.stream, extents, truncated='Truncated CCI block'), strict=True):
            yield self._decode_block(self.index[index], data)

    def _decode_block(self: _Part, entry: int, data: bytes) -> bytes:
        if not data:
            raise ValueError('Invalid CCI block offsets')
        if not entry & _COMPRESSED and len(data) == BLOCK_SIZE:
            return data

        padding = data[0]

        if padding + 1 >= len(data):
            raise ValueError('Invalid CCI block padding')

        try:
            output = cast('bytes', lz4_decompress(memoryview(data)[1:len(data) - padding], uncompressed_size=BLOCK_SIZE))
        except LZ4BlockError as exc:
            raise ValueError('Invalid CCI LZ4 block') from exc

        if len(output) != BLOCK_SIZE:
            raise ValueError('Invalid decoded CCI block size')

        return output


def open_cci(streams: Sequence[ROBinary], *, name: str, max_size: int) -> BlockImage:
    '''Decode a CCI image from the streams of its files, in order, of at most `max_size` decoded bytes.

       Raises ValueError for invalid headers and indexes when opening, and for invalid blocks when they are read.'''
    parts = tuple(map(_Part, streams))
    starts = [0]

    for part in parts:
        starts.append(starts[-1] + part.blocks)

    if starts[-1] * BLOCK_SIZE > max_size:
        raise ValueError('CCI image exceeds disc capacity')

    def read_blocks(first: int, count: int) -> Iterator[bytes]:
        stop = first + count
        part = bisect_right(starts, first) - 1
        while first < stop:
            end = min(stop, starts[part + 1])
            yield from parts[part].read_blocks(first - starts[part], end - first)
            first = end
            part += 1

    check_expanded_size(starts[-1] * BLOCK_SIZE)
    return BlockImage(read_blocks, block_size=BLOCK_SIZE, size=starts[-1] * BLOCK_SIZE, name=name)


def _compress(block: bytes) -> bytes:
    return cast('bytes', lz4_compress(block, mode='high_compression', compression=12, store_size=False))


def write_cci(source: ROBinary, output: BinaryIO) -> None:
    '''Write the data of a stream as a single-file CCI image, compressing blocks as XboxToolkit does.

       Each block is compressed with LZ4 at the highest compression level, and is stored compressed only if that saves
       at least 9 bytes. Raises ValueError if the data is empty, is not a whole number of 2048-byte blocks, or would
       place blocks beyond the offsets the index can hold.'''
    size = source.seek(0, 2)

    if not size or size % BLOCK_SIZE:
        raise ValueError('CCI images must hold a positive whole number of 2048-byte blocks')

    index = array('I')
    position = _HEADER.size
    output.write(bytes(_HEADER.size))
    source.seek(0)
    pending = bytearray()
    zero: bytes | None = None

    for _ in range(size // BLOCK_SIZE):
        block = source.read(BLOCK_SIZE)

        if len(block) != BLOCK_SIZE:
            raise ValueError('Truncated CCI source data')

        # Unused sectors are commonly zero, so their encoding is reused rather than compressed again.
        if block == _ZERO_BLOCK:
            if zero is None:
                zero = _compress(block)
            compressed = zero
        else:
            compressed = _compress(block)

        if position >> _ALIGNMENT >= _COMPRESSED:
            raise ValueError('CCI image too large for its index')

        if len(compressed) < _MAX_COMPRESSED:
            padding = -(len(compressed) + 1) % (1 << _ALIGNMENT)
            index.append(position >> _ALIGNMENT | _COMPRESSED)
            pending += bytes((padding,)) + compressed + bytes(padding)
            position += 1 + len(compressed) + padding
        else:
            index.append(position >> _ALIGNMENT)
            pending += block
            position += BLOCK_SIZE

        if len(pending) >= 0x10_0000:
            output.write(pending)
            pending.clear()

    if position >> _ALIGNMENT >= _COMPRESSED:
        raise ValueError('CCI image too large for its index')

    index.append(position >> _ALIGNMENT)

    if sys.byteorder == 'big':  # pragma: no cover - the test platforms are little-endian.
        index.byteswap()

    output.write(pending)
    output.write(index.tobytes())
    output.seek(0)
    output.write(_HEADER.pack(CCI_MAGIC, _HEADER.size, size, position, BLOCK_SIZE, _VERSION, _ALIGNMENT, 0))


PLATFORM: Final = Platform.MICROSOFT_XBOX

#: The offset of the game partition within an image of a whole Xbox game disc.
GAME_PARTITION_OFFSET: Final = 0x1830_0000

_MAX_SIZE: Final = OPTICAL_MEDIA_TYPES[OpticalMedia.XGD].max_size
_ERRORS: Final = (FRITException, KeyError, NotImplementedError, OSError, ValueError)

_XBE_MAGIC: Final = b'XBEH'
# XBE header fields from offset 0x104: the base address, the sizes of the headers, the image, and the image header, the
# timestamp, and the certificate address.
_XBE_HEADER: Final = struct.Struct('<IIIIII')
_XBE_HEADER_OFFSET: Final = 0x104
# The certificate fields parsed: its size, its timestamp, the title ID, the title name, the alternate title IDs, the
# allowed media, the game region, the game ratings, the disk number, and the version.
_CERTIFICATE: Final = struct.Struct('<III80s64sIIIII')


class NotXboxDisc(FRITException, ValueError):
    '''Raised when a disc image does not have the structure of an Xbox game disc.'''
    __slots__ = ()


@unique
class XboxRegion(StrEnum):
    '''Enumeration of the game region flags of an XBE certificate.'''
    __slots__ = ()
    NORTH_AMERICA = 'North America'
    JAPAN = 'Japan'
    REST_OF_WORLD = 'Rest of World'
    MANUFACTURING = 'Manufacturing'


_REGIONS: Final = frozendict({
    0x1: XboxRegion.NORTH_AMERICA,
    0x2: XboxRegion.JAPAN,
    0x4: XboxRegion.REST_OF_WORLD,
    0x8000_0000: XboxRegion.MANUFACTURING,
})


@dataclass(frozen=True, slots=True, kw_only=True)
class _Disc:
    '''The structure of an Xbox game disc.'''
    partition_offset: int
    filesystem: XDVDFSImage
    certificate: frozendict[str, InfoProp]
    has_xex: bool


def parse_certificate(data: bytes) -> frozendict[str, InfoProp]:
    '''Parse the first 0xB0 bytes of an XBE certificate.

       Returns its size, timestamp, title ID, title name (decoded as UTF-16LE up to the first NUL character), alternate
       title IDs (leaving out unused zero entries), allowed media flags, game region flags, game ratings, disk number, and
       version. Raises ValueError if the data is too short.'''
    if len(data) < _CERTIFICATE.size:
        raise ValueError('Truncated XBE certificate')

    size, timestamp, title_id, name, alternates, media, region, ratings, disk, version = _CERTIFICATE.unpack_from(data)

    return frozendict({
        'size': size,
        'timestamp': timestamp,
        'title_id': title_id,
        'title_name': name.decode('utf-16-le', 'replace').split('\0', 1)[0],
        'alternate_title_ids': tuple(value for value, in struct.iter_unpack('<I', alternates) if value),
        'allowed_media': media,
        'game_region': region,
        'game_ratings': ratings,
        'disk_number': disk,
        'version': version,
    })


def title_serial(title_id: int) -> str | None:
    '''The serial number of a title ID, as formatted by xbox_title_serial() in RetroArch (tasks/task_database_cue.c).

       This is the publisher code in the top two bytes, a hyphen, and the game number in the low 16 bits, written in
       decimal with at least 3 digits, such as `MS-004` for 0x4D530004. None is returned if either byte of the publisher
       code is not an ASCII uppercase letter or digit.'''
    publisher = bytes((title_id >> 24, title_id >> 16 & 0xff))

    if not all(chr(value).isascii() and (chr(value).isupper() or chr(value).isdigit()) for value in publisher):
        return None

    return f'{publisher.decode('ascii')}-{title_id & 0xffff:03}'


def _read_exact(file: ROMFSFile, offset: int, size: int) -> bytes:
    file.seek(offset)
    data = file.read(size)

    if len(data) != size:
        raise NotXboxDisc('default.xbe ends early')

    return data


def _analyze(data: ROBinary, offsets: Sequence[int]) -> _Disc:
    '''Check that an image has the structure of an Xbox game disc with its game partition at one of `offsets`.

       Raises NotXboxDisc if it does not, or ValueError for malformed filesystems.'''
    size = data.seek(0, 2)
    offset = next((offset for offset in offsets if has_volume_descriptor(data, offset)), None)

    if offset is None:
        raise NotXboxDisc('No XDVDFS volume descriptor found')

    filesystem = XDVDFSImage(ROMFile(file=data, start=offset, size=size - offset, name='Game partition'), name='XDVDFS')
    executable = lookup(filesystem, 'default.xbe')

    if not isinstance(executable, ROMFSFile):
        raise NotXboxDisc('default.xbe not found')

    if _read_exact(executable, 0, 4) != _XBE_MAGIC:
        raise NotXboxDisc('default.xbe is not an XBE executable')

    base, *_, certificate_address = _XBE_HEADER.unpack(_read_exact(executable, _XBE_HEADER_OFFSET, _XBE_HEADER.size))

    if certificate_address < base:
        raise NotXboxDisc('XBE certificate outside default.xbe')

    certificate = parse_certificate(_read_exact(executable, certificate_address - base, _CERTIFICATE.size))

    return _Disc(
        partition_offset=offset,
        filesystem=filesystem,
        certificate=certificate,
        has_xex=isinstance(lookup(filesystem, 'default.xex'), ROMFSFile),
    )


class LibRetroXboxSerial(
    DeferredHash,
    name='Disc serial number',
):
    '''Deferred hash for the libretro playlist ID of an Xbox ISO or XISO image.

       RetroArch's database scanner identifies these images only by the serial number described for title_serial(),
       recording the ID as `<serial>|serial`. It reads `default.xex` in preference to `default.xbe`, and does not fall
       back to a CRC32, so the value is `Not Supported` when the serial number cannot be formed or the root directory
       also holds a `default.xex` file.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        if not isinstance(rom, XboxDisc):
            raise TypeError('LibRetroXboxSerial can only hash Xbox disc images')

        serial = None if rom._disc.has_xex else rom.serial
        self.__value = 'Not Supported' if serial is None else f'{serial}|serial'

    @property
    def value(self: Self) -> str:
        return self.__value


class XboxDisc(
    OpticalROM,
    meta=_OpticalROMMeta,
    base=True,
):
    '''Base class for Xbox game disc images.

       In addition to the parts required by OpticalROM, `track01` is the decoded data of the whole image, as Xbox game
       discs have no tracks, and `fs0` is the XDVDFS filesystem of the game partition. The `data` part is the same data
       as `track01`. Standard digests cover it when both partitions are present.

       Raises frit.core.types.format.InvalidFormat if the image is not an Xbox game disc.'''
    __slots__ = (
        '__data',
        '__disc',
    )

    #: The offsets within the decoded image at which the game partition may start, in the order they are tried.
    _PARTITION_OFFSETS: tuple[int, ...] = ()

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = (), **kwargs: Any) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)

        try:
            opened = open_file(path, skip_container_formats=skip_container_formats)
            with retain_opened_file(opened):
                self.__data, files = self._load(opened, skip_container_formats=skip_container_formats)
                with retain_loaded_resources(self.__data, *(stream for _, stream in files), borrowed=(opened.file, opened.unpatched_file)):
                    self.__disc = _analyze(self.__data, self._PARTITION_OFFSETS)
        except _ERRORS as exc:
            raise InvalidFormat(f'{path} is not an Xbox game disc image: {exc}') from exc

        self._parts['raw'] = ROMFile(file=opened.unpatched_file, name=path.name)

        for index, (name, stream) in enumerate(files, 1):
            self._parts[f'file{index:02}'] = ROMFile(file=stream, name=name)

        self._parts['data'] = ROMFile(file=self.__data, name='ROM data')
        self._parts['track01'] = ROMFile(file=self.__data, name='Track 01')
        self._parts['fs0'] = self.__disc.filesystem

    @classmethod
    def _load(
        cls: type[XboxDisc], file: FileObjectInfo, *, skip_container_formats: Collection[str] = (),
    ) -> tuple[ROBinary, tuple[tuple[str, ROBinary], ...]]:
        '''Return the decoded disc data of an image opened by frit.core.file.open_file(), and any other files it uses.

           The other files are given as pairs of their names and data, leaving out the file that was opened. Raises
           ValueError, KeyError, NotImplementedError, OSError, or a FRITException if the file is not a disc image in
           the format of the class.'''
        raise NotImplementedError

    @classmethod
    def _match_format(
        cls: type[XboxDisc],
        file: Path | FileObjectInfo,
        *args: Any,
        patches: Sequence[str | Path | Patch] = (),
        autopatch: bool = False,
        skip_container_formats: Collection[str] = (),
        ignore_extensions: bool = False,
        **kwargs: Any,
    ) -> FormatMatch:
        base_match = super()._match_format(
            file,
            skip_container_formats=skip_container_formats,
            ignore_extensions=ignore_extensions,
        )

        if base_match is FormatMatch.UNDETECTABLE:
            return base_match

        try:
            if isinstance(file, Path):
                with open_file(file, skip_container_formats=skip_container_formats) as opened:
                    _analyze(cls._load(opened, skip_container_formats=skip_container_formats)[0], cls._PARTITION_OFFSETS)
            else:
                _analyze(cls._load(file, skip_container_formats=skip_container_formats)[0], cls._PARTITION_OFFSETS)
        except _ERRORS:
            return FormatMatch.BAD_STRUCTURE

        return FormatMatch.FULL_MATCH if base_match is FormatMatch.EXTENSION_MATCH else FormatMatch.STRUCTURE_MATCH

    @property
    def _hash_data(self: Self) -> ROMPart:
        return self._parts['data']

    @property
    def _whole_hash_data(self: Self) -> ROMPart | None:
        return self._hash_data if self.partition_offset == GAME_PARTITION_OFFSET else None

    @property
    def _disc(self: Self) -> _Disc:
        return self.__disc

    @property
    def media(self: Self) -> OpticalMedia:
        '''The media type, which is always an Xbox game disc, as the images hold no media metadata.'''
        return OpticalMedia.XGD

    @property
    def filesystem(self: Self) -> XDVDFSImage:
        '''The XDVDFS filesystem of the game partition.'''
        return self.__disc.filesystem

    @property
    def partition_offset(self: Self) -> int:
        '''The offset of the game partition within the decoded image: 0x18300000 for whole discs, or 0 otherwise.'''
        return self.__disc.partition_offset

    @property
    def certificate(self: Self) -> frozendict[str, InfoProp]:
        '''The certificate of `default.xbe`, as parsed by parse_certificate().'''
        return self.__disc.certificate

    @property
    def title_id(self: Self) -> int:
        '''The title ID from the certificate of `default.xbe`.'''
        return cast(int, self.__disc.certificate['title_id'])

    @property
    def title_name(self: Self) -> str:
        '''The title name from the certificate of `default.xbe`.'''
        return cast(str, self.__disc.certificate['title_name'])

    @property
    def regions(self: Self) -> tuple[XboxRegion, ...]:
        '''The regions flagged in the game region of the certificate of `default.xbe`.'''
        flags = cast(int, self.__disc.certificate['game_region'])
        return tuple(region for flag, region in _REGIONS.items() if flags & flag)

    @property
    def serial(self: Self) -> str | None:
        '''The serial number derived from the title ID, as for title_serial().'''
        return title_serial(self.title_id)

    @property
    def disc_regions(self: Self) -> frozendict[str, tuple[ROMPart, ...]]:
        return frozendict({
            'whole_disc': (self._parts['track01'],),
        })

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'title_id': f'{self.title_id:08X}',
            'title_name': self.title_name,
            'regions': cast('InfoProp', self.regions),
            'partition_offset': self.partition_offset,
            'certificate': cast('InfoProp', self.certificate),
        }


def _check_size(data: ROBinary) -> ROBinary:
    size = data.seek(0, 2)

    if not 0 < size <= _MAX_SIZE or size % 0x800:
        raise ValueError('Image is empty, exceeds disc capacity, or is not a whole number of 2048-byte sectors')

    return data


def _partition(rom: ROM) -> ROMFile:
    assert isinstance(rom, XboxDisc)
    data = rom['data']
    return ROMFile(file=data, start=rom.partition_offset, size=data.size - rom.partition_offset, name='Game partition')


def _convert_partition(rom: ROM, target: Path) -> None:
    with open_output(target) as output:
        copy_file_data(_partition(rom), output)


def _convert_whole_disc(rom: ROM, target: Path) -> None:
    assert isinstance(rom, XboxDisc)

    if rom.partition_offset != GAME_PARTITION_OFFSET:
        raise InvalidFormat('The image holds only the game partition, without the rest of the disc')

    with open_output(target) as output:
        copy_file_data(rom['data'], output)


def _convert_cci(rom: ROM, target: Path) -> None:
    with open_output(target) as output:
        try:
            write_cci(rom['data'], output)
        except ValueError as exc:
            raise InvalidFormat(str(exc)) from exc


class XboxISO(
    XboxDisc,
    meta=_OpticalROMMeta,
    name='Microsoft Xbox Disc Image (ISO)',
    id='microsoft-xbox-iso',
    aliases=frozenset({
        'xbox-iso',
    }),
    file_extensions=frozenset({
        '.iso',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.XGD,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroXboxSerial,
    converter=ROMConverter({
        'microsoft-xbox-cci': _convert_whole_disc,
    }),
):
    '''Images of a whole Xbox game disc, holding the DVD-Video partition and the game partition, as Redump catalogues them.'''
    __slots__ = ()

    _PARTITION_OFFSETS = (GAME_PARTITION_OFFSET,)

    @classmethod
    def _load(
        cls: type[XboxISO], file: FileObjectInfo, *, skip_container_formats: Collection[str] = (),
    ) -> tuple[ROBinary, tuple[tuple[str, ROBinary], ...]]:
        return _check_size(file.file), ()


class XboxXISO(
    XboxDisc,
    meta=_OpticalROMMeta,
    name='Microsoft Xbox Disc Image (XISO)',
    id='microsoft-xbox-xiso',
    aliases=frozenset({
        'xbox-xiso',
    }),
    file_extensions=frozenset({
        '.iso',
        '.xiso',
    }),
    preferred_extension='.iso',
    platform=PLATFORM,
    media_types=(
        OpticalMedia.XGD,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroXboxSerial,
    converter=ROMConverter({
        'microsoft-xbox-cci': _convert_partition,
        'microsoft-xbox-iso': _convert_partition,
    }),
):
    '''Images of only the game partition of an Xbox game disc, as created by extract-xiso and xdvdfs.'''
    __slots__ = ()

    _PARTITION_OFFSETS = (0,)

    @classmethod
    def _load(
        cls: type[XboxXISO], file: FileObjectInfo, *, skip_container_formats: Collection[str] = (),
    ) -> tuple[ROBinary, tuple[tuple[str, ROBinary], ...]]:
        return _check_size(file.file), ()


class XboxCCI(
    XboxDisc,
    meta=_OpticalROMMeta,
    name='Microsoft Xbox Disc Image (CCI)',
    id='microsoft-xbox-cci',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'xbox-cci',
    }),
    file_extensions=frozenset({
        '.cci',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.XGD,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
    converter=ROMConverter({
        'microsoft-xbox-iso': _convert_cci,
        'microsoft-xbox-xiso': _convert_cci,
    }),
):
    '''Xbox game disc images in CCI format, holding either a whole disc or only its game partition.

       Images are decoded as described for the CCI helpers above. An image whose name has a part number
       before its extension, such as `Game.1.cci`, is the first file of a split image, and the following parts are
       found next to it by incrementing the number until a part is missing. `file01` and onwards are those following
       parts. Opening any other part of a split image fails. RetroArch's database scanner does not decode CCI images,
       so the libretro ID is the CRC32 of the opened file.'''
    __slots__ = ()

    _PARTITION_OFFSETS = (0, GAME_PARTITION_OFFSET)

    @property
    def _shared_names(self: Self) -> Mapping[str, str]:
        name = self.path.name
        split = split_part_name(name)
        shared = len(self.path.stem if split is None else split[0])
        return frozendict((file, file[shared:]) for file in (name, *self._separate_names))

    @classmethod
    def _load(
        cls: type[XboxCCI], file: FileObjectInfo, *, skip_container_formats: Collection[str] = (),
    ) -> tuple[ROBinary, tuple[tuple[str, ROBinary], ...]]:
        name = file.path.name
        split = split_part_name(name)
        files: list[tuple[str, ROBinary]] = []

        if split is not None:
            prefix, number, extension = split

            if number != 1:
                raise ValueError('Split CCI images must be opened from their first part')

            siblings = SiblingFiles(file.path.parent, skip_container_formats)

            while True:
                part_name = f'{prefix}.{number + len(files) + 1}{extension}'

                try:
                    files.append((part_name, siblings[part_name]))
                except KeyError:
                    break

        image = open_cci((file.file, *(stream for _, stream in files)), name=name, max_size=_MAX_SIZE)
        return image, tuple(files)


MICROSOFT_XBOX: Final = CompoundROMFormat(
    name='Microsoft Xbox Disc Image',
    id='microsoft-xbox',
    aliases=frozenset({
        'xbox',
    }),
    platform=PLATFORM,
    formats=(
        XboxISO,
        XboxXISO,
        XboxCCI,
    ),
)


#: The formats provided by this module.
FORMATS: Final = (
    MICROSOFT_XBOX,
    XboxCCI,
    XboxISO,
    XboxXISO,
)
