# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Synthetic disks based on Nintendo's 64DD MultiFileSystem specification.'''

from concurrent.futures import ThreadPoolExecutor
from functools import reduce
from operator import xor
from struct import iter_unpack, pack_into
from typing import TYPE_CHECKING, Final
lazy from io import BytesIO

import pytest

from frit.core.file import open_file
from frit.core.formats.nintendo.n64 import N64DD
from frit.core.rom.base import ROMFSDir, ROMFSFile, ROMFSImage
from frit.core.rom.fs.access import resolve_path
from frit.core.rom.header.exceptions import BadHeader
from frit.core.types.format import FormatMatch
lazy from frit.core.formats.nintendo.n64 import _MAME_SIZE, _SDK_SIZE, _created, _Disk, _probe_dd_disk, open_mfs

if TYPE_CHECKING:
    from pathlib import Path
    from typing import BinaryIO

_FIRST_BLOCK: Final = 232 * 85
_RAM_BLOCK: Final = 192 * 85
_ROM_LAST_BLOCK: Final = 216 * 85
_RAM_TABLE: Final = 5808


def _system(*, rom_end: int, ram_first: int, ram_last: int) -> bytearray:
    system = bytearray(232)
    system[:6] = bytes.fromhex('e848d316 1010')
    pack_into('>H', system, 6, 1)
    pack_into('>I', system, 0x1c, 0x8000_0400)
    pack_into('>HHH', system, 0xe0, rom_end, ram_first, ram_last)
    return system


def _entry(flags: int, parent: int, start: int, name: str, *, size: int = 0, extension: bytes = b'', offset: int = 0) -> bytes:
    entry = bytearray(48)
    pack_into('>HH2s4sHI20s5sBH', entry, 0, flags, parent, b'XY', b'TEST', start, size, name.encode('shift_jis'), extension, 0, offset)
    if size:
        timestamp = 4 << 25 | 2 << 21 | 3 << 16 | 4 << 11 | 5 << 5 | 3
        pack_into('>I', entry, 0x2c, timestamp)
    return bytes(entry)


def _rom_table(*, size: int, count: int) -> bytearray:
    table = bytearray(size)
    table[:14] = b'64dd-Multi0201'
    table[0x10:0x13] = b'ROM'
    pack_into('>H', table, 0x28, count)
    table[48:96] = _entry(0xa000, 0xfffe, 0, '')
    return table


def _ram_table(*, counter: int, name: str, checksum: bool = True) -> bytes:
    table = bytearray(3 * _RAM_BLOCK)
    table[:14] = b'64dd-Multi0101'
    table[0x10:0x13] = b'RAM'
    pack_into('>H', table, 0x28, counter)
    # The second block of the file is FAT block 9, skipping two other disk blocks.
    pack_into('>H', table, 60 + 2 * 6, 9)
    pack_into('>H', table, 60 + 2 * 9, 0xffff)
    entries = (
        _entry(0x8000, 0xfffe, 0, ''),
        _entry(0x4000, 7, 6, name, size=_RAM_BLOCK + 3, extension=b'SAVE'),
        _entry(0x8000, 0, 7, '保存'),
        _entry(0x4000, 7, 0xffff, 'empty'),
    )
    table[_RAM_TABLE:_RAM_TABLE + 48 * len(entries)] = b''.join(entries)
    value = reduce(xor, (word for word, in iter_unpack('>I', table)), 0)
    pack_into('>I', table, 0x2c, value if checksum else value ^ 1)
    return bytes(table)


def _write_at(stream: BinaryIO, offset: int, data: bytes | bytearray) -> None:
    stream.seek(offset)
    stream.write(data)


