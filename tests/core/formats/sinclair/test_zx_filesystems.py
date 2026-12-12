# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''File extraction from documented Spectrum catalogs, FATs and sector layouts.'''

from io import BytesIO
from typing import TYPE_CHECKING
from zlib import compress, crc32

import pytest

from frit.core.registry import FORMAT_REGISTRY
from frit.core.rom.base import ROMFSFile, ROMFSImage
from frit.core.rom.fs.access import resolve_path
lazy from frit.core.formats.sinclair import _disks, _filesystems
lazy from frit.core.rom.fs._filesystem import _Extent

if TYPE_CHECKING:
    from pathlib import Path

_PAYLOAD = b'Spectrum test'


def _le(value: int, size: int = 2) -> bytes:
    return value.to_bytes(size, 'little')


def _trd() -> bytes:
    disk = bytearray(40 * 4096)
    disk[:16] = b'EXAMPLE C' + _le(0x8000) + _le(len(_PAYLOAD)) + b'\x01\0\x01'
    disk[0x8e3] = 0x19
    disk[0x8e7] = 0x10
    disk[4096:4096 + len(_PAYLOAD)] = _PAYLOAD
    return bytes(disk)


def _scl() -> bytes:
    disk = _trd()
    data = b'SINCLAIR\x01' + disk[:14] + disk[4096:4352]
    return data + _le(sum(data), 4)


def _mgt(*, alternating: bool, cyclic: bool = False) -> bytes:
    disk = bytearray(819200)
    disk[0:15] = b'\x04EXAMPLE   \0\x01\x80\x01'
    disk[211] = 3
    disk[212:214] = _le(len(_PAYLOAD))
    start = 5120 if alternating else 409600
    disk[start:start + 9] = b'\x03' + _le(len(_PAYLOAD)) + bytes(6)
    disk[start + 9:start + 9 + len(_PAYLOAD)] = _PAYLOAD
    if cyclic:
        disk[start + 510:start + 512] = b'\x80\x01'
    return bytes(disk)


def _mdos(tracks: int) -> bytes:
    disk = bytearray(tracks * 2 * 9 * 512)
    disk[204:208] = b'SDOS'
    directory = 7 * 512
    disk[directory:directory + 19] = b'BEXAMPLE\0\0\0' + _le(len(_PAYLOAD)) + bytes(4) + _le(16)
    fat = 512 + 16 * 3 // 2
    disk[fat:fat + 2] = _le(0xe00 + len(_PAYLOAD))
    disk[8192:8192 + len(_PAYLOAD)] = _PAYLOAD
    return bytes(disk)


def _opus() -> bytes:
    disk = bytearray(184320)
    disk[:5] = b'\x18\x05\x28\x12\x40'
    disk[256:272] = b'\xff\0\0\0\x06\0TEST DISK '
    disk[272:288] = _le(len(_PAYLOAD) - 1) + _le(7) + _le(7) + b'EXAMPLE   '
    disk[288:304] = b'\0\0\xcf\x02\xff\xffEND       '
    disk[2048:2048 + len(_PAYLOAD)] = _PAYLOAD
    return bytes(disk)


def _mdr() -> bytes:
    disk = bytearray(5430)
    disk[:15] = b'\x01\x01\0\0TEST DISK \0'
    disk[15:30] = b'\x02\0' + _le(len(_PAYLOAD)) + b'EXAMPLE   \0'
    disk[30:30 + len(_PAYLOAD)] = _PAYLOAD
    return bytes(disk)


def _fdi() -> bytes:
    disk = _trd()
    table = bytearray()
    for track in range(40):
        table.extend(_le(track * 4096, 4) + b'\0\0\x10')
        for sector in reversed(range(1, 17)):
            table.extend(bytes((track, 0, sector, 1, 0)) + _le((sector - 1) * 256))
    return b'FDI\0\x28\0\x01\0\0\0' + _le(14 + len(table)) + b'\0\0' + table + disk


