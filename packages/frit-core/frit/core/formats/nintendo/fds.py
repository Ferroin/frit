# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Nintendo Famicom Disk System disk images.

   A disk side holds a disk information block (code 01, starting with
   ‘*NINTENDO-HVC*’), a file amount block (code 02), and, for each file, a file header
   block (code 03) followed by a file data block (code 04). FDS images hold sides of 65500
   bytes without block CRCs, optionally after a 16-byte fwNES header (‘FDS’, 1A, and the
   number of sides). QD images hold sides of 65536 bytes in which every block is followed
   by its CRC, and TNES images (as used by 3DS Virtual Console releases) hold a 16-byte
   TNES header for mapper 100 and an 8 KiB modified BIOS before QD sides.

   Block CRCs are CRC-16/KERMIT over the block preceded by the 80 byte that ends the gap
   before it, stored little-endian.

   The files of each side are exposed as a directory named `sideNN`, numbered from 1.
   Files are named after their header with trailing spaces and NULs removed; empty or
   repeated names get `~N` appended, where N is the file number. Files after the number
   given by the file amount block (hidden files) are included as long as valid file
   blocks follow.'''

import re

from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING
lazy from typing import cast

from ..platform import Platform
from ...rom.base import FileSizeConstraint, ROMConverter, ROMFSImage
from ...rom.fs.filesystem import _Directory, _Extent, _FilesystemFile, _Stream
from ...rom.hash import LibRetroCRC, RAHeaderlessMD5, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta, parse_ascii, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.magnetic.base import MagneticMedia, MagneticROM, _MagneticROMMeta
lazy from ...file.tempfile import SpooledCompressedTempFile
lazy from ...rom.base import CanonicalData, CanonicalFile, ROMFile, ROMView, ROMViewRole, ViewDerivation
lazy from ...util import copy_file_data, new_output

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path
    from typing import Any, ClassVar, Final, Self

    from ...rom.base import ROM, ROMFSDir, ROMFSFile
    from ...rom.header.core import BaseHeader
    from ...types.file import ROBinary
    from ...types.info import InfoDict

PLATFORM: Final = Platform.NINTENDO_FAMICOM_DISK_SYSTEM

FDS_SIDE: Final = 65500
QD_SIDE: Final = 0x10000
FWNES_HEADER: Final = 0x10
TNES_PREFIX: Final = 0x10 + 0x2000

_FILE_TYPES: Final = ('PRG', 'CHR', 'VRAM')


def kermit_crc(data: bytes) -> int:
    '''Compute the CRC of a block as recorded on disk, including the 80 byte that ends the preceding gap.'''
    crc = 0
    for byte in b'\x80' + data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return crc


@dataclass(frozen=True, slots=True, kw_only=True)
class FDSFileEntry:
    '''A file on a disk side.'''
    number: int
    file_id: int
    name: str
    address: int
    size: int
    file_type: int
    offset: int
    hidden: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class FDSSide:
    '''The parsed blocks of a disk side.'''
    info: bytes
    files: tuple[FDSFileEntry, ...]
    bad_crcs: int


def parse_side(data: bytes, base: int, *, crc: bool) -> FDSSide:
    '''Parse the blocks of a side whose data starts at offset `base` of the image, raising ValueError if it is invalid.'''
    trailer = 2 if crc else 0
    bad = 0
    position = 0

    def block(code: int, length: int) -> bytes:
        nonlocal position, bad
        if position + length + trailer > len(data) or data[position] != code:
            raise ValueError(f'Missing FDS block {code}')
        content = data[position:position + length]
        if crc and int.from_bytes(data[position + length:position + length + 2], 'little') != kermit_crc(content):
            bad += 1
        position += length + trailer
        return content

    info = block(1, 0x38)
    if info[1:0xf] != b'*NINTENDO-HVC*':
        raise ValueError('Invalid FDS disk information block')
    count = block(2, 2)[1]
    files: list[FDSFileEntry] = []
    while position < len(data) and data[position] == 3 and position + 0x10 + trailer < len(data):
        header = block(3, 0x10)
        size = int.from_bytes(header[0xd:0xf], 'little')
        hidden = len(files) >= count
        try:
            block(4, size + 1)
        except ValueError:
            if hidden:
                break
            raise
        files.append(FDSFileEntry(
            number=header[1], file_id=header[2], name=header[3:0xb].decode('latin-1').rstrip(' \0'),
            address=int.from_bytes(header[0xb:0xd], 'little'), size=size, file_type=header[0xf],
            offset=base + position - trailer - size, hidden=hidden,
        ))
    if len(files) < count:
        raise ValueError('FDS side holds fewer files than its file amount block')
    return FDSSide(info=info, files=tuple(files), bad_crcs=bad)


class FDSFile(_FilesystemFile['FDSImage']):
    '''A file on a Famicom Disk System disk.'''
    __slots__ = ('_entry',)

    FORMAT: ClassVar[str] = 'FDS'

    def __init__(self: Self, image: FDSImage, entry: FDSFileEntry, name: str) -> None:
        super().__init__(image._source, image, (_Extent(start=entry.offset, size=entry.size),), name)
        self._entry = entry
        file_type_name = _FILE_TYPES[entry.file_type] if 0 <= entry.file_type < len(_FILE_TYPES) else None
        self._stat_metadata.update(number=entry.number, file_id=entry.file_id, address=entry.address,
                                   file_type=entry.file_type, file_type_name=file_type_name, offset=entry.offset, hidden=entry.hidden)

    @property
    def entry(self: Self) -> FDSFileEntry:
        '''The file header of the file.'''
        return self._entry


class FDSSideDirectory(_Directory['FDSImage']):
    '''The files of one disk side.'''
    __slots__ = ()


class FDSImage(_Stream, ROMFSImage):
    '''The sides of a Famicom Disk System disk image as a filesystem.

       `start` is the offset of the first side, `side_size` the size of each side, and `crc`
       whether blocks are followed by CRCs. Raises ValueError if a side is invalid.'''
    __slots__ = ('_sides', '_children_map')

    FORMAT: ClassVar[str] = 'FDS'

    def __init__(self: Self, source: ROBinary, *, start: int, side_size: int, crc: bool) -> None:
        size = source.seek(0, 2)
        super().__init__(source, (_Extent(start=0, size=size),), '')
        sides = []
        for offset in range(start, size - side_size + 1, side_size):
            sides.append(parse_side(self._at(offset, side_size), offset, crc=crc))
        if not sides:
            raise ValueError('FDS image holds no sides')
        self._sides = tuple(sides)
        children: dict[str, ROMFSDir | ROMFSFile] = {}
        for index, side in enumerate(self._sides, 1):
            name = f'side{index:02}'
            children[name] = FDSSideDirectory(self, iter(self._files(side)), name)
        self._children_map = frozendict(children)

    def _files(self: Self, side: FDSSide) -> list[tuple[str, ROMFSDir | ROMFSFile]]:
        names: set[str] = set()
        files: list[tuple[str, ROMFSDir | ROMFSFile]] = []
        for entry in side.files:
            name = entry.name if entry.name and entry.name not in names else f'{entry.name}~{entry.number}'
            names.add(name)
            files.append((name, FDSFile(self, entry, name)))
        return files

    @property
    def fs_image(self: Self) -> Self:
        return self

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return self._children_map

    @property
    def sides(self: Self) -> tuple[FDSSide, ...]:
        '''The parsed sides.'''
        return self._sides


def _bcd_date(field: str) -> Any:
    def parse(header: BaseHeader) -> str:
        raw = header.fields.get_value(bytes, field)
        return f'{raw[0]:02x}-{raw[1]:02x}-{raw[2]:02x}'
    return parse


def _parse_side(header: BaseHeader) -> str:
    return 'B' if header.fields.get_value(int, 'Side Number') else 'A'


_DISK_INFO_FIELDS: Final = (
    HeaderFieldMeta(name='Block Code', type=FieldType.INTEGER, size=1),
    HeaderFieldMeta(name='Verification', type=FieldType.FIXED_STRING, size=14),
    HeaderFieldMeta(name='Licensee Code', type=FieldType.INTEGER, size=1),
    HeaderFieldMeta(name='Game Name', type=FieldType.FIXED_STRING, size=3),
    HeaderFieldMeta(name='Game Type', type=FieldType.FIXED_STRING, size=1),
    HeaderFieldMeta(name='Game Version', type=FieldType.INTEGER, size=1),
    HeaderFieldMeta(name='Side Number', type=FieldType.INTEGER, size=1),
    HeaderFieldMeta(name='Disk Number', type=FieldType.INTEGER, size=1),
    HeaderFieldMeta(name='Disk Type', type=FieldType.INTEGER, size=1),
    HeaderFieldMeta(name='Unknown 1', type=FieldType.INTEGER, size=1),
    HeaderFieldMeta(name='Boot Read File Code', type=FieldType.INTEGER, size=1),
    HeaderFieldMeta(name='Unknown 2', type=FieldType.FIXED_STRING, size=5),
    HeaderFieldMeta(name='Manufacturing Date', type=FieldType.FIXED_STRING, size=3),
    HeaderFieldMeta(name='Country Code', type=FieldType.INTEGER, size=1),
    HeaderFieldMeta(name='Unknown 3', type=FieldType.FIXED_STRING, size=9),
    HeaderFieldMeta(name='Rewritten Date', type=FieldType.FIXED_STRING, size=3),
    HeaderFieldMeta(name='Unknown 4', type=FieldType.FIXED_STRING, size=2),
    HeaderFieldMeta(name='Disk Writer Serial', type=FieldType.INTEGER, size=2, little_endian=True),
    HeaderFieldMeta(name='Unknown 5', type=FieldType.INTEGER, size=1),
    HeaderFieldMeta(name='Rewrite Count', type=FieldType.INTEGER, size=1),
    HeaderFieldMeta(name='Actual Side', type=FieldType.INTEGER, size=1),
    HeaderFieldMeta(name='Disk Color', type=FieldType.INTEGER, size=1),
    HeaderFieldMeta(name='Disk Version', type=FieldType.INTEGER, size=1),
)

_DISK_INFO_DATA: Final = (
    HeaderDataMeta(name='Verification', type=bytes, validator=validate_via_header_regex, must_validate=True),
    HeaderDataMeta(name='Licensee Code', type=int),
    HeaderDataMeta(name='Game Name', parser=parse_ascii('Game Name')),
    HeaderDataMeta(name='Game Type', parser=parse_ascii('Game Type')),
    HeaderDataMeta(name='Game Version', type=int),
    HeaderDataMeta(name='Side', parser=_parse_side),
    HeaderDataMeta(name='Disk Number', type=int),
    HeaderDataMeta(name='Boot Read File Code', type=int),
    HeaderDataMeta(name='Manufacturing Date', parser=_bcd_date('Manufacturing Date')),
    HeaderDataMeta(name='Country Code', type=int),
)

_DISK_INFO_REGEX: Final = re.compile(rb'\x01\*NINTENDO-HVC\*.{41}', re.DOTALL)


class FDSDiskInfoHeader(
    FixedHeader,
    name='FDS Disk Information Block',
    regex=_DISK_INFO_REGEX,
    offset=0,
    required=True,
    fields=_DISK_INFO_FIELDS,
    data=_DISK_INFO_DATA,
):
    '''Class for the disk information block of the first side of unheadered FDS images.'''
    __slots__ = ()


class FWNESHeader(
    FixedHeader,
    name='fwNES Header',
    regex=re.compile(rb'FDS\x1a.{12}', re.DOTALL),
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(name='Magic', type=FieldType.FIXED_STRING, size=4),
        HeaderFieldMeta(name='Side Count', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Reserved', type=FieldType.FIXED_STRING, size=11),
    ),
    data=(HeaderDataMeta(name='Side Count', type=int),),
):
    '''The 16-byte fwNES prefix and its declared number of disk sides.'''
    __slots__ = ()


class FWNESDiskInfoHeader(
    FixedHeader,
    name='FDS Disk Information Block',
    regex=_DISK_INFO_REGEX,
    offset=FWNES_HEADER,
    required=True,
    fields=_DISK_INFO_FIELDS,
    data=_DISK_INFO_DATA,
):
    '''The first disk information block after the fwNES prefix.'''
    __slots__ = ()


class QDDiskInfoHeader(
    FixedHeader,
    name='FDS Disk Information Block',
    regex=_DISK_INFO_REGEX,
    offset=0,
    required=True,
    fields=_DISK_INFO_FIELDS,
    data=_DISK_INFO_DATA,
):
    '''Class for the disk information block of the first side of QD images.'''
    __slots__ = ()


class TNESQDDiskInfoHeader(
    FixedHeader,
    name='FDS Disk Information Block',
    regex=_DISK_INFO_REGEX,
    offset=TNES_PREFIX,
    required=True,
    fields=_DISK_INFO_FIELDS,
    data=_DISK_INFO_DATA,
):
    '''Class for the disk information block of the first side of TNES QD images.'''
    __slots__ = ()


class TNESFDSHeader(
    FixedHeader,
    name='TNES FDS Header',
    regex=re.compile(rb'TNES\x64\x00{5}..\x00{4}', re.DOTALL),
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(name='Magic', type=FieldType.FIXED_STRING, size=4),
        HeaderFieldMeta(name='Mapper', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Cartridge Fields', type=FieldType.FIXED_STRING, size=5),
        HeaderFieldMeta(name='FDS Info', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Reserved', type=FieldType.FIXED_STRING, size=4),
    ),
    data=(
        HeaderDataMeta(name='Magic', type=bytes, validator=validate_via_header_regex, must_validate=True),
        HeaderDataMeta(name='FDS Info', type=int),
    ),
):
    '''Class for TNES headers of FDS images: ‘TNES’, mapper 100, zero cartridge fields, two FDS bytes of unknown meaning, and zeros.'''
    __slots__ = ()


class FDSHeaderlessMD5(
    RAHeaderlessMD5,
    header_size=FWNES_HEADER,
    header_regex=re.compile(rb'FDS\x1a', re.DOTALL),
):
    '''RetroAchievements hash of FDS images: the MD5 of the image without its fwNES header.'''
    __slots__ = ()


class _FDSDisk(
    MagneticROM,
    meta=_MagneticROMMeta,
    base=True,
):
    '''Base class for Famicom Disk System images, exposing their sides as the `data` part.'''
    __slots__ = ('_filesystem', '_sides')

    _START: ClassVar[int] = 0
    _SIDE: ClassVar[int] = QD_SIDE
    _CRC: ClassVar[bool] = True

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._filesystem: FDSImage | None = None
        try:
            self._filesystem = FDSImage(self._parts['patched'], start=self._START, side_size=self._SIDE, crc=self._CRC)
        except ValueError:
            pass
        patched = self._parts['patched']
        self._sides = ROMFile(file=patched, name='Disk sides', start=self._START, size=patched.size - self._START) if self._START else None
        if self._filesystem is not None:
            self._parts['data'] = self._filesystem
            self._parts['fs0'] = self._filesystem
        if self._sides is not None:
            self._parts['disk_sides'] = self._sides

    @property
    def filesystem(self: Self) -> FDSImage | None:
        '''The sides of the disk, or None if a side is invalid.'''
        return self._filesystem

    @property
    def match_views(self: Self) -> tuple[ROMView, ...]:
        '''The data of the ROM that may be compared against records of individual files, as described for ROM.

           In addition to the views provided by FlatROM, the disk sides are
           provided as a DERIVED view if there is anything in front of them.'''
        sides = self._sides_view()
        return super().match_views if sides is None else (*super().match_views, sides)

    def _sides_view(self: Self) -> ROMView | None:
        if self._sides is None:
            return None
        derivations = {ViewDerivation.HEADER_REMOVED, *((ViewDerivation.PATCHED,) if self.patches else ())}
        return ROMView(
            name=self._sides.name, role=ROMViewRole.DERIVED, data=self._sides, part='disk_sides', derivations=frozenset(derivations),
            header_required=self.META.header_required,
        )

    @property
    def info(self: Self) -> InfoDict:
        filesystem = self._filesystem
        return super().info | {
            'sides': 0 if filesystem is None else len(filesystem.sides),
            'files': 0 if filesystem is None else sum(len(side.files) for side in filesystem.sides),
            'bad_block_crcs': None if filesystem is None or not self._CRC else sum(side.bad_crcs for side in filesystem.sides),
        }


def _convert_side(data: bytes, side: FDSSide, *, to_qd: bool) -> bytes:
    '''Translate block trailers and resize only the padding at the end of this side.'''
    lengths = [0x38, 2]
    for entry in side.files:
        lengths.extend((0x10, 1 + entry.size))
    output = bytearray()
    position = 0
    for length in lengths:
        block = data[position:position + length]
        output.extend(block)
        position += length
        if to_qd:
            output.extend(kermit_crc(block).to_bytes(2, 'little'))
        else:
            position += 2
    size = QD_SIDE if to_qd else FDS_SIDE
    remaining = size - len(output)
    tail = data[position:]
    if remaining < 0 or any(tail[remaining:]):
        raise ValueError('Disk side does not fit in the target format')
    output.extend(tail[:remaining])
    return bytes(output).ljust(size, b'\0')


def _convert_disk(rom: ROM, target: Path, *, to_qd: bool = False, fwnes: bool = False) -> None:
    '''Convert patched sides, preserving their exact bytes when only the wrapper changes.'''
    disk = cast(_FDSDisk, rom)
    source = disk['patched']
    position = source.tell()
    try:
        count, extra = divmod(source.seek(0, 2) - disk._START, disk._SIDE)
        if count < 1 or extra:
            raise ValueError('Image must contain whole disk sides')
        if fwnes and count > 255:
            raise ValueError('A fwNES header can represent at most 255 sides')
        prefix = b'FDS\x1a' + count.to_bytes(1) + bytes(11) if fwnes else b''
        if disk._CRC == to_qd:
            with new_output(target) as output:
                output.write(prefix)
                copy_file_data(source, output, source_offset=disk._START, target_offset=len(prefix))
            return

        filesystem = disk.filesystem
        if filesystem is None:
            raise ValueError('Cannot convert an image with invalid disk blocks')
        source.seek(disk._START)
        with SpooledCompressedTempFile() as converted:
            converted.write(prefix)
            for side in filesystem.sides:
                converted.write(_convert_side(source.read(disk._SIDE), side, to_qd=to_qd))
            with new_output(target) as output:
                copy_file_data(converted, output)
    finally:
        source.seek(position)


class FDS(
    _FDSDisk,
    meta=_MagneticROMMeta,
    name='Nintendo Famicom Disk System Disk Image (FDS)',
    id='nintendo-fds',
    aliases=frozenset({
        'fds',
    }),
    file_extensions=frozenset({
        '.fds',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.QUICK_DISK,),
    headers=(
        FDSDiskInfoHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=FDS_SIDE,
        alignment=FDS_SIDE,
    ),
    converter=ROMConverter({
        'nintendo-fds-fwnes': _convert_disk,
        'nintendo-fds-qd': _convert_disk,
        'nintendo-fds-qd-tnes': _convert_disk,
    }),
    ra_hash=FDSHeaderlessMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for Famicom Disk System images in unheadered FDS format.'''
    __slots__ = ()

    _SIDE: ClassVar[int] = FDS_SIDE
    _CRC: ClassVar[bool] = False