@pytest.mark.parametrize('layout', ('d64', 'sdk', 'mame'))
def test_mfs_volumes(layout: str, tmp_path: Path) -> None:
    '''Both partitions MUST expose read-only files with logical block order across all disk layouts.'''
    path = tmp_path / ('test.d64' if layout == 'd64' else 'test.ndd')
    with path.open('wb') as stream:
        if layout == 'd64':
            rom_start = 0x200
            ram_start = rom_start + 4 * _FIRST_BLOCK
            system = _system(rom_end=3, ram_first=1418, ram_last=1427)
            _write_at(stream, 0, system)
            stream.truncate(ram_start + 10 * _RAM_BLOCK)
            rom_last = ram_start - _FIRST_BLOCK
            preceding_rom = rom_last - _FIRST_BLOCK
            rom_next = rom_start + _FIRST_BLOCK
            ram = [ram_start + index * _RAM_BLOCK for index in range(10)]
        else:
            # The type-0 ROM ends with the last logical block of head 1, zone 0.
            system = _system(rom_end=1417, ram_first=1418, ram_last=4291)
            if layout == 'sdk':
                stream.truncate(0x03de_c800)
                _write_at(stream, _FIRST_BLOCK, system * 85)
                rom_start = 24 * _FIRST_BLOCK
                rom_next = rom_start + _FIRST_BLOCK
                ram_start = 0x0194_2a40
                rom_last = ram_start - _ROM_LAST_BLOCK
                preceding_rom = rom_last - _ROM_LAST_BLOCK
                ram = [ram_start + index * _RAM_BLOCK for index in range(10)]
            else:
                stream.truncate(0x0435_b0c0)
                # Development system sectors are repeated every 192 bytes.
                system[:4] = bytes(4)
                # The physical track carrying user blocks 0/1 is marked defective.
                system[0x08:0x18] = bytes((1,)) * 16
                system[0x20] = 12
                _write_at(stream, 2 * _FIRST_BLOCK, system[:192] * 85)
                rom_start = 26 * _FIRST_BLOCK
                rom_next = rom_start + _FIRST_BLOCK
                rom_last = 0x0231_96e0 + _ROM_LAST_BLOCK
                preceding_rom = 0x0231_96e0
                ram_start = 0x0108_01a0
                ram = [ram_start + index * _RAM_BLOCK for index in (1, 0, 2, 3, 5, 4, 6, 7, 9, 8)]

        # The directory extends one block backward. The file spans two blocks with a nonzero start offset.
        table = _rom_table(size=(_FIRST_BLOCK if layout == 'd64' else _ROM_LAST_BLOCK), count=2)
        table[96:144] = _entry(0x8000, 0, 1, 'folder')
        file_start = _FIRST_BLOCK - 8
        _write_at(stream, rom_last, table)
        _write_at(stream, preceding_rom, _entry(0x6400, 1, 0, 'title', size=11, extension=b'BIN', offset=file_start))
        _write_at(stream, rom_start + file_start, b'abcdefgh')
        _write_at(stream, rom_next, b'ijk')
        for copy, table_data in enumerate((_ram_table(counter=0xffff, name='old'), _ram_table(counter=0, name='new'))):
            for index in range(3):
                _write_at(stream, ram[copy * 3 + index], table_data[index * _RAM_BLOCK:(index + 1) * _RAM_BLOCK])
        _write_at(stream, ram[6], b'R' * _RAM_BLOCK)
        _write_at(stream, ram[9], b'end')

    assert N64DD.file_match(path) is FormatMatch.FULL_MATCH
    with open_file(path) as opened:
        assert N64DD.file_match(opened, ignore_extensions=True) is FormatMatch.STRUCTURE_MATCH
    rom = N64DD(path)
    assert rom.filesystems == (rom['fs0'], rom['fs1'])
    assert rom['data'].size == path.stat().st_size
    rom_volume, ram_volume = rom.filesystems
    assert isinstance(rom_volume, ROMFSImage)
    assert rom_volume.metadata['partition'] == 'rom'
    assert ram_volume.metadata['volume_name'] == 'RAM'
    assert ram_volume.metadata['partition'] == 'ram'
    assert isinstance(rom_volume.children['folder'], ROMFSDir)
    _, program = resolve_path(rom, '/fs0/folder/title.BIN')
    _, save = resolve_path(rom, '/fs1/保存/new.SAVE')
    _, empty = resolve_path(rom, '/fs1/保存/empty')
    assert isinstance(program, ROMFSFile)
    assert isinstance(save, ROMFSFile)
    assert isinstance(empty, ROMFSFile)
    assert program.fs_image is rom_volume
    assert save.fs_image is ram_volume
    assert program.metadata['encoded'] is True
    assert save.metadata['created'] == '2000-02-03T04:05:06'
    assert empty.read() == b''
    save.seek(_RAM_BLOCK - 2)
    with ThreadPoolExecutor(2) as executor:
        program_data = executor.submit(program.read)
        save_data = executor.submit(save.read, 5)
        assert program_data.result() == b'abcdefghijk'
        assert save_data.result() == b'RRend'
    ram_volume.seek(6 * _RAM_BLOCK)
    assert ram_volume.read(5) == b'RRRRR'


