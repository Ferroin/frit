# Copyright (c) 2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the conversion of floppy disk images to TeleDisk images.'''

from io import BytesIO
from typing import TYPE_CHECKING
lazy import struct

lazy from binascii import crc_hqx
lazy from random import Random

import pytest

from frit.core.registry import FORMAT_REGISTRY
from frit.core.rom.magnetic.disk.d88 import MEDIA_2HD, read_d88
from frit.core.rom.magnetic.disk.mfm import decode_mfm_sectors, read_mfm_track, track_reader
from frit.core.rom.magnetic.disk.td0_convert import td0_converter, td0_from_d88, td0_from_dsk_image, td0_from_fdi, td0_from_image, td0_from_mfm
from tests import disk_images
from tests.disk_images import Sector, split
lazy from frit.core.rom.magnetic.disk.td0 import read_td0_sectors
lazy from tests.core.formats.microsoft.helpers import floppy

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from frit.core.rom.magnetic.disk.td0 import TD0Disk
    from tests.disk_images import Disk

_FLAGS = {(False, False): 0, (False, True): 2, (True, False): 4, (True, True): 6}


def _data(cylinders: int, sides: int, sectors: int, size: int) -> bytearray:
    '''Return data that differs between all sectors, but can be compressed.'''
    return bytearray(b''.join(
        index.to_bytes(2, 'little') * 8 + Random(index).randbytes(16) + bytes(size - 32) for index in range(cylinders * sides * sectors)
    ))


def _trdos(tracks: int = 80, sides: int = 2) -> bytes:
    disk = _data(tracks, sides, 16, 256)
    disk[:0x1000] = bytes(0x1000)
    disk[0x8e3] = {(80, 2): 0x16, (40, 2): 0x17, (80, 1): 0x18, (40, 1): 0x19}[tracks, sides]
    disk[0x8e7] = 0x10
    return bytes(disk)


def _mgt() -> bytes:
    disk = _data(80, 2, 10, 512)
    disk[:20 * 512] = bytes(20 * 512)
    disk[0:15] = b'\x04EXAMPLE   \0\x01\x80\x01'
    return bytes(disk)


def _sequential(data: bytes, track_size: int) -> bytes:
    tracks = [data[offset:offset + track_size] for offset in range(0, len(data), track_size)]
    return b''.join(tracks[::2] + tracks[1::2])


def _mdos(tracks: int) -> bytes:
    disk = _data(tracks, 2, 9, 512)
    disk[:15 * 512] = bytes(15 * 512)
    disk[204:208] = b'SDOS'
    return bytes(disk)


def _opus() -> bytes:
    disk = _data(40, 1, 18, 256)
    disk[:0x800] = bytes(0x800)
    disk[:5] = b'\x18\x05\x28\x12\x40'
    disk[256:272] = b'\xff\0\0\0\x06\0TEST DISK '
    disk[272:288] = b'\x0c\0\x07\0\x07\0EXAMPLE   '
    disk[288:304] = b'\0\0\xcf\x02\xff\xffEND       '
    return bytes(disk)