def _udi(*, compressed: bool = False) -> bytes:
    disk = _trd()
    body = bytearray()
    for track in range(40):
        data = bytearray()
        clocks = bytearray()
        for sector in range(16):
            data.extend(b'\xa1\xa1\xa1\xfe' + bytes((track, 0, sector + 1, 1)) + bytes(2))
            data.extend(b'\xa1\xa1\xa1\xfb')
            offset = track * 4096 + sector * 256
            data.extend(disk[offset:offset + 256] + bytes(2))
        clocks.extend(bytes((len(data) + 7) // 8))
        for pos in range(0, len(data), 272):
            for index in (*range(pos, pos + 3), *range(pos + 10, pos + 13)):
                clocks[index // 8] |= 1 << (index % 8)
        if compressed:
            # UDI 1.1 type F0 stores the compressed length minus one, then the original type and length.
            encoded = compress(data + clocks)
            body.extend(b'\xf0' + _le(len(encoded) - 1) + b'\0' + _le(len(data)) + encoded)
        else:
            body.extend(b'\0' + _le(len(data)) + data + clocks)
    image = b'UDI!' + _le(16 + len(body), 4) + bytes((int(compressed), 39, 0, 0)) + bytes(4) + body
    return image + _le(crc32(image, 0xffffffff), 4)


def _td0() -> bytes:
    disk = _trd()
    image = bytearray(bytes.fromhex('54440000150003000001902c'))
    for track in range(40):
        image.extend(bytes((16, track, 0, 0)))
        for sector in range(16):
            offset = track * 4096 + sector * 256
            payload = disk[offset:offset + 256]
            encoded = b'\x01\x80\0\0\0' if not any(payload) else b'\0' + payload
            image.extend(bytes((track, 0, sector + 1, 1, 0, 0)) + _le(len(encoded)) + encoded)
    return bytes(image) + b'\xff'


def _hdf() -> bytes:
    header = bytearray(b'RS-IDE\x1a\x10\0\x80\0' + bytes(117))
    header[34:36] = _le(16)
    disk = bytearray(5 * 8192)
    disk[:17] = b'PLUSIDEDOS      \x01'
    disk[32:40] = b'\x05\0\x01\x10\x10\0\x01\0'
    disk[64:92] = b'TEST            \x03\x01\0\0\x04\0\0' + _le(63, 4) + b'\0'
    disk[64 + 34] = 3
    disk[64 + 37:64 + 41] = _le(31) + _le(31)
    disk[8192:9216] = b'\xe5' * 1024
    disk[8192:8224] = b'\0EXAMPLE BIN\0\0\0\x01\x01' + bytes(15)
    disk[9216:9216 + len(_PAYLOAD)] = _PAYLOAD
    return bytes(header + disk)


@pytest.mark.parametrize(('suffix', 'image', 'entry', 'size'), (
    ('scl', _scl(), 'EXAMPLE.C', len(_PAYLOAD)),
    ('trd', _trd(), 'EXAMPLE.C', len(_PAYLOAD)),
    ('mgt', _mgt(alternating=True), 'EXAMPLE', len(_PAYLOAD)),
    ('img', _mgt(alternating=False), 'EXAMPLE', len(_PAYLOAD)),
    ('sad', b"Aley's disk backup\x02\x50\x0a\x08" + _mgt(alternating=False), 'EXAMPLE', len(_PAYLOAD)),
    ('d40', _mdos(40), 'EXAMPLE.B', len(_PAYLOAD)),
    ('d80', _mdos(80), 'EXAMPLE.B', len(_PAYLOAD)),
    ('opd', _opus(), 'EXAMPLE', len(_PAYLOAD)),
    ('mdr', _mdr(), 'EXAMPLE', len(_PAYLOAD)),
    ('fdi', _fdi(), 'EXAMPLE.C', len(_PAYLOAD)),
    ('udi', _udi(), 'EXAMPLE.C', len(_PAYLOAD)),
    ('udi', _udi(compressed=True), 'EXAMPLE.C', len(_PAYLOAD)),
    ('td0', _td0(), 'EXAMPLE.C', len(_PAYLOAD)),
    ('hdf', _hdf(), 'EXAMPLE.BIN', 128),
), ids=('scl', 'trd', 'mgt', 'img', 'sad', 'd40', 'd80', 'opd', 'mdr', 'fdi', 'udi', 'udi-compressed', 'td0', 'hdf'))
def test_extract_spectrum_file(tmp_path: Path, suffix: str, image: bytes, entry: str, size: int) -> None:
    '''The public filesystem path exposes seekable files without changing the ROM bytes.'''
    path = tmp_path / f'example.{suffix}'
    path.write_bytes(image)
    fmt = FORMAT_REGISTRY.formats[f'sinclair-zx-spectrum-{suffix}']
    rom = fmt(path)
    filesystem = rom['fs0']
    assert isinstance(filesystem, ROMFSImage)
    assert filesystem.fs_image is filesystem
    _, node = resolve_path(rom, f'fs0/{entry}')
    assert isinstance(node, ROMFSFile)
    assert node.size == size
    assert node.read(len(_PAYLOAD)) == _PAYLOAD
    assert node.seek(2) == 2
    assert node.read(5) == _PAYLOAD[2:7]
    assert rom['raw'].read() == image


def test_mgt_cyclic_file_is_omitted(tmp_path: Path) -> None:
    '''A corrupt sector chain exposes no file and preserves access to the image.'''
    path = tmp_path / 'example.mgt'
    path.write_bytes(_mgt(alternating=True, cyclic=True))
    rom = FORMAT_REGISTRY.formats['sinclair-zx-spectrum-mgt'](path)
    fs = rom['fs0']
    assert isinstance(fs, ROMFSImage)
    assert not fs.children


def test_unrecognized_sad_keeps_rom_data(tmp_path: Path) -> None:
    '''Unrecognized geometry has no filesystem view.'''
    path = tmp_path / 'example.sad'
    image = b"Aley's disk backup\x01\x01\x01\x02" + bytes(128)
    path.write_bytes(image)
    rom = FORMAT_REGISTRY.formats['sinclair-zx-spectrum-sad'](path)
    assert 'fs0' not in rom
    assert rom['data'].read() == image


def test_trd_duplicate_names_and_invalid_entries(tmp_path: Path) -> None:
    '''Keep valid duplicate names distinct and omit deleted or out-of-range files.'''
    disk = bytearray(_trd())
    first = bytes(disk[:16])
    disk[16:32] = first[:-2] + b'\x01\x01'
    disk[32:48] = b'\x01' + first[1:]
    disk[48:64] = first[:-2] + b'\x10\x01'
    disk[64:80] = first[:-1] + b'\x40'
    disk[80:96] = first[:11] + _le(257) + first[13:]
    disk[4352:4352 + len(_PAYLOAD)] = _PAYLOAD[::-1]
    path = tmp_path / 'catalog.trd'
    path.write_bytes(disk)
    rom = FORMAT_REGISTRY.formats['sinclair-zx-spectrum-trd'](path)
    fs = rom['fs0']
    assert isinstance(fs, ROMFSImage)
    assert tuple(fs.children) == ('EXAMPLE.C', 'EXAMPLE.C~2')
    for name, payload in (('EXAMPLE.C', _PAYLOAD), ('EXAMPLE.C~2', _PAYLOAD[::-1])):
        _, node = resolve_path(rom, f'fs0/{name}')
        assert isinstance(node, ROMFSFile)
        assert node.read() == payload


@pytest.mark.parametrize(('field', 'change'), (
    (16, b'\xff'),  # Unknown partition type.
    (17, b'\x06'),  # Starts beyond the disk geometry.
    (20, b'\x00'),  # Ends before it starts.
    (34, b'\x02'),  # Unsupported +3DOS allocation block shift.
    (37, b'\xff\xff'),  # +3DOS allocation extends past the partition.
))
def test_invalid_hdf_partition_does_not_hide_valid_partition(tmp_path: Path, field: int, change: bytes) -> None:
    disk = bytearray(_hdf())
    table = 128
    entry = bytes(disk[table + 64:table + 128])
    disk[table + 38:table + 40] = _le(2)
    disk[table + 128:table + 192] = entry
    start = table + 64 + field
    disk[start:start + len(change)] = change
    path = tmp_path / 'mixed.hdf'
    path.write_bytes(disk)
    rom = FORMAT_REGISTRY.formats['sinclair-zx-spectrum-hdf'](path)
    _, node = resolve_path(rom, 'fs0/EXAMPLE.BIN')
    assert isinstance(node, ROMFSFile)
    assert node.read(len(_PAYLOAD)) == _PAYLOAD
    assert 'fs1' not in rom


@pytest.mark.parametrize(('kind', 'partition', 'filename'), (
    (0x30, _trd(), 'EXAMPLE.C'),
    (0x31, _mgt(alternating=True), 'EXAMPLE'),
), ids=('trdos', 'mgt'))
def test_hdf_mounts_shifted_floppy_partition(tmp_path: Path, kind: int, partition: bytes, filename: str) -> None:
    '''Mount the IDEDOS partition table at head one and a floppy image shifted within a track.'''
    hdf = _hdf()
    sector_size = 512
    sectors_per_track = 16
    track_size = sector_size * sectors_per_track
    start_sector = 2 * sectors_per_track + 1
    end_sector = start_sector + len(partition) // sector_size - 1
    end_cylinder, end_head = divmod(end_sector // sectors_per_track, 2)
    header = bytearray(hdf[:128])
    header[8] = 0  # Native 512-byte sectors.
    table = bytearray(hdf[128:256])
    table[19] = table[22] = 1
    table[32:36] = _le(end_cylinder + 1) + bytes((2, sectors_per_track))
    table[64:80] = b'FLOPPY'.ljust(16)
    virtual_geometry = b'\x01\x01\x01\x10' if kind == 0x30 else b'\x02\x01\x02\x0a'
    table[80:96] = (bytes((kind,)) + _le(1) + b'\0' + _le(end_cylinder) + bytes((end_head,))
                    + _le(len(partition) // sector_size - 1, 4) + b'\x01' + virtual_geometry)
    table[96:128] = bytes(32)
    disk = bytearray((end_cylinder + 1) * 2 * track_size)
    disk[track_size:track_size + len(table)] = table
    offset = start_sector * sector_size
    disk[offset:offset + len(partition)] = partition
    path = tmp_path / 'floppy.hdf'
    path.write_bytes(header + disk)
    rom = FORMAT_REGISTRY.formats['sinclair-zx-spectrum-hdf'](path)
    _, node = resolve_path(rom, f'fs0/{filename}')
    assert isinstance(node, ROMFSFile)
    assert node.read() == _PAYLOAD


@pytest.mark.parametrize(('field', 'value'), (
    (32, b'\0\0'),  # No cylinders.
    (38, b'\xff\xff'),  # Partition table larger than its system partition.
))
def test_hdf_invalid_system_partition(tmp_path: Path, field: int, value: bytes) -> None:
    disk = bytearray(_hdf())
    disk[128 + field:128 + field + len(value)] = value
    path = tmp_path / 'invalid.hdf'
    path.write_bytes(disk)
    rom = FORMAT_REGISTRY.formats['sinclair-zx-spectrum-hdf'](path)
    assert 'fs0' not in rom
    assert rom['raw'].read() == disk


@pytest.mark.parametrize(('field', 'value'), (
    (0, b'\x1f'),  # Unassigned directory type.
    (11, b'\0\0'),  # No sectors allocated.
    (13, b'\0'),  # Link into the directory area.
    (14, b'\x0b'),  # Track has only ten sectors.
    (212, _le(502)),  # One 510-byte sector cannot hold the file and its nine-byte header.
))
def test_mgt_omits_invalid_directory_entry(tmp_path: Path, field: int, value: bytes) -> None:
    disk = bytearray(_mgt(alternating=True))
    disk[field:field + len(value)] = value
    path = tmp_path / 'invalid.mgt'
    path.write_bytes(disk)
    rom = FORMAT_REGISTRY.formats['sinclair-zx-spectrum-mgt'](path)
    fs = rom['fs0']
    assert isinstance(fs, ROMFSImage)
    assert not fs.children


def test_scl_omits_entry_larger_than_its_allocation() -> None:
    # Both entries occupy one sector. Only the second has a valid declared CODE length.
    header = b'SINCLAIR\x02'
    malformed = b'BAD     C' + _le(0x8000) + _le(257) + b'\x01'
    valid = b'GOOD    C' + _le(0x8000) + _le(len(_PAYLOAD)) + b'\x01'
    data = header + malformed + valid + bytes(256) + _PAYLOAD.ljust(256, b'\0')
    fs = _filesystems.scl(BytesIO(data + _le(sum(data), 4)))
    assert tuple(fs.children) == ('GOOD.C',)
    node = fs.children['GOOD.C']
    assert isinstance(node, ROMFSFile)
    assert node.read() == _PAYLOAD


def test_trd_rejects_invalid_volume_descriptor() -> None:
    disk = bytearray(_trd())
    disk[0x8e7] = 0
    with pytest.raises(ValueError, match='No TR-DOS volume descriptor'):
        _filesystems.trd(BytesIO(disk))


@pytest.mark.parametrize(('kind', 'size', 'header'), (
    (5, 49152, b''),
    (9, 131073, b''),
    (10, 65537, b'\x03\x01\0' + bytes(6)),
    (19, 16390, b'\x13\x06\0' + bytes(6)),
    (8, 510, b''),
))
def test_mgt_file_lengths(kind: int, size: int, header: bytes) -> None:
    '''Decode the type-specific length and expose file data without its allocation header.'''
    disk = bytearray(819200)
    entry = bytearray(256)
    entry[0:11] = bytes((kind,)) + b'EXAMPLE   '
    payload = bytes(range(256)) * (size // 256) + bytes(range(size % 256))
    contents = header + payload
    count = (len(contents) + 509) // 510
    entry[11:13] = count.to_bytes(2, 'big')
    entry[13:15] = b'\x04\x01'
    # +D Opentype uses the extra high byte. SAM uses 16 KiB pages plus the tail length.
    if kind == 10:
        entry[210] = size >> 16
        entry[212:214] = _le(size & 0xffff)
    elif kind == 19:
        entry[239] = size // 16384
        entry[240:242] = _le(size % 16384)
    disk[:256] = entry
    for index in range(count):
        cylinder, sector = divmod(40 + index, 10)
        start = (cylinder * 2 * 10 + sector) * 512
        disk[start:start + 510] = contents[index * 510:(index + 1) * 510].ljust(510, b'\0')
        if index + 1 < count:
            next_cylinder, next_sector = divmod(41 + index, 10)
            disk[start + 510:start + 512] = bytes((next_cylinder, next_sector + 1))

    fs = _filesystems.mgt(BytesIO(disk))
    node = fs.children['EXAMPLE']
    assert isinstance(node, ROMFSFile)
    assert node.size == size
    assert node.read() == payload


def test_mgt_catalog_with_no_empty_slots() -> None:
    disk = bytearray(819200)
    for index in range(80):
        cylinder, slot = divmod(index, 20)
        start = cylinder * 10240 + slot * 256
        data_track, sector = divmod(40 + index, 10)
        # 80 one-sector special files occupy all directory slots.
        disk[start:start + 15] = b'\x08' + f'FILE{index:06}'.encode() + b'\0\x01' + bytes((data_track, sector + 1))
    fs = _filesystems.mgt(BytesIO(disk))
    assert list(fs.children) == [f'FILE{index:06}' for index in range(80)]


def test_mgt_rejects_unformatted_catalog() -> None:
    with pytest.raises(ValueError, match='No MGT catalog'):
        _filesystems.mgt(BytesIO(b'\xe5' * 256))


def test_trim_skips_leading_and_unused_extents() -> None:
    extents = [_Extent(start=5, size=2), _Extent(start=20, size=4), _Extent(start=50, size=4)]
    assert _filesystems._trim(extents, 3, 2) == (_Extent(start=21, size=2),)


def test_mdos_rejects_missing_signature() -> None:
    with pytest.raises(ValueError, match='No MDOS volume signature'):
        _filesystems.mdos(BytesIO(bytes(512)))


@pytest.mark.parametrize(('next_sector', 'length'), ((0xe00, len(_PAYLOAD)), (0xe00, 513), (16, 513)))
def test_mdos_omits_invalid_fat_chains(next_sector: int, length: int) -> None:
    disk = bytearray(_mdos(40))
    fat = 512 + 16 * 3 // 2
    disk[fat:fat + 2] = _le(next_sector)
    directory = 7 * 512
    disk[directory + 11:directory + 13] = _le(length)
    assert not _filesystems.mdos(BytesIO(disk)).children


def test_opus_rejects_invalid_geometry_and_catalog() -> None:
    disk = bytearray(_opus())
    disk[0] = 0
    with pytest.raises(ValueError, match='No Opus boot geometry'):
        _filesystems.opus(BytesIO(disk), fallback=False)
    disk[256 + 4:256 + 6] = b'\xff\xff'
    with pytest.raises(ValueError, match='Invalid Opus catalog descriptor'):
        _filesystems.opus(BytesIO(disk))


def test_opus_skips_invalid_or_blank_records_in_full_catalog() -> None:
    disk = bytearray(_opus())
    good = disk[272:288]
    disk[272:288] = good[:6] + b' ' * 10
    disk[288:304] = good
    # The remaining records have zero start sectors, including the last slot.
    assert tuple(_filesystems.opus(BytesIO(disk)).children) == ('EXAMPLE',)


def test_microdrive_rejects_blank_cartridge() -> None:
    with pytest.raises(ValueError, match='No Microdrive records'):
        _filesystems.mdr(BytesIO(bytes(543 * 10)))


def test_microdrive_orders_records_and_omits_incomplete_files() -> None:
    disk = bytearray(_mdr())

    def record(sector: int, name: bytes, number: int, flags: int, payload: bytes) -> None:
        start = sector * 543 + 15
        disk[start:start + 15] = bytes((flags, number)) + _le(len(payload)) + name.ljust(10) + b'\0'
        disk[start + 15:start + 15 + len(payload)] = payload

    first = b'FIRST' * 102 + b'..'
    record(0, b'ORDERED', 1, 2, _PAYLOAD)
    record(1, b'ORDERED', 0, 0, first)
    record(2, b'GAP', 1, 2, b'ends without record zero')
    record(3, b'NOEOF', 0, 0, first)
    record(4, b'DELETED', 0, 3, b'deleted')
    fs = _filesystems.mdr(BytesIO(disk))
    assert tuple(fs.children) == ('ORDERED',)
    node = fs.children['ORDERED']
    assert isinstance(node, ROMFSFile)
    assert node.read() == first + _PAYLOAD


def test_trd_reads_all_directory_slots_without_terminator() -> None:
    disk = bytearray(_trd())
    for index in range(128):
        cylinder, sector = divmod(16 + index, 16)
        filename = f'F{index:07}'.encode()
        start = index * 16
        disk[start:start + 16] = filename + b'C' + _le(0x8000) + _le(1) + bytes((1, sector, cylinder))
        disk[(16 + index) * 256] = index

    expected = tuple(f'F{index:07}.C' for index in range(128))
    assert _disks.trd(BytesIO(disk), len(disk))['file_names'] == expected
    fs = _filesystems.trd(BytesIO(disk))
    assert tuple(fs.children) == expected
    last = fs.children[expected[-1]]
    assert isinstance(last, ROMFSFile)
    assert last.read() == b'\x7f'