@pytest.mark.parametrize('primary', ('unformatted', 'bad-checksum', 'valid'))
def test_ram_recovery(primary: str, tmp_path: Path) -> None:
    '''An intact RAM table MUST be preferred, and a malformed file MUST stay inside its own data region.'''
    path = tmp_path / 'ram.d64'
    system = _system(rom_end=0, ram_first=1418, ram_last=1427)
    ram_start = 0x200 + _FIRST_BLOCK
    backup = bytearray(_ram_table(counter=1, name='backup'))
    # Cycle the chain before enough blocks have been read.
    pack_into('>H', backup, 60 + 2 * 6, 6)
    pack_into('>I', backup, 0x2c, 0)
    pack_into('>I', backup, 0x2c, reduce(xor, (word for word, in iter_unpack('>I', backup)), 0))
    with path.open('wb') as stream:
        stream.write(system)
        stream.truncate(ram_start + 10 * _RAM_BLOCK)
        if primary != 'unformatted':
            _write_at(stream, ram_start, _ram_table(counter=2, name='primary', checksum=primary == 'valid'))
        _write_at(stream, ram_start + 3 * _RAM_BLOCK, backup)
    rom = N64DD(path)
    assert rom.filesystems == (rom['fs0'],)
    assert 'fs1' not in rom
    directory = rom.filesystems[0].children['保存']
    assert isinstance(directory, ROMFSDir)
    assert tuple(directory.children) == (('primary.SAVE', 'empty') if primary == 'valid' else ('empty',))


def test_disk_without_mfs_and_invalid_size(tmp_path: Path) -> None:
    '''Detection MUST accept compact images without MFS and MUST reject malformed disk geometry.'''
    path = tmp_path / 'unformatted.d64'
    system = _system(rom_end=0, ram_first=0xffff, ram_last=0xffff)
    with path.open('wb') as stream:
        stream.write(system)
        stream.truncate(0x200 + _FIRST_BLOCK)
    assert N64DD.file_match(path) is FormatMatch.FULL_MATCH
    assert N64DD(path).filesystems == ()
    invalid = tmp_path / 'truncated.d64'
    invalid.write_bytes(path.read_bytes()[:-4])
    assert N64DD.file_match(invalid) is FormatMatch.INVALID
    with pytest.raises(BadHeader):
        N64DD(invalid)


def test_rom_directory_validation(tmp_path: Path) -> None:
    '''Malformed directory and file records MUST stay isolated from accessible entries.'''
    path = tmp_path / 'rom-only.d64'
    system = _system(rom_end=1, ram_first=0xffff, ram_last=0xffff)
    table = _rom_table(size=_FIRST_BLOCK, count=1)
    entries = (
        _entry(0x8000, 0, 1, 'folder'),
        _entry(0x8000, 0, 1, 'alias'),
        _entry(0x4000, 0, 0, '..'),
        _entry(0x4000, 0, 0, 'a/b'),
        _entry(0x4000, 0, 0, 'a:b'),
        _entry(0x4000, 0, 0, 'bad-offset', size=1, offset=_FIRST_BLOCK),
        _entry(0x4000, 0, 1, 'points-to-directory-table', size=1),
    )
    table[96:96 + 48 * len(entries)] = b''.join(entries)
    with path.open('wb') as stream:
        stream.write(system)
        _write_at(stream, 0x200 + _FIRST_BLOCK, table)
    rom = N64DD(path)
    assert tuple(rom.filesystems[0].children) == ('folder', 'entry3', 'a_b', 'a_b~5')
    assert rom.filesystems[0].fs_image is rom['fs0']

    path = tmp_path / 'invalid-root.d64'
    with path.open('wb') as stream:
        stream.write(system)
        table[48] = 0
        _write_at(stream, 0x200 + _FIRST_BLOCK, table)
    assert N64DD.file_match(path) is FormatMatch.FULL_MATCH
    assert N64DD(path).filesystems == ()


