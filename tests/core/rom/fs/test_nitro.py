# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for NitroROM and NitroARC (NARC) filesystems derived from GBATEK.

   - https://problemkaputt.de/gbatek-ds-cartridge-nitrorom-and-nitroarc-file-system.htm
   - https://problemkaputt.de/gbatek-ds-cartridge-header.htm
'''

from typing import TYPE_CHECKING
lazy from io import BytesIO

import pytest

lazy from frit.core.rom.base import ROMFSDir, ROMFSFile, ROMFSImage
lazy from frit.core.rom.fs.nitro import NitroARCFile, NitroARCImage, NitroDirectory, NitroFile, NitroROMImage
lazy from tests.helpers import LockCheckedStream

if TYPE_CHECKING:
    from collections.abc import Mapping


def _le16(value: int) -> bytes:
    return value.to_bytes(2, 'little')


def _le32(value: int) -> bytes:
    return value.to_bytes(4, 'little')


def _read_file(parent: ROMFSDir, name: str) -> bytes:
    node = parent.children[name]
    assert isinstance(node, ROMFSFile)
    return node.read()


def _build_fnt(dirs: Mapping[int, tuple[int, int, tuple[tuple[bytes, int | None], ...]]]) -> bytes:
    '''Build an FNT from {dir_id: (first_file_id, parent_or_total, ((name, subdir_id_or_None), ...))}.'''
    total_dirs = len(dirs)
    subtables = bytearray()
    main = bytearray()
    base = total_dirs * 8
    for dir_id in range(0xf000, 0xf000 + total_dirs):
        first_file_id, parent_or_total, entries = dirs[dir_id]
        main.extend(_le32(base + len(subtables)))
        main.extend(_le16(first_file_id))
        main.extend(_le16(parent_or_total))
        for name, subdir_id in entries:
            if subdir_id is None:
                subtables.append(len(name))
                subtables.extend(name)
            else:
                subtables.append(0x80 | len(name))
                subtables.extend(name)
                subtables.extend(_le16(subdir_id))
        subtables.append(0)
    return bytes(main + subtables)


def _build_narc(
    files: tuple[bytes, ...],
    fnt: bytes = b'',
    *,
    extra_chunks: tuple[tuple[bytes, bytes], ...] = (),
) -> bytes:
    btaf = bytearray(_le16(len(files)) + b'\x00\x00')
    gmif = bytearray()
    for data in files:
        start = len(gmif)
        gmif.extend(data)
        btaf.extend(_le32(start))
        btaf.extend(_le32(len(gmif)))

    chunks: list[tuple[bytes, bytes]] = [
        (b'BTAF', bytes(btaf)),
        (b'BTNF', fnt),
        (b'GMIF', bytes(gmif)),
        *extra_chunks,
    ]
    body = bytearray()
    for cid, payload in chunks:
        body.extend(cid)
        body.extend(_le32(8 + len(payload)))
        body.extend(payload)

    total_size = 0x10 + len(body)
    header = b'NARC\xfe\xff\x00\x01' + _le32(total_size) + _le16(0x10) + _le16(len(chunks))
    return bytes(header + body)


def _build_nitrorom(
    files: tuple[bytes, ...],
    fnt: bytes,
    *,
    arm9_overlays: tuple[tuple[int, int], ...] = (),
    arm7_overlays: tuple[tuple[int, int], ...] = (),
) -> bytes:
    header = bytearray(0x200)
    cursor = 0x200

    fnt_off = cursor
    fnt_sz = len(fnt)
    cursor += fnt_sz

    fat_off = cursor
    fat_sz = len(files) * 8
    cursor += fat_sz

    arm9_ovt_off = cursor if arm9_overlays else 0
    arm9_ovt_sz = len(arm9_overlays) * 0x20
    cursor += arm9_ovt_sz

    arm7_ovt_off = cursor if arm7_overlays else 0
    arm7_ovt_sz = len(arm7_overlays) * 0x20
    cursor += arm7_ovt_sz

    fat = bytearray()
    file_data = bytearray()
    for data in files:
        start = cursor + len(file_data)
        file_data.extend(data)
        fat.extend(_le32(start))
        fat.extend(_le32(cursor + len(file_data)))

    ovt9 = bytearray()
    for overlay_id, file_id in arm9_overlays:
        entry = bytearray(0x20)
        entry[0:4] = _le32(overlay_id)
        entry[0x18:0x1c] = _le32(file_id)
        ovt9.extend(entry)

    ovt7 = bytearray()
    for overlay_id, file_id in arm7_overlays:
        entry = bytearray(0x20)
        entry[0:4] = _le32(overlay_id)
        entry[0x18:0x1c] = _le32(file_id)
        ovt7.extend(entry)

    header[0x40:0x60] = (
        _le32(fnt_off)
        + _le32(fnt_sz)
        + _le32(fat_off)
        + _le32(fat_sz)
        + _le32(arm9_ovt_off)
        + _le32(arm9_ovt_sz)
        + _le32(arm7_ovt_off)
        + _le32(arm7_ovt_sz)
    )

    return bytes(header + fnt + fat + ovt9 + ovt7 + file_data)


def test_nitrorom_tree_overlays_unreferenced_and_narc() -> None:
    inner_narc = _build_narc((b'inner-0', b'inner-1'))
    outer_narc = _build_narc(
        (b'named-data', inner_narc, b'unnamed-data'),
        fnt=_build_fnt({
            0xf000: (0, 2, ((b'hello.txt', None), (b'sub', 0xf001))),
            0xf001: (1, 0xf000, ((b'nested.narc', None),)),
        }),
    )
    fake_narc = b'NARC\xfe\xffnot-a-valid-narc-archive'

    # FAT IDs:
    # 0: arm9 overlay 0
    # 1: arm7 overlay 3
    # 2: unreferenced
    # 3: root/readme.txt
    # 4: root/data/pack.narc (outer_narc)
    # 5: root/data/fake.narc (fake_narc, falls back to NitroFile)
    # 6: root/data/テスト.bin (Shift-JIS)
    # 7: root/data/\xff\xfe.bin (Latin-1 fallback)
    sjis_name = 'テスト.bin'.encode('shift_jis')
    latin1_bytes = b'\x81\x00bad'
    fnt = _build_fnt({
        0xf000: (3, 2, ((b'readme.txt', None), (b'data', 0xf001))),
        0xf001: (4, 0xf000, ((b'pack.narc', None), (b'fake.narc', None), (sjis_name, None), (latin1_bytes, None))),
    })
    rom_bytes = _build_nitrorom(
        (
            b'ov9-0',
            b'ov7-3',
            b'orphan',
            b'hello world! this is >= 16 bytes',
            outer_narc,
            fake_narc,
            b'sjis',
            b'latin1',
        ),
        fnt,
        arm9_overlays=((0, 0),),
        arm7_overlays=((3, 1),),
    )

    fs = NitroROMImage(BytesIO(rom_bytes), name='ROM data')
    assert isinstance(fs, ROMFSImage)
    assert fs.fs_image is fs
    assert fs.name == 'ROM data'
    assert fs.size == len(rom_bytes)

    readme = fs.children['readme.txt']
    assert isinstance(readme, NitroFile)
    assert isinstance(readme, ROMFSFile)
    assert readme.fs_image is fs
    assert readme.read() == b'hello world! this is >= 16 bytes'
    assert readme.extent_offset is not None

    data_dir = fs.children['data']
    assert isinstance(data_dir, NitroDirectory)
    assert isinstance(data_dir, ROMFSDir)
    assert data_dir.fs_image is fs

    pack = data_dir.children['pack.narc']
    assert isinstance(pack, NitroARCFile)
    assert isinstance(pack, ROMFSFile)
    assert isinstance(pack, ROMFSImage)
    assert pack.fs_image is fs
    assert pack.read() == outer_narc
    assert _read_file(pack, 'hello.txt') == b'named-data'
    assert pack.children['hello.txt'].fs_image is pack

    nested = pack.children['sub']
    assert isinstance(nested, NitroDirectory)
    nested_narc = nested.children['nested.narc']
    assert isinstance(nested_narc, NitroARCFile)
    assert nested_narc.fs_image is pack
    assert _read_file(nested_narc, '0000') == b'inner-0'
    assert _read_file(nested_narc, '0001') == b'inner-1'
    assert _read_file(pack, '0002') == b'unnamed-data'

    fake = data_dir.children['fake.narc']
    assert type(fake) is NitroFile
    assert fake.read() == fake_narc

    assert _read_file(data_dir, 'テスト.bin') == b'sjis'
    assert _read_file(data_dir, latin1_bytes.decode('latin-1')) == b'latin1'

    overlays = fs.children['.overlays']
    assert isinstance(overlays, ROMFSDir)
    arm9 = overlays.children['arm9']
    arm7 = overlays.children['arm7']
    assert isinstance(arm9, ROMFSDir)
    assert isinstance(arm7, ROMFSDir)
    assert list(arm9.children) == ['0000']
    assert list(arm7.children) == ['0003']
    assert _read_file(arm9, '0000') == b'ov9-0'
    assert _read_file(arm7, '0003') == b'ov7-3'

    unref = fs.children['.unreferenced']
    assert isinstance(unref, ROMFSDir)
    assert list(unref.children) == ['0002']
    assert _read_file(unref, '0002') == b'orphan'


def test_nitrorom_single_cpu_overlays() -> None:
    fnt = _build_fnt({0xf000: (1, 1, ())})
    rom9 = NitroROMImage(BytesIO(_build_nitrorom((b'ov9',), fnt, arm9_overlays=((0, 0),))))
    ov9 = rom9.children['.overlays']
    assert isinstance(ov9, ROMFSDir)
    assert list(ov9.children) == ['arm9']

    rom7 = NitroROMImage(BytesIO(_build_nitrorom((b'ov7',), fnt, arm7_overlays=((0, 0),))))
    ov7 = rom7.children['.overlays']
    assert isinstance(ov7, ROMFSDir)
    assert list(ov7.children) == ['arm7']


def test_nitrorom_without_overlays_or_unreferenced() -> None:
    fnt = _build_fnt({0xf000: (0, 1, ((b'only.bin', None),))})
    rom_bytes = _build_nitrorom((b'abc',), fnt)
    fs = NitroROMImage(BytesIO(rom_bytes))
    assert list(fs.children) == ['only.bin']
    assert _read_file(fs, 'only.bin') == b'abc'


def test_nitroarc_standalone() -> None:
    narc_bytes = _build_narc((b'one', b'two'))
    arc = NitroARCImage(BytesIO(narc_bytes))
    assert arc.fs_image is arc
    assert list(arc.children) == ['0000', '0001']
    assert _read_file(arc, '0000') == b'one'
    assert _read_file(arc, '0001') == b'two'


@pytest.mark.parametrize('data, msg', [
    (b'\x00' * 0x5f, 'Truncated NitroROM header'),
    (b'\x00' * 0x60, 'NitroROM has no filesystem'),
    (_le32(0x60) + _le32(8) + _le32(0x68) + _le32(8) + b'\x00' * 0x50, ''),
])
def test_nitrorom_invalid_header(data: bytes, msg: str) -> None:
    if not msg:
        raw = bytearray(0x60)
        raw[0x40:0x60] = _le32(0x60) + _le32(0x10) + _le32(0x70) + _le32(8) + b'\x00' * 0x10
        data = bytes(raw)
        msg = 'NitroROM FNT or FAT extends outside image'
    with pytest.raises(ValueError, match=msg):
        NitroROMImage(BytesIO(data))


def test_nitrorom_invalid_fat_and_overlays() -> None:
    fnt = _build_fnt({0xf000: (0, 1, ((b'a', None),))})
    # FAT size not a multiple of 8
    raw = bytearray(_build_nitrorom((b'x',), fnt))
    raw[0x4c:0x50] = _le32(7)
    with pytest.raises(ValueError, match='Invalid NitroROM FAT size'):
        NitroROMImage(BytesIO(raw))

    # FAT entry end < start
    raw = bytearray(_build_nitrorom((b'x',), fnt))
    fat_off = int.from_bytes(raw[0x48:0x4c], 'little')
    raw[fat_off:fat_off + 8] = _le32(0x300) + _le32(0x200)
    with pytest.raises(ValueError, match='FAT entry outside image'):
        NitroROMImage(BytesIO(raw))

    # Overlay table invalid size
    raw = bytearray(_build_nitrorom((b'x',), fnt))
    raw[0x50:0x58] = _le32(0x200) + _le32(0x10)
    with pytest.raises(ValueError, match='Invalid NitroROM overlay table'):
        NitroROMImage(BytesIO(raw))

    # Overlay file ID outside FAT
    raw = bytearray(_build_nitrorom((b'x',), fnt, arm9_overlays=((0, 99),)))
    with pytest.raises(ValueError, match='overlay file ID outside FAT'):
        NitroROMImage(BytesIO(raw))


@pytest.mark.parametrize('mutate', [
    lambda: b'\x00' * 4,
    lambda: _le32(8) + _le16(0) + _le16(0),
    lambda: _le32(0x100) + _le16(0) + _le16(1),
    lambda: _le32(8) + _le16(0) + _le16(1),
    lambda: _le32(8) + _le16(0) + _le16(1) + b'\x01a',
    lambda: _le32(8) + _le16(0) + _le16(1) + b'\x80',
    lambda: _le32(8) + _le16(0) + _le16(1) + b'\x05ab',
    lambda: _le32(8) + _le16(0) + _le16(1) + b'\x81a\x00',
    lambda: _le32(8) + _le16(0) + _le16(1) + b'\x81a' + _le16(0xf005) + b'\x00',
    lambda: _le32(8) + _le16(5) + _le16(1) + b'\x01a\x00',
    lambda: _build_fnt({0xf000: (0, 2, ((b'd', 0xf001),)), 0xf001: (0, 0xf000, ((b'loop', 0xf001),))}),
])
def test_nitrorom_invalid_fnt(mutate: object) -> None:
    assert callable(mutate)
    bad_fnt = mutate()
    assert isinstance(bad_fnt, bytes)
    rom = _build_nitrorom((b'x',), bad_fnt)
    with pytest.raises(ValueError):
        NitroROMImage(BytesIO(rom))


def test_nitroarc_invalid_structures() -> None:
    with pytest.raises(ValueError, match='Truncated NitroARC header'):
        NitroARCImage(BytesIO(b'NARC'))

    with pytest.raises(ValueError, match='Invalid NitroARC header$'):
        NitroARCImage(BytesIO(b'NOPE\xfe\xff' + b'\x00' * 10))

    with pytest.raises(ValueError, match='Invalid NitroARC header size'):
        NitroARCImage(BytesIO(b'NARC\xfe\xff\x00\x01' + _le32(0x10) + _le16(4) + _le16(0)))

    with pytest.raises(ValueError, match='Truncated NitroARC chunk header'):
        NitroARCImage(BytesIO(b'NARC\xfe\xff\x00\x01' + _le32(0x14) + _le16(0x10) + _le16(1) + b'BTAF'))

    with pytest.raises(ValueError, match='Invalid NitroARC chunk size'):
        NitroARCImage(BytesIO(b'NARC\xfe\xff\x00\x01' + _le32(0x18) + _le16(0x10) + _le16(1) + b'BTAF' + _le32(4)))

    # Missing GMIF
    hdr = b'NARC\xfe\xff\x00\x01' + _le32(0x24) + _le16(0x10) + _le16(2)
    btaf = b'BTAF' + _le32(0x0c) + _le16(0) + _le16(0)
    btnf = b'BTNF' + _le32(0x08)
    with pytest.raises(ValueError, match='Missing NitroARC GMIF chunk'):
        NitroARCImage(BytesIO(hdr + btaf + btnf))

    # Truncated BTAF chunk
    hdr2 = b'NARC\xfe\xff\x00\x01' + _le32(0x28) + _le16(0x10) + _le16(3)
    bad_btaf = b'BTAF' + _le32(8)
    gmif = b'GMIF' + _le32(8)
    with pytest.raises(ValueError, match='Truncated NitroARC BTAF chunk'):
        NitroARCImage(BytesIO(hdr2 + bad_btaf + btnf + gmif))

    # Truncated BTAF entries
    hdr3 = b'NARC\xfe\xff\x00\x01' + _le32(0x2c) + _le16(0x10) + _le16(3)
    bad_btaf2 = b'BTAF' + _le32(0x0c) + _le16(1) + _le16(0)
    with pytest.raises(ValueError, match='Truncated NitroARC BTAF entries'):
        NitroARCImage(BytesIO(hdr3 + bad_btaf2 + btnf + gmif))


def test_reads_hold_stream_lock() -> None:
    '''Tables, the NARC probe, and file data MUST be read from the source only while holding its stream_lock().'''
    narc = _build_narc((b'inner-0',))
    fnt = _build_fnt({0xf000: (0, 1, ((b'pack.narc', None), (b'plain.bin', None)))})
    fs = NitroROMImage(LockCheckedStream(_build_nitrorom((narc, b'plain'), fnt)), name='ROM data')
    pack = fs.children['pack.narc']
    assert isinstance(pack, NitroARCFile)
    assert _read_file(pack, '0000') == b'inner-0'
    assert _read_file(fs, 'plain.bin') == b'plain'