class FDSFWNES(
    _FDSDisk,
    meta=_MagneticROMMeta,
    name='Nintendo Famicom Disk System Disk Image (fwNES)',
    id='nintendo-fds-fwnes',
    header_required=False,
    aliases=frozenset({'fds-fwnes'}),
    file_extensions=frozenset({'.fds'}),
    platform=PLATFORM,
    media_types=(MagneticMedia.QUICK_DISK,),
    headers=(FWNESHeader, FWNESDiskInfoHeader),
    file_size=FileSizeConstraint(minimum=FWNES_HEADER + FDS_SIDE, alignment=FDS_SIDE, alignment_offset=FWNES_HEADER),
    converter=ROMConverter({
        'nintendo-fds': partial(_convert_disk, fwnes=True),
        'nintendo-fds-qd': partial(_convert_disk, fwnes=True),
        'nintendo-fds-qd-tnes': partial(_convert_disk, fwnes=True),
    }),
    ra_hash=FDSHeaderlessMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''FDS disk sides preceded by a fwNES header.'''
    __slots__ = ()

    _START: ClassVar[int] = FWNES_HEADER
    _SIDE: ClassVar[int] = FDS_SIDE
    _CRC: ClassVar[bool] = False

    @property
    def canonical_data(self: Self) -> CanonicalData | None:
        '''The disk sides without the fwNES header, as described for ROM.'''
        view = self._sides_view()
        assert view is not None
        return CanonicalData(files=(CanonicalFile(view=view, ending='.fds'),))


class FDSQD(
    _FDSDisk,
    meta=_MagneticROMMeta,
    name='Nintendo Famicom Disk System Disk Image (QD)',
    id='nintendo-fds-qd',
    aliases=frozenset({
        'fds-qd',
    }),
    file_extensions=frozenset({
        '.qd',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.QUICK_DISK,),
    headers=(
        QDDiskInfoHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=QD_SIDE,
        alignment=QD_SIDE,
    ),
    converter=ROMConverter({
        'nintendo-fds': partial(_convert_disk, to_qd=True),
        'nintendo-fds-fwnes': partial(_convert_disk, to_qd=True),
        'nintendo-fds-qd-tnes': partial(_convert_disk, to_qd=True),
    }),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for Famicom Disk System images in plain QD format, with block CRCs.'''
    __slots__ = ()


class FDSQDTNES(
    _FDSDisk,
    meta=_MagneticROMMeta,
    name='Nintendo Famicom Disk System Disk Image (QD in TNES)',
    id='nintendo-fds-qd-tnes',
    aliases=frozenset({
        'fds-qd-tnes',
    }),
    file_extensions=frozenset({
        '.qd',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.QUICK_DISK,),
    headers=(
        TNESFDSHeader,
        TNESQDDiskInfoHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=TNES_PREFIX + QD_SIDE,
        alignment=QD_SIDE,
        alignment_offset=TNES_PREFIX,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for Famicom Disk System images from 3DS Virtual Console releases: a TNES header, a modified BIOS, and QD sides.'''
    __slots__ = ()

    _START: ClassVar[int] = TNES_PREFIX


#: The formats provided by this module.
FORMATS: Final = (
    FDS,
    FDSFWNES,
    FDSQD,
    FDSQDTNES,
)