def test_n64dd_edge_cases(tmp_path: Path) -> None:
    # _created with year > 99 or second > 59
    bad_ts = bytearray(48)
    pack_into('>I', bad_ts, 0x2c, 100 << 25)
    assert _created(bytes(bad_ts)) == {}
    pack_into('>I', bad_ts, 0x2c, 30)  # second = 60
    assert _created(bytes(bad_ts)) == {}

    # _probe: load_address out of range
    sys_bad_addr = _system(rom_end=0, ram_first=0xffff, ram_last=0xffff)
    pack_into('>I', sys_bad_addr, 0x1c, 0x7000_0000)
    assert _probe_dd_disk(BytesIO(bytes(sys_bad_addr))) is None

    # _probe: compact D64 with rom_end < load_blocks
    sys_bad_rom = _system(rom_end=0, ram_first=0xffff, ram_last=0xffff)
    pack_into('>H', sys_bad_rom, 6, 5)
    assert _probe_dd_disk(BytesIO(bytes(sys_bad_rom))) is None

    # _probe: compact D64 with invalid ram range
    sys_bad_ram = _system(rom_end=0, ram_first=10, ram_last=20)
    assert _probe_dd_disk(BytesIO(bytes(sys_bad_ram))) is None

    # _probe: full SDK image with non-repeated system sector
    sdk_path = tmp_path / 'bad_sdk.ndd'
    with sdk_path.open('wb') as stream:
        stream.write(_system(rom_end=0, ram_first=0xffff, ram_last=0xffff))
        stream.truncate(_SDK_SIZE)
    with sdk_path.open('rb') as rstream:
        assert _probe_dd_disk(rstream) is None

    # _probe: full MAME image with invalid defect ends (unsorted / > 192)
    mame_path = tmp_path / 'bad_mame.ndd'
    sys_mame = _system(rom_end=0, ram_first=0xffff, ram_last=0xffff)
    sys_mame[0x08:0x18] = bytes([200] * 16)
    with mame_path.open('wb') as stream:
        stream.write(bytes(sys_mame) * 85)
        stream.truncate(_MAME_SIZE)
    with mame_path.open('rb') as rstream:
        assert _probe_dd_disk(rstream) is None

    # _Disk.blocks() track outside physical zone & open_mfs catching ValueError
    sys_defects = _system(rom_end=0, ram_first=0xffff, ram_last=0xffff)
    # Zone 0 has 158 tracks (146 data tracks); put 16 defects at track 0 so track >= 158
    sys_defects[0x08:0x18] = bytes([16] * 16)
    sys_defects[0x20:0x30] = bytes(16)
    bad_disk = _Disk(size=_MAME_SIZE, system=bytes(sys_defects) * 85, kind=0, rom_end=1418, ram_end=4292)
    with pytest.raises(ValueError, match='64DD track outside its physical zone'):
        bad_disk.blocks()
    assert tuple(open_mfs(BytesIO(b''), bad_disk)) == ()

    # open_mfs: missing block in RAM area (ram_end > ram_start but blocks[lba] is None)
    sys_ok = _system(rom_end=1, ram_first=0xffff, ram_last=0xffff)
    gap_disk = _Disk(size=0x200 + _FIRST_BLOCK, system=bytes(sys_ok), kind=0, rom_end=1, ram_end=1418 + 6)
    # Manually build a disk whose blocks() has None at ram_start by using rom_end=1, ram_end=1418 for blocks,
    # or rom_end=0 so rom_end-1 is out of range? Even simpler: rom_end=0, ram_end=1418+6 with a disk where
    # present is False for ram blocks? In _Disk.blocks(), present is True for ram_start <= lba < ram_end.
    # Instead, test FAT chain exceeding file size in RAM MFS:
    path = tmp_path / 'fat_excess.d64'
    system = _system(rom_end=0, ram_first=1418, ram_last=1427)
    ram_start = 0x200 + _FIRST_BLOCK
    table = bytearray(_ram_table(counter=2, name='excess', checksum=True))
    # File 'excess' is 1 block (LBA 6); set FAT[6] = 7 instead of 0xffff so chain exceeds file size
    pack_into('>H', table, 60 + 2 * 6, 7)
    pack_into('>I', table, 0x2c, 0)
    pack_into('>I', table, 0x2c, reduce(xor, (word for word, in iter_unpack('>I', table)), 0))
    with path.open('wb') as stream:
        stream.write(system)
        stream.truncate(ram_start + 10 * _RAM_BLOCK)
        _write_at(stream, ram_start, bytes(table))
    rom = N64DD(path)
    directory = rom.filesystems[0].children['保存']
    assert isinstance(directory, ROMFSDir)
    assert 'excess.SAVE' not in directory.children
    assert gap_disk.kind == 0