def _n88(sides: int = 2) -> bytes:
    disk = _data(40, sides, 16, 256)
    track = (37 if sides == 2 else 18) * 0x1000
    fat = bytearray(b'\xff' * 0x100)
    fat[track // 0x800] = fat[track // 0x800 + 1] = 0xfe
    disk[track:track + 0x1000] = (b'\xff' * 0xd00) + bytes(fat) * 3
    return bytes(disk)


def _msx() -> bytes:
    disk = floppy()
    disk[:11] = b'\xeb\xfe\x90MSX-DOS '
    return bytes(disk)


def _xsa(data: bytes) -> bytes:
    '''Store data in an XSA image as literals, with a control bit for each and an end marker.'''
    body = b''.join(b'\0' + data[index:index + 8] for index in range(0, len(data), 8))
    return b'PCK\x08' + struct.pack('<II', len(data), len(body) + 2) + b'disk.dsk\0' + body + b'\xff\x7f'


_AMSDOS = split(bytes(_data(40, 1, 9, 512)), cylinders=40, sides=1, sectors=9, size=512, first=0xc1)
_TOWNS = b'IPL4' + bytes(_data(77, 2, 8, 1024))[4:]
_TOWNS_DISK = split(_TOWNS, cylinders=77, sides=2, sectors=8, size=1024)
_N88_DISK = split(_n88(), cylinders=40, sides=2, sectors=16, size=256)
_MSX_DISK = split(_msx(), cylinders=80, sides=2, sectors=9, size=512)
_TRDOS_DISK = split(_trdos(), cylinders=80, sides=2, sectors=16, size=256)

_CASES: tuple[tuple[str, str, Callable[[], bytes], Disk, tuple[int, int]], ...] = (
    ('amstrad-cpc-td0', 'amstrad-cpc-dsk', lambda: disk_images.dsk(_AMSDOS, extended=False), _AMSDOS, (0, 1)),
    ('amstrad-cpc-td0', 'amstrad-cpc-edsk', lambda: disk_images.dsk(_AMSDOS, extended=True), _AMSDOS, (0, 1)),
    ('amstrad-cpc-td0', 'amstrad-cpc-mfm', lambda: disk_images.mfm(_AMSDOS), _AMSDOS, (0, 1)),
    ('fujitsu-fm-towns-td0', 'fujitsu-fm-towns-d88', lambda: disk_images.d88_image(_TOWNS_DISK, media=MEDIA_2HD), _TOWNS_DISK, (2, 4)),
    ('fujitsu-fm-towns-td0', 'fujitsu-fm-towns-hdm', lambda: _TOWNS, _TOWNS_DISK, (2, 4)),
    ('fujitsu-fm-towns-td0', 'fujitsu-fm-towns-mfm', lambda: disk_images.mfm(_TOWNS_DISK, bit_rate=500), _TOWNS_DISK, (2, 4)),
    ('microsoft-msx-td0', 'microsoft-msx-disk', _msx, _MSX_DISK, (0, 3)),
    ('microsoft-msx-td0', 'microsoft-msx-xsa', lambda: _xsa(_msx()), _MSX_DISK, (0, 3)),
    ('microsoft-msx-td0', 'microsoft-msx-fdi', lambda: disk_images.fdi(_MSX_DISK), _MSX_DISK, (0, 3)),
    ('microsoft-msx-td0', 'microsoft-msx-dmk', lambda: disk_images.dmk(_MSX_DISK), _MSX_DISK, (0, 3)),
    ('microsoft-msx-td0', 'microsoft-msx-mfm', lambda: disk_images.mfm(_MSX_DISK), _MSX_DISK, (0, 3)),
    ('nec-pc-88-td0', 'nec-pc-88-d88', lambda: disk_images.d88_image(_N88_DISK), _N88_DISK, (0, 1)),
    ('nec-pc-88-td0', 'nec-pc-88-mfm', lambda: disk_images.mfm(_N88_DISK), _N88_DISK, (0, 1)),
    ('sinclair-zx-spectrum-td0', 'sinclair-zx-spectrum-trd', _trdos, _TRDOS_DISK, (0, 3)),
    ('sinclair-zx-spectrum-td0', 'sinclair-zx-spectrum-fdi', lambda: disk_images.fdi(_TRDOS_DISK), _TRDOS_DISK, (0, 3)),
    ('sinclair-zx-spectrum-td0', 'sinclair-zx-spectrum-udi', lambda: disk_images.udi(_TRDOS_DISK), _TRDOS_DISK, (0, 3)),
    ('sinclair-zx-spectrum-td0', 'sinclair-zx-spectrum-mfm', lambda: disk_images.mfm(_TRDOS_DISK), _TRDOS_DISK, (0, 3)),
    ('sinclair-zx-spectrum-td0', 'sinclair-zx-spectrum-mgt', _mgt, split(_mgt(), cylinders=80, sides=2, sectors=10, size=512), (0, 3)),
    (
        'sinclair-zx-spectrum-td0', 'sinclair-zx-spectrum-img', lambda: _sequential(_mgt(), 5120),
        split(_mgt(), cylinders=80, sides=2, sectors=10, size=512), (0, 3),
    ),
    (
        'sinclair-zx-spectrum-td0', 'sinclair-zx-spectrum-sad', lambda: b"Aley's disk backup\x02\x50\x0a\x08" + _sequential(_mgt(), 5120),
        split(_mgt(), cylinders=80, sides=2, sectors=10, size=512), (0, 3),
    ),
    (
        'sinclair-zx-spectrum-td0', 'sinclair-zx-spectrum-d40', lambda: _mdos(40),
        split(_mdos(40), cylinders=40, sides=2, sectors=9, size=512), (0, 1),
    ),
    (
        'sinclair-zx-spectrum-td0', 'sinclair-zx-spectrum-d80', lambda: _mdos(80),
        split(_mdos(80), cylinders=80, sides=2, sectors=9, size=512), (0, 3),
    ),
    (
        'sinclair-zx-spectrum-td0', 'sinclair-zx-spectrum-opd', _opus,
        split(_opus(), cylinders=40, sides=1, sectors=18, size=256, first=0), (0, 1),
    ),
)


def _contents(disk: Disk) -> dict[tuple[int, int], dict[int, bytes]]:
    return {track: {sector.number: sector.data for sector in sectors} for track, sectors in disk.items()}


@pytest.mark.parametrize(('target', 'source', 'image', 'disk', 'codes'), _CASES, ids=[case[1] for case in _CASES])
def test_platform_conversion(
    tmp_path: Path, target: str, source: str, image: Callable[[], bytes], disk: Disk, codes: tuple[int, int],
) -> None:
    '''Every source MUST convert to an image of the same platform holding the same sectors, with either compression.'''
    path = tmp_path / 'source'
    path.write_bytes(image())
    fmt = FORMAT_REGISTRY.formats[target]
    rom = FORMAT_REGISTRY.formats[source](path)
    sizes = []
    for compression in ('none', 'advanced'):
        output = tmp_path / f'{compression}.td0'
        fmt.convert(rom, output, {'compression': compression})
        data = output.read_bytes()
        assert data[:2] == (b'TD' if compression == 'none' else b'td')
        assert (data[5], data[6]) == codes
        sectors = read_td0_sectors(BytesIO(data))
        assert sectors == _contents(disk)
        matches = FORMAT_REGISTRY.detect_format(output)
        assert [detected.META.id for detected, _ in matches] == [target]
        fmt(output)
        sizes.append(len(data))
    assert sizes[1] < sizes[0]
    default = tmp_path / 'default.td0'
    fmt.convert(rom, default)
    assert default.read_bytes() == (tmp_path / 'none.td0').read_bytes()


def test_every_source_format_is_tested() -> None:
    '''The cases above MUST cover every source, apart from those of IBM PC images, which have tests of their own.'''
    tested: dict[str, set[str]] = {}
    for target, source, *_ in _CASES:
        tested.setdefault(target, set()).add(source)
    for target, sources in tested.items():
        converter = FORMAT_REGISTRY.formats[target].META.converter
        assert converter is not None
        assert set(converter.formats) == sources


def test_unrecognizable_output_is_rejected(tmp_path: Path) -> None:
    '''Nothing MUST be written if the disk would not be recognized as belonging to the platform.'''
    path = tmp_path / 'disk.dsk'
    path.write_bytes(disk_images.dsk(split(bytes(40 * 512), cylinders=5, sides=1, sectors=8, size=512, first=0x21), extended=False))
    rom = FORMAT_REGISTRY.formats['amstrad-cpc-dsk'](path)
    target = tmp_path / 'disk.td0'
    with pytest.raises(ValueError, match='would not be recognized after conversion'):
        FORMAT_REGISTRY.formats['amstrad-cpc-td0'].convert(rom, target)
    assert not target.exists()


def _from_d88(data: bytes) -> TD0Disk:
    return td0_from_d88(read_d88(BytesIO(data)), BytesIO(data))


def _from_mfm(data: bytes) -> TD0Disk:
    return td0_from_mfm(BytesIO(data))


@pytest.mark.parametrize(('build', 'read'), (
    (disk_images.d88_image, _from_d88),
    (disk_images.fdi, lambda data: td0_from_fdi(BytesIO(data))),
    (disk_images.mfm, _from_mfm),
), ids=('d88', 'fdi', 'mfm'))
def test_status_is_kept(build: Callable[[Disk], bytes], read: Callable[[bytes], TD0Disk]) -> None:
    '''Deleted sectors, and those with a wrong CRC, MUST be marked, and the order of sectors MUST be kept.'''
    sectors = tuple(
        Sector(9 - index, bytes((index,)) * 256, deleted=deleted, bad_crc=bad_crc) for index, (deleted, bad_crc) in enumerate(_FLAGS)
    )
    converted = read(build({(0, 0): sectors, (0, 1): sectors[:1]}))
    assert [(track.cylinder, track.head) for track in converted.tracks] == [(0, 0), (0, 1)]
    assert [(sector.number, sector.size_code, sector.flags, sector.data) for sector in converted.tracks[0].sectors] == [
        (sector.number, 1, _FLAGS[sector.deleted, sector.bad_crc], sector.data) for sector in sectors
    ]


@pytest.mark.parametrize(('status', 'flags'), (((0, 0), 0), ((0x20, 0x20), 2), ((0, 0x40), 4), ((0x20, 0x60), 6), ((0x04, 0), None)))
def test_dsk_status(status: tuple[int, int], flags: int | None) -> None:
    source = BytesIO(disk_images.dsk({(0, 0): (Sector(1, bytes(512)),)}, extended=True, status=status))
    if flags is None:
        with pytest.raises(ValueError, match='status of sector 1'):
            td0_from_dsk_image(source)
    else:
        assert td0_from_dsk_image(source).tracks[0].sectors[0].flags == flags


def test_d88_restrictions() -> None:
    disk = {(0, 0): (Sector(1, bytes(256)),)}
    with pytest.raises(ValueError, match='only hold one disk'):
        _from_d88(disk_images.d88_image(disk) * 2)
    with pytest.raises(ValueError, match='status of sector 1'):
        _from_d88(disk_images.d88_image(disk, status=0xe0))
    with pytest.raises(ValueError, match='size of sector 1'):
        _from_d88(disk_images.d88_image({(0, 0): (Sector(1, bytes(256), size_code=2),)}))
    with pytest.raises(ValueError, match='no readable sectors'):
        _from_d88(disk_images.d88_image({(0, 0): ()}))
    assert _from_d88(disk_images.d88_image(disk, density=0x40)).tracks[0].fm
    mixed = bytearray(disk_images.d88_image({(0, 0): (Sector(1, bytes(256)), Sector(2, bytes(256)))}))
    mixed[0x2b0 + 6] = 0x40
    with pytest.raises(ValueError, match='mixed densities'):
        _from_d88(bytes(mixed))


def test_d88_single_sided() -> None:
    '''Tracks of single-sided disks MUST be found whether or not the image has entries for the other side.'''
    disk = {(cylinder, 0): (Sector(1, bytes((cylinder,)) * 256),) for cylinder in range(4)}
    spaced = _from_d88(disk_images.d88_image(disk, media=0x30))
    assert spaced.sides == 1
    assert [(track.cylinder, track.head, track.sectors[0].data) for track in spaced.tracks] == [
        (cylinder, 0, bytes((cylinder,)) * 256) for cylinder in range(4)
    ]


def test_fdi_sector_without_data() -> None:
    image = bytearray(disk_images.fdi({(0, 0): (Sector(1, bytes(256)),)}))
    image[14 + 7 + 4] = 0x40
    with pytest.raises(ValueError, match='cannot represent sector 1'):
        td0_from_fdi(BytesIO(image))


def _track(*blocks: bytes) -> bytes:
    return b'\xaa' * 24 + b''.join(blocks)


def test_mfm_errors() -> None:
    '''Sectors MUST NOT be dropped silently if they cannot be read.'''
    def read(data: bytes, size: int | None = None) -> object:
        return read_mfm_track(BytesIO(data), 0, len(data) if size is None else size)

    sector_id = b'\xfe\0\0\x01\0'
    track = disk_images.mfm_track(0, 0, (Sector(1, bytes(128)),))
    assert read(track)
    assert not read(b'\xaa' * 64)
    with pytest.raises(ValueError, match='truncated'):
        read(track, len(track) + 1)
    with pytest.raises(ValueError, match='not aligned'):
        read((int.from_bytes(track + b'\0') >> 3).to_bytes(len(track) + 1))
    corrupt = bytearray(track)
    corrupt[24 + 6 + 3] ^= 1
    with pytest.raises(ValueError, match='unreadable ID'):
        read(bytes(corrupt))
    with pytest.raises(ValueError, match='Sector 1 of the MFM track has no data'):
        read(track[:60])
    with pytest.raises(ValueError, match='Sector 1 of the MFM track has no data'):
        read(track[:24 + 6 + 14] + track)
    with pytest.raises(ValueError, match='truncated'):
        read(track[:-4])
    with pytest.raises(ValueError, match='data of sector 1'):
        list(decode_mfm_sectors((0, 7), track_reader(sector_id + crc_hqx(b'\xa1\xa1\xa1' + sector_id, 0xffff).to_bytes(2) + b'\xfb')))
    with pytest.raises(ValueError, match='data of sector 1'):
        read(disk_images.mfm_track(0, 0, (Sector(1, bytes(128), size_code=7),)))


def test_unsupported_data_rate() -> None:
    with pytest.raises(ValueError, match='data rate of 1000 kbit/s'):
        _from_mfm(disk_images.mfm({(0, 0): (Sector(1, bytes(256)),)}, bit_rate=1000))


def test_trimmed_image_is_padded() -> None:
    disk = td0_from_image(BytesIO(b'\x01' * 300), cylinders=2, sides=1, sectors=2, sector_size=256)
    assert [sector.data for track in disk.tracks for sector in track.sectors] == [
        b'\x01' * 256, (b'\x01' * 44).ljust(256, b'\0'), bytes(256), bytes(256),
    ]


@pytest.mark.parametrize(('source', 'image', 'message'), (
    ('microsoft-msx-dmk', lambda: disk_images.dmk(_MSX_DISK, double_density=False), 'Single density'),
    ('microsoft-msx-fdi', lambda: disk_images.fdi({(0, 0): (Sector(1, bytes(4096), size_code=4),)}), 'different size|cannot represent'),
    ('microsoft-msx-disk', lambda: bytes(512) + b'\xf7' + bytes(360 * 1024 - 513), 'cannot be determined'),
    ('sinclair-zx-spectrum-sad', lambda: b"Aley's disk backup\x01\x28\x0a\x03" + bytes(40 * 10 * 192), 'geometry of the SAD'),
))
def test_unrepresentable_sources(tmp_path: Path, source: str, image: Callable[[], bytes], message: str) -> None:
    path = tmp_path / 'source'
    path.write_bytes(image())
    target = 'microsoft-msx-td0' if 'msx' in source else 'sinclair-zx-spectrum-td0'
    with pytest.raises(ValueError, match=message):
        FORMAT_REGISTRY.formats[target].convert(FORMAT_REGISTRY.formats[source](path), tmp_path / 'target.td0')


def test_msx_geometry_from_media_descriptor(tmp_path: Path) -> None:
    '''Disks without a BIOS parameter block MUST use the geometry of their media descriptor.'''
    image = bytearray(_msx())
    image[0x0b:0x1e] = bytes(0x13)
    image[512] = 0xf9
    path = tmp_path / 'disk.dsk'
    path.write_bytes(image)
    target = tmp_path / 'disk.td0'
    FORMAT_REGISTRY.formats['microsoft-msx-td0'].convert(FORMAT_REGISTRY.formats['microsoft-msx-disk'](path), target)
    sectors = read_td0_sectors(BytesIO(target.read_bytes()))
    assert sectors == _contents(split(bytes(image), cylinders=80, sides=2, sectors=9, size=512))


def test_converter_options() -> None:
    def build(_rom: object) -> TD0Disk:
        raise AssertionError('not called')

    converter = td0_converter({'source': build})
    assert converter.check_options({}) == {'compression': 'none'}
    with pytest.raises(ValueError, match='compression'):
        converter.check_options({'compression': 'zstd'})
