# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for NCSD cartridge images and the Azahar Z3DS wrapper.'''

from typing import TYPE_CHECKING
lazy import io
lazy import struct
lazy import tarfile
lazy import zlib

lazy from compression.zstd import CompressionParameter, compress, decompress

import pytest

lazy from frit.core.file import open_file
lazy from frit.core.formats.nintendo.n3ds import (
    Nintendo3DS3DSX,
    Nintendo3DSBCCI,
    Nintendo3DSBCXI,
    Nintendo3DSCCI,
    Nintendo3DSCCIRomWeaver,
    Nintendo3DSCIA,
    Nintendo3DSCXI,
    Nintendo3DSZ3DSX,
    Nintendo3DSZCCI,
    Nintendo3DSZCCIRomWeaver,
    Nintendo3DSZCIA,
    Nintendo3DSZCXI,
    _libretro_product_code,
    _ZCCIStream,
)
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.base import ROMFSDir, ROMFSFile, ROMFSImage, ROMViewRole, ViewDerivation
lazy from frit.core.rom.fs.access import resolve_path
lazy from frit.core.rom.trim import Padding
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.helpers import canonical_files

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any


def _cci() -> bytes:
    data = bytearray(0x40200)
    data[0x100:0x104] = b'NCSD'
    struct.pack_into('<I', data, 0x104, 0x400)  # Advertised cartridge capacity exceeds this trimmed dump.
    struct.pack_into('<II', data, 0x120, 0x20, 0x100)
    data[0x18d] = 1
    data[0x4100:0x4104] = b'NCCH'
    data[0x3ff00:0x40100] = bytes(range(256)) * 2
    return bytes(data)


def _zcci(data: bytes, *, corrupt: bool = False, boundaries: tuple[int, int] = (0x140, 0x4200)) -> bytes:
    # Independently assemble the documented wrapper and seek table, including metadata and checksums.
    first, second = boundaries
    chunks = (data[:first], data[first:second], data[second:])
    frames = [compress(chunk, options={CompressionParameter.checksum_flag: 1}) for chunk in chunks]
    table = b''.join(
        struct.pack('<II', len(frame), len(chunk)) + frame[-4:] for frame, chunk in zip(frames, chunks, strict=True)
    )
    if corrupt:
        frames[-1] = bytes(len(frames[-1]))
    footer = struct.pack('<IBI', len(frames), 0x80, 0x8f92_eab1)
    payload = b''.join(frames) + struct.pack('<II', 0x184d_2a5e, len(table) + len(footer)) + table + footer
    metadata = b'\x01' + bytes(15)
    return struct.pack('<4s4sBBHIQQ', b'Z3DS', b'NCSD', 1, 0, 0x20, len(metadata), len(payload), len(data)) + metadata + payload


def test_round_trip(tmp_path: Path) -> None:
    data = _cci()
    original = tmp_path / 'game.3ds'
    compressed = tmp_path / 'game.zcci'
    restored = tmp_path / 'game.cci'
    original.write_bytes(data)

    cci_type = FORMAT_REGISTRY['nintendo-3ds-cci']
    zcci_type = FORMAT_REGISTRY['nintendo-3ds-zcci']
    assert cci_type is Nintendo3DSCCI
    assert zcci_type is Nintendo3DSZCCI
    assert cci_type.file_match(original) is FormatMatch.FULL_MATCH
    assert zcci_type.file_match(original) is FormatMatch.BAD_STRUCTURE
    cci = cci_type(original)
    assert zcci_type.convert(cci, compressed) is None
    assert zcci_type.file_match(compressed) is FormatMatch.FULL_MATCH
    assert cci_type.file_match(compressed) is FormatMatch.BAD_STRUCTURE

    packed = compressed.read_bytes()
    assert packed[:8] == b'Z3DSNCSD'
    assert decompress(packed[0x20:]) == data
    zcci = zcci_type(compressed)
    assert zcci.size == cci.size == len(data)
    assert zcci['raw'].read() == packed
    assert cci_type.convert(zcci, restored) is None
    assert restored.read_bytes() == data
    with pytest.raises(FileExistsError):
        cci_type.convert(zcci, restored)
    assert restored.read_bytes() == data


def test_seekable_frames_and_metadata(tmp_path: Path) -> None:
    data = _cci()
    path = tmp_path / 'game.z3ds'
    path.write_bytes(_zcci(data))
    assert Nintendo3DSZCCI.file_match(path) is FormatMatch.FULL_MATCH
    assert Nintendo3DSZCCI.file_match(path, ignore_extensions=True) is FormatMatch.STRUCTURE_MATCH
    rom = Nintendo3DSZCCI(path)
    view = rom['data']
    assert view.read() == data
    assert view.read() == b''
    view.seek(0x13f)
    assert view.read(0x4300) == data[0x13f:0x443f]
    view.seek(-0x110, 2)
    assert view.read() == data[-0x110:]


@pytest.mark.parametrize('offset', (0, 4, 8, 10, 12, 16, 24, -1, -5, -9, -20))
def test_invalid_zcci_header_or_index(tmp_path: Path, offset: int) -> None:
    path = tmp_path / 'bad.zcci'
    image = bytearray(_zcci(_cci()))
    image[offset] ^= 0x40
    path.write_bytes(image)
    assert Nintendo3DSZCCI.file_match(path) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat):
        Nintendo3DSZCCI(path)


@pytest.mark.parametrize('offset', (0x100, 0x104, 0x18e, 0x122, 0x4100))
def test_invalid_ncsd(tmp_path: Path, offset: int) -> None:
    path = tmp_path / 'bad.cci'
    image = bytearray(_cci())
    image[offset] ^= 0x40
    if offset == 0x104:
        image[0x104:0x108] = bytes(4)
    path.write_bytes(image)
    assert Nintendo3DSCCI.file_match(path) is FormatMatch.BAD_STRUCTURE


def test_corrupt_later_frame_aborts_conversion(tmp_path: Path) -> None:
    path = tmp_path / 'bad.zcci'
    restored = tmp_path / 'game.cci'
    path.write_bytes(_zcci(_cci(), corrupt=True))
    rom = Nintendo3DSZCCI(path)
    rom['data'].seek(19)
    with pytest.raises(InvalidFormat, match='Invalid Z3DS frame'):
        Nintendo3DSCCI.convert(rom, restored)
    assert not restored.exists()
    assert rom['data'].tell() == 19


@pytest.mark.parametrize('code, name, expected', (
    (b'CTR-P-ABCE', 'game.3ds', 'CTR-P-ABCE|serial'),
    (b'CTR-P-ABCE', 'game.CCI', 'CTR-P-ABCE|serial'),
    (b'CTR-P-ABCE\0junk', 'game.cci', 'CTR-P-ABCE|serial'),
    (b'0123456789abcdef', 'game.cci', '0123456789abcdef|serial'),
    (b'', 'game.cci', None),
    (b'CTR P', 'game.cci', None),
    (b'CTR-\x7f', 'game.cci', None),
    (b'CTR-P-ABCE', 'game.z3ds', None),
))
def test_libretro_id(tmp_path: Path, code: bytes, name: str, expected: str | None) -> None:
    # RetroArch's detect_3ds_game() reads the product code of the NCCH partition that NCSD partition 0 points at.
    data = bytearray(_cci())
    data[0x4150:0x4150 + len(code)] = code
    stored = _zcci(bytes(data)) if name.endswith('.z3ds') else bytes(data)
    path = tmp_path / name
    path.write_bytes(stored)
    rom = (Nintendo3DSZCCI if name.endswith('.z3ds') else Nintendo3DSCCI)(path)
    rom['raw'].seek(5)
    assert rom.hashes['libretro_crc'] == (expected or f'{zlib.crc32(stored):08X}|crc')
    assert rom['raw'].tell() == 5


def test_libretro_id_unreadable_header() -> None:
    # Partitions RetroArch cannot read, which frit rejects as cartridges, have no product code.
    data = bytearray(_cci())
    data[0x4150:0x415a] = b'CTR-P-ABCE'
    assert _libretro_product_code(io.BytesIO(data)) == 'CTR-P-ABCE'
    assert _libretro_product_code(io.BytesIO(data[0x4000:])) == 'CTR-P-ABCE'
    assert _libretro_product_code(io.BytesIO(data[:0x100])) is None
    assert _libretro_product_code(io.BytesIO(data[:0x4100])) is None
    for changes in ({0x18e: 16}, {0x120: 0, 0x121: 0}, {0x4100: 0}):
        damaged = bytearray(data)
        for offset, value in changes.items():
            damaged[offset] = value
        assert _libretro_product_code(io.BytesIO(damaged)) is None


def _cci_filesystems() -> bytearray:
    # NCCH section offsets are relative to their partition, in 512-byte media units.
    data = bytearray(_cci())
    ncch = 0x4000
    data[ncch + 0x18f] = 4  # No encryption.
    struct.pack_into('<I', data, ncch + 0x104, 0x100)
    struct.pack_into('<II', data, ncch + 0x1a0, 2, 2)
    struct.pack_into('<II', data, ncch + 0x1b0, 4, 0x10)
    exefs = ncch + 0x400
    struct.pack_into('<8sII', data, exefs, b'.code', 0, 4)
    data[exefs + 0x200:exefs + 0x204] = b'code'

    # CTR IVFC places level 3 after the header and master hashes, rounded to its block size.
    romfs = ncch + 0x800
    struct.pack_into('<4sII', data, romfs, b'IVFC', 0x10000, 0x20)
    struct.pack_into('<QQI', data, romfs + 0x3c, 0, 0x103, 12)
    level3 = romfs + 0x1000
    struct.pack_into('<10I', data, level3, 0x28, 0x28, 4, 0x2c, 0x38, 0x64, 4, 0x68, 0x30, 0x100)
    end = 0xffff_ffff
    directory = level3 + 0x2c
    struct.pack_into('<6I', data, directory, 0, end, 0x18, end, end, 0)
    struct.pack_into('<6I', data, directory + 0x18, 0, end, end, 0, end, 6)
    data[directory + 0x30:directory + 0x36] = 'sub'.encode('utf-16-le')
    file_entry = level3 + 0x68
    name = 'é.txt'.encode('utf-16-le')
    struct.pack_into('<IIQQII', data, file_entry, 0x18, end, 0, 3, end, len(name))
    data[file_entry + 0x20:file_entry + 0x20 + len(name)] = name
    data[level3 + 0x100:level3 + 0x103] = b'ctr'

    # A second plaintext partition containing ExeFS only.
    struct.pack_into('<II', data, 0x128, 0x120, 4)
    data[0x24000:0x24800] = data[0x4000:0x4800]
    struct.pack_into('<I', data, 0x24104, 4)
    struct.pack_into('<II', data, 0x241b0, 0, 0)
    return data


@pytest.mark.parametrize('wrapped', (False, True))
def test_cartridge_filesystems(tmp_path: Path, wrapped: bool) -> None:
    data = bytes(_cci_filesystems())
    path = tmp_path / ('game.zcci' if wrapped else 'game.cci')
    path.write_bytes(_zcci(data) if wrapped else data)
    fmt = Nintendo3DSZCCI if wrapped else Nintendo3DSCCI
    rom = fmt(path)

    assert sorted(rom) == ['data', 'fs0', 'fs1', 'fs2', 'raw']
    assert [rom[f'fs{index}'].name for index in range(3)] == ['Partition 0 ExeFS', 'Partition 0 RomFS', 'Partition 1 ExeFS']
    exe = rom['fs0']
    assert isinstance(exe, ROMFSImage)
    code = exe.children['.code']
    assert isinstance(code, ROMFSFile)
    assert code.read() == b'code'

    fs = rom['fs1']
    assert isinstance(fs, ROMFSImage)
    assert isinstance(fs.children['sub'], ROMFSDir)
    _, member = resolve_path(rom, '/fs1/sub/é.txt')
    assert isinstance(member, ROMFSFile)
    assert member.fs_image is fs
    member.seek(1)
    assert member.read() == b'tr'
    assert rom['data'].read() == data


@pytest.mark.parametrize('encrypted', (False, True))
def test_missing_partition_filesystems(tmp_path: Path, encrypted: bool) -> None:
    data = _cci_filesystems()
    if encrypted:
        data[0x418f] = 0
    else:
        struct.pack_into('<I', data, 0x41a0, 0x100)  # ExeFS begins beyond the primary partition.
        data[0x4800:0x4804] = b'bad!'  # RomFS is unrecognizable.
    path = tmp_path / 'game.cci'
    path.write_bytes(data)
    assert Nintendo3DSCCI.file_match(path) is FormatMatch.FULL_MATCH

    rom = Nintendo3DSCCI(path)
    assert rom['fs0'].name == 'Partition 1 ExeFS'
    assert 'fs1' not in rom
    assert rom['data'].read() == data


def test_romfs_cyclic_file_list(tmp_path: Path) -> None:
    data = _cci_filesystems()
    struct.pack_into('<I', data, 0x5800 + 0x68 + 4, 0)
    path = tmp_path / 'game.cci'
    path.write_bytes(data)
    fs = Nintendo3DSCCI(path)['fs1']
    assert isinstance(fs, ROMFSImage)
    directory = fs.children['sub']
    assert isinstance(directory, ROMFSDir)
    with pytest.raises(ValueError, match='Cyclic RomFS file link'):
        list(directory.children)


@pytest.mark.parametrize('destination', ('zcci', 'cci'))
def test_conversion_staged(destination: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Conversion output MUST NOT be visible while written, and a failed conversion MUST leave nothing.'''
    from frit.core.formats.nintendo import n3ds

    source = tmp_path / 'source'
    source.mkdir()
    (source / 'game.3ds').write_bytes(_cci())
    rom: object = Nintendo3DSCCI(source / 'game.3ds')
    if destination == 'cci':
        Nintendo3DSZCCI.convert(rom, source / 'game.zcci')  # type: ignore[arg-type]
        rom = Nintendo3DSZCCI(source / 'game.zcci')
    out = tmp_path / 'out'
    out.mkdir()
    target = out / f'game.{destination}'
    seen: list[bool] = []
    name = 'compress' if destination == 'zcci' else 'copy_file_data'
    real = getattr(n3ds, name)
    fail = True

    def step(*args: Any, **kwargs: Any) -> Any:
        seen.append(target.exists())
        if fail:
            raise OSError('write failed')
        return real(*args, **kwargs)

    monkeypatch.setattr(n3ds, name, step)
    convert = (Nintendo3DSZCCI if destination == 'zcci' else Nintendo3DSCCI).convert
    with pytest.raises(OSError, match='write failed'):
        convert(rom, target)  # type: ignore[arg-type]
    assert not list(out.iterdir())

    fail = False
    seen.clear()
    convert(rom, target)  # type: ignore[arg-type]
    assert seen and not any(seen)
    assert target.exists()


def test_no_executable_partition(tmp_path: Path) -> None:
    '''Partition 0 holds the executable content and MUST be present.'''
    image = bytearray(_cci())
    struct.pack_into('<I', image, 0x124, 0)
    path = tmp_path / 'bad.cci'
    path.write_bytes(image)
    assert Nintendo3DSCCI.file_match(path) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat):
        Nintendo3DSCCI(path)


def test_match_opened_file_and_archive(tmp_path: Path) -> None:
    from zipfile import ZipFile

    path = tmp_path / 'game.cci'
    path.write_bytes(_cci())
    with open_file(path) as opened:
        assert Nintendo3DSCCI.file_match(opened) is FormatMatch.FULL_MATCH
    archive = tmp_path / 'games.zip'
    with ZipFile(archive, 'w') as output:
        output.writestr('game.cci', _cci())
    assert Nintendo3DSCCI._match_format(archive) is FormatMatch.UNDETECTABLE


@pytest.mark.parametrize(('offset', 'value', 'expected'), (
    pytest.param(0x418e, 23, ['Partition 1 ExeFS'], id='media-unit-too-large'),
    pytest.param(0x418f, 4 | 2, ['Partition 0 ExeFS', 'Partition 1 ExeFS'], id='no-romfs'),
))
def test_partition_filesystem_flags(tmp_path: Path, offset: int, value: int, expected: list[str]) -> None:
    '''Partitions with an unsupported media unit size MUST be skipped, and RomFS MUST be skipped when flagged as absent.'''
    data = _cci_filesystems()
    data[offset] = value
    path = tmp_path / 'game.cci'
    path.write_bytes(data)
    rom = Nintendo3DSCCI(path)
    assert [rom[name].name for name in sorted(rom) if name.startswith('fs')] == expected


def test_unreadable_partition_header(tmp_path: Path) -> None:
    '''Partitions whose headers cannot be decompressed MUST be skipped.'''
    path = tmp_path / 'game.zcci'
    path.write_bytes(_zcci(bytes(_cci_filesystems()), corrupt=True, boundaries=(0x140, 0x24000)))
    rom = Nintendo3DSZCCI(path)
    assert [rom[name].name for name in sorted(rom) if name.startswith('fs')] == ['Partition 0 ExeFS', 'Partition 0 RomFS']


def _seek_table_entry(image: bytearray, index: int) -> int:
    '''Return the offset of entry `index` of the three-entry seek table with checksums at the end of `image`.'''
    return len(image) - 9 - (3 - index) * 12


def test_empty_zcci_frame() -> None:
    image = bytearray(_zcci(_cci()))
    struct.pack_into('<I', image, _seek_table_entry(image, 1), 0)
    with pytest.raises(ValueError, match='Empty compressed Z3DS frame'):
        _ZCCIStream(io.BytesIO(image))


def test_zcci_frame_size_mismatch() -> None:
    '''A frame whose decompressed size differs from its seek table entry MUST be rejected when read.'''
    image = bytearray(_zcci(_cci()))
    first = _seek_table_entry(image, 0) + 4
    second = _seek_table_entry(image, 1) + 4
    struct.pack_into('<I', image, first, struct.unpack_from('<I', image, first)[0] + 1)
    struct.pack_into('<I', image, second, struct.unpack_from('<I', image, second)[0] - 1)
    stream = _ZCCIStream(io.BytesIO(image))
    with pytest.raises(ValueError, match='Z3DS frame does not match its seek table entry'):
        stream.read(1)


def test_zcci_stream_seek() -> None:
    data = _cci()
    stream = _ZCCIStream(io.BytesIO(_zcci(data)))
    assert stream.seek(0x100) == 0x100
    assert stream.seek(0x40, io.SEEK_CUR) == 0x140
    assert stream.read(4) == data[0x140:0x144]
    with pytest.raises(ValueError, match='Invalid whence'):
        stream.seek(0, 3)
    with pytest.raises(ValueError, match='Negative seek position'):
        stream.seek(-1)
    assert stream.tell() == 0x144


@pytest.mark.parametrize('wrapped', (False, True))
def test_cartridge_hashes(tmp_path: Path, wrapped: bool) -> None:
    '''Standard digests MUST cover the decompressed cartridge image, including for Z3DS-wrapped images.'''
    import hashlib

    data = _cci()
    path = tmp_path / ('game.zcci' if wrapped else 'game.cci')
    path.write_bytes(_zcci(data) if wrapped else data)
    rom = (Nintendo3DSZCCI if wrapped else Nintendo3DSCCI)(path)
    assert rom.hashes['crc32'] == f'{zlib.crc32(data):08x}'
    assert rom.hashes['sha1'] == hashlib.sha1(data, usedforsecurity=False).hexdigest()


def _z3ds(data: bytes, image_type: bytes) -> bytes:
    frame = compress(data, options={CompressionParameter.checksum_flag: 1})
    table = struct.pack('<II', len(frame), len(data))
    footer = struct.pack('<IBI', 1, 0, 0x8f92_eab1)
    payload = frame + struct.pack('<II', 0x184d_2a5e, len(table) + len(footer)) + table + footer
    return struct.pack('<4s4sBBHIQQ', b'Z3DS', image_type, 1, 0, 0x20, 0, len(payload), len(data)) + payload


def _cxi(*, encrypted: bool = False, executable: bool = True, with_exefs: bool = True) -> bytes:
    exefs = bytearray(0x400)
    exefs[0:4] = b'icon'
    struct.pack_into('<II', exefs, 8, 0, 4)
    exefs[0x200:0x204] = b'SMDH'

    total_units = 3 if with_exefs else 1
    data = bytearray(total_units * 0x200)
    data[0x100:0x104] = b'NCCH'
    struct.pack_into('<I', data, 0x104, total_units)
    data[0x150:0x15a] = b'CTR-P-TEST'
    data[0x18d] = 0x02 if executable else 0x01
    data[0x18f] = 0x02 if encrypted else 0x06  # 0x04 = NoCrypto, 0x02 = NoRomFS
    if with_exefs:
        struct.pack_into('<II', data, 0x1a0, 1, 2)
        data[0x200:0x600] = exefs
    return bytes(data)


def _3dsx(*, extended: bool = True, with_smdh: bool = True) -> bytes:
    header_size = 0x2c if extended else 0x20
    body = b'\x00' * 0x20
    smdh = b'SMDH' + bytes(0x1c) if (extended and with_smdh) else b''
    smdh_offset = header_size + len(body) if smdh else 0
    header = struct.pack('<4sHHIIIIII', b'3DSX', header_size, 0x08, 0, 0, 0x10, 0, 0x10, 0x08)
    if extended:
        header += struct.pack('<III', smdh_offset, len(smdh), 0)
    return header + body + smdh


def _cia(*, with_meta: bool = True, content: bytes | None = None) -> bytes:
    cert = b'C' * 0x40
    ticket = b'T' * 0x40
    tmd = b'M' * 0x40
    payload = content if content is not None else b'E' * 0x80
    meta = b'I' * 0x40 if with_meta else b''
    header = bytearray(0x2020)
    struct.pack_into('<IHHIIIIQ', header, 0, 0x2020, 0, 0, len(cert), len(ticket), len(tmd), len(meta), len(payload))
    def pad(b: bytes) -> bytes:
        return b + bytes((-len(b)) & 0x3f)

    return pad(bytes(header)) + pad(cert) + pad(ticket) + pad(tmd) + (pad(payload) + meta if with_meta else payload)


def _tar_bundle(members: tuple[tuple[str, bytes], ...], *, add_dir: bool = False, add_symlink: bool = False) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:') as archive:
        if add_dir:
            dir_info = tarfile.TarInfo('subdir')
            dir_info.type = tarfile.DIRTYPE
            archive.addfile(dir_info)
        for name, content in members:
            info = tarfile.TarInfo(name)
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))
        if add_symlink:
            sym = tarfile.TarInfo('link')
            sym.type = tarfile.SYMTYPE
            sym.linkname = 'target'
            archive.addfile(sym)
    return buf.getvalue()


def test_cxi_and_zcxi_round_trip(tmp_path: Path) -> None:
    data = _cxi()
    cxi_path = tmp_path / 'game.cxi'
    zcxi_path = tmp_path / 'game.zcxi'
    restored = tmp_path / 'restored.app'
    cxi_path.write_bytes(data)

    assert FORMAT_REGISTRY['nintendo-3ds-cxi'] is Nintendo3DSCXI
    assert FORMAT_REGISTRY['nintendo-3ds-zcxi'] is Nintendo3DSZCXI
    assert Nintendo3DSCXI.file_match(cxi_path) is FormatMatch.FULL_MATCH
    assert Nintendo3DSZCXI.file_match(cxi_path) is FormatMatch.BAD_STRUCTURE

    cxi = Nintendo3DSCXI(cxi_path)
    assert cxi['data'].read() == data
    assert 'fs0' in cxi
    # RetroArch reads the product code of .cxi files, but not of files with other extensions such as .app.
    assert cxi.hashes['libretro_crc'] == 'CTR-P-TEST|serial'
    app_path = tmp_path / 'game.app'
    app_path.write_bytes(data)
    assert Nintendo3DSCXI(app_path).hashes['libretro_crc'] == f'{zlib.crc32(data):08X}|crc'
    without_code = data[:0x150] + bytes(0x10) + data[0x160:]
    cxi_path.with_name('blank.cxi').write_bytes(without_code)
    assert Nintendo3DSCXI(cxi_path.with_name('blank.cxi')).hashes['libretro_crc'] == f'{zlib.crc32(without_code):08X}|crc'

    assert Nintendo3DSZCXI.convert(cxi, zcxi_path) is None
    assert Nintendo3DSZCXI.file_match(zcxi_path) is FormatMatch.FULL_MATCH
    zcxi = Nintendo3DSZCXI(zcxi_path)
    assert zcxi['data'].read() == data
    assert 'fs0' in zcxi
    assert zcxi.hashes['libretro_crc'] == f'{zlib.crc32(zcxi_path.read_bytes()):08X}|crc'

    assert Nintendo3DSCXI.convert(zcxi, restored) is None
    assert restored.read_bytes() == data
    assert Nintendo3DSCXI.file_match(restored) is FormatMatch.FULL_MATCH


def test_cxi_encrypted_and_invalid(tmp_path: Path) -> None:
    enc_path = tmp_path / 'enc.cxi'
    enc_path.write_bytes(_cxi(encrypted=True))
    rom = Nintendo3DSCXI(enc_path)
    assert 'fs0' not in rom

    cfa_path = tmp_path / 'data.cxi'
    cfa_path.write_bytes(_cxi(executable=False))
    assert Nintendo3DSCXI.file_match(cfa_path) is FormatMatch.BAD_STRUCTURE

    bad_unit = bytearray(_cxi())
    bad_unit[0x18e] = 23
    bad_unit_path = tmp_path / 'bad_unit.cxi'
    bad_unit_path.write_bytes(bad_unit)
    assert Nintendo3DSCXI.file_match(bad_unit_path) is FormatMatch.BAD_STRUCTURE

    truncated = tmp_path / 'trunc.cxi'
    truncated.write_bytes(_cxi()[:-1])
    assert Nintendo3DSCXI.file_match(truncated) is FormatMatch.BAD_STRUCTURE


def test_3dsx_and_z3dsx_round_trip(tmp_path: Path) -> None:
    data = _3dsx(extended=True, with_smdh=True)
    path = tmp_path / 'homebrew.3dsx'
    zpath = tmp_path / 'homebrew.z3dsx'
    restored = tmp_path / 'restored.3dsx'
    path.write_bytes(data)

    assert FORMAT_REGISTRY['nintendo-3ds-3dsx'] is Nintendo3DS3DSX
    assert FORMAT_REGISTRY['nintendo-3ds-z3dsx'] is Nintendo3DSZ3DSX
    assert Nintendo3DS3DSX.file_match(path) is FormatMatch.FULL_MATCH
    assert Nintendo3DSZ3DSX.file_match(path) is FormatMatch.BAD_STRUCTURE

    rom = Nintendo3DS3DSX(path)
    assert rom['data'].read() == data
    assert rom['smdh'].read()[:4] == b'SMDH'
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(data):08X}|crc'

    assert Nintendo3DSZ3DSX.convert(rom, zpath) is None
    assert Nintendo3DSZ3DSX.file_match(zpath) is FormatMatch.FULL_MATCH
    zrom = Nintendo3DSZ3DSX(zpath)
    assert zrom['data'].read() == data
    assert zrom['smdh'].read()[:4] == b'SMDH'
    assert zrom.hashes['libretro_crc'] == f'{zlib.crc32(zpath.read_bytes()):08X}|crc'

    assert Nintendo3DS3DSX.convert(zrom, restored) is None
    assert restored.read_bytes() == data


def test_3dsx_basic_and_invalid(tmp_path: Path) -> None:
    basic = tmp_path / 'basic.3dsx'
    basic.write_bytes(_3dsx(extended=False))
    rom = Nintendo3DS3DSX(basic)
    assert 'smdh' not in rom
    assert 'fs0' not in rom

    # Invalid header cases
    for name, mutated in (
        ('bad_magic.3dsx', b'XXXX' + _3dsx()[4:]),
        ('bad_hdr.3dsx', struct.pack('<4sHHIIIIII', b'3DSX', 0x10, 0x08, 0, 0, 0, 0, 0, 0)),
        ('bad_reloc.3dsx', struct.pack('<4sHHIIIIII', b'3DSX', 0x20, 0x04, 0, 0, 0, 0, 0, 0)),
        ('bad_bss.3dsx', struct.pack('<4sHHIIIIII', b'3DSX', 0x20, 0x08, 0, 0, 0, 0, 0x10, 0x20)),
        ('bad_smdh.3dsx', struct.pack('<4sHHIIIIIIIII', b'3DSX', 0x2c, 0x08, 0, 0, 0, 0, 0, 0, 0x10, 0x20, 0)),
        ('bad_fs.3dsx', struct.pack('<4sHHIIIIIIIII', b'3DSX', 0x2c, 0x08, 0, 0, 0, 0, 0, 0, 0, 0, 0x1000)),
    ):
        p = tmp_path / name
        p.write_bytes(mutated)
        assert Nintendo3DS3DSX.file_match(p) is FormatMatch.BAD_STRUCTURE

    # 3DSX with fs_offset pointing to non-RomFS trailing bytes (caught in _populate_parts)
    with_fs = tmp_path / 'with_bad_romfs.3dsx'
    fs_hdr = struct.pack('<4sHHIIIIIIIII', b'3DSX', 0x2c, 0x08, 0, 0, 0x10, 0, 0x10, 0x08, 0, 0, 0x2c + 0x28)
    with_fs.write_bytes(fs_hdr + bytes(0x28) + b'NOT_ROMFS' + bytes(0x20))
    rom_fs = Nintendo3DS3DSX(with_fs)
    assert 'fs0' not in rom_fs


def test_cia_and_zcia_round_trip(tmp_path: Path) -> None:
    data = _cia(with_meta=True)
    path = tmp_path / 'title.cia'
    zpath = tmp_path / 'title.zcia'
    restored = tmp_path / 'restored.cia'
    path.write_bytes(data)

    assert FORMAT_REGISTRY['nintendo-3ds-cia'] is Nintendo3DSCIA
    assert FORMAT_REGISTRY['nintendo-3ds-zcia'] is Nintendo3DSZCIA
    assert Nintendo3DSCIA.file_match(path) is FormatMatch.FULL_MATCH
    assert Nintendo3DSZCIA.file_match(path) is FormatMatch.BAD_STRUCTURE

    rom = Nintendo3DSCIA(path)
    assert rom['data'].read() == data
    assert len(rom['header'].read()) == 0x2020
    assert rom['cert'].read() == b'C' * 0x40
    assert rom['ticket'].read() == b'T' * 0x40
    assert rom['tmd'].read() == b'M' * 0x40
    assert rom['content'].read() == b'E' * 0x80
    assert rom['meta'].read() == b'I' * 0x40
    assert 'fs0' not in rom
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(data):08X}|crc'

    assert Nintendo3DSZCIA.convert(rom, zpath) is None
    assert Nintendo3DSZCIA.file_match(zpath) is FormatMatch.FULL_MATCH
    zrom = Nintendo3DSZCIA(zpath)
    assert zrom['data'].read() == data
    assert zrom['meta'].read() == b'I' * 0x40
    assert zrom.hashes['libretro_crc'] == f'{zlib.crc32(zpath.read_bytes()):08X}|crc'

    assert Nintendo3DSCIA.convert(zrom, restored) is None
    assert restored.read_bytes() == data


def test_cia_unencrypted_ncch_and_invalid(tmp_path: Path) -> None:
    unenc_cia = tmp_path / 'unenc.cia'
    unenc_cia.write_bytes(_cia(with_meta=False, content=_cxi()))
    rom = Nintendo3DSCIA(unenc_cia)
    assert 'meta' not in rom
    assert 'fs0' in rom

    bad_hdr = bytearray(_cia())
    struct.pack_into('<I', bad_hdr, 0, 0x1000)
    (tmp_path / 'bad_hdr.cia').write_bytes(bad_hdr)
    assert Nintendo3DSCIA.file_match(tmp_path / 'bad_hdr.cia') is FormatMatch.BAD_STRUCTURE

    missing_tmd = bytearray(_cia())
    struct.pack_into('<I', missing_tmd, 0x10, 0)
    (tmp_path / 'no_tmd.cia').write_bytes(missing_tmd)
    assert Nintendo3DSCIA.file_match(tmp_path / 'no_tmd.cia') is FormatMatch.BAD_STRUCTURE

    (tmp_path / 'trunc.cia').write_bytes(_cia()[:-1])
    assert Nintendo3DSCIA.file_match(tmp_path / 'trunc.cia') is FormatMatch.BAD_STRUCTURE


def test_bcci_and_bcxi_bundles(tmp_path: Path) -> None:
    cci_data = _cci()
    cxi_data = _cxi()
    cia_data = _cia()
    zcia_data = _z3ds(cia_data, b'CIA\0')

    assert FORMAT_REGISTRY['nintendo-3ds-bcci'] is Nintendo3DSBCCI
    assert FORMAT_REGISTRY['nintendo-3ds-bcxi'] is Nintendo3DSBCXI

    # BCCI with ZCCI primary + CIA and ZCIA extras + directory entry
    bcci_bytes = _tar_bundle(
        (('game.zcci', _z3ds(cci_data, b'NCSD')), ('update.cia', cia_data), ('dlc.zcia', zcia_data)),
        add_dir=True,
    )
    bcci_path = tmp_path / 'bundle.bcci'
    bcci_path.write_bytes(bcci_bytes)
    assert Nintendo3DSBCCI.file_match(bcci_path) is FormatMatch.FULL_MATCH
    assert Nintendo3DSBCXI.file_match(bcci_path) is FormatMatch.BAD_STRUCTURE
    bcci = Nintendo3DSBCCI(bcci_path)
    assert bcci['data'].read() == cci_data
    assert bcci['cia0'].read() == cia_data
    assert bcci['cia1'].read() == zcia_data
    assert bcci.hashes['libretro_crc'] == f'{zlib.crc32(bcci_bytes):08X}|crc'

    # BCXI with CXI primary + CIA extra
    bcxi_bytes = _tar_bundle((('game.cxi', cxi_data), ('update.cia', cia_data)))
    bcxi_path = tmp_path / 'bundle.bcxi'
    bcxi_path.write_bytes(bcxi_bytes)
    assert Nintendo3DSBCXI.file_match(bcxi_path) is FormatMatch.FULL_MATCH
    assert Nintendo3DSBCCI.file_match(bcxi_path) is FormatMatch.BAD_STRUCTURE
    bcxi = Nintendo3DSBCXI(bcxi_path)
    assert bcxi['data'].read() == cxi_data
    assert 'fs0' in bcxi
    assert bcxi['cia0'].read() == cia_data
    assert bcxi.hashes['libretro_crc'] == f'{zlib.crc32(bcxi_bytes):08X}|crc'


@pytest.mark.parametrize(('format_id', 'image_type'), (
    ('nintendo-3ds-zcci', b'NCSD'),
    ('nintendo-3ds-zcxi', b'NCCH'),
    ('nintendo-3ds-z3dsx', b'3DSX'),
    ('nintendo-3ds-zcia', b'CIA\0'),
    ('nintendo-3ds-bcci', None),
))
def test_view_derivations(tmp_path: Path, format_id: str, image_type: bytes | None) -> None:
    '''The data of Z3DS files MUST be decompressed data, and that of bundles MUST be extracted data.'''
    data = {b'NCSD': _cci, b'NCCH': _cxi, b'3DSX': _3dsx, b'CIA\0': _cia, None: _cci}[image_type]()
    path = tmp_path / f'game.{format_id.rpartition("-")[2]}'
    path.write_bytes(_tar_bundle((('game.cci', data),)) if image_type is None else _z3ds(data, image_type))
    derivation = ViewDerivation.EXTRACTED if image_type is None else ViewDerivation.DECOMPRESSED

    stored, derived = FORMAT_REGISTRY[format_id](path).match_views
    assert (stored.role, stored.derivations, stored.path) == (ROMViewRole.STORED, frozenset(), path)
    assert (derived.role, derived.derivations, derived.path) == (ROMViewRole.DERIVED, {derivation}, None)
    assert derived.data.read() == data
    endings = {b'NCSD': '.cci', b'NCCH': '.cxi', b'3DSX': '.3dsx', b'CIA\0': '.cia'}
    assert canonical_files(FORMAT_REGISTRY[format_id](path)) == (None if image_type is None else {endings[image_type]: data})


def test_invalid_bundles(tmp_path: Path) -> None:
    not_tar = tmp_path / 'not.bcci'
    not_tar.write_bytes(b'not a tar archive')
    assert Nintendo3DSBCCI.file_match(not_tar) is FormatMatch.BAD_STRUCTURE

    no_primary = tmp_path / 'no_primary.bcci'
    no_primary.write_bytes(_tar_bundle((('update.cia', _cia()),)))
    assert Nintendo3DSBCCI.file_match(no_primary) is FormatMatch.BAD_STRUCTURE

    dup_cci = tmp_path / 'dup.bcci'
    dup_cci.write_bytes(_tar_bundle((('a.cci', _cci()), ('b.cci', _cci()))))
    assert Nintendo3DSBCCI.file_match(dup_cci) is FormatMatch.BAD_STRUCTURE

    dup_cxi = tmp_path / 'dup.bcxi'
    dup_cxi.write_bytes(_tar_bundle((('a.cxi', _cxi()), ('b.cxi', _cxi()))))
    assert Nintendo3DSBCXI.file_match(dup_cxi) is FormatMatch.BAD_STRUCTURE

    bad_member = tmp_path / 'bad_member.bcxi'
    bad_member.write_bytes(_tar_bundle((('a.cxi', _cxi()), ('junk.bin', b'junk'))))
    assert Nintendo3DSBCXI.file_match(bad_member) is FormatMatch.BAD_STRUCTURE

    sym_bundle = tmp_path / 'sym.bcci'
    sym_bundle.write_bytes(_tar_bundle((('a.cci', _cci()),), add_symlink=True))
    assert Nintendo3DSBCCI.file_match(sym_bundle) is FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('wrapped', (False, True))
@pytest.mark.parametrize('size, accepted', (
    (64 * 1024 * 1024, False),
    (128 * 1024 * 1024 - 0x200, False),
    (128 * 1024 * 1024, True),
    (192 * 1024 * 1024, True),
    (8 * 1024 * 1024 * 1024, True),
    (8 * 1024 * 1024 * 1024 + 0x200, False),
    (0xffff_ffff * 0x200, False),
))
def test_padding_candidates(size: int, accepted: bool, wrapped: bool, tmp_path: Path) -> None:
    '''Only the media size MUST be tried, even if no cartridge has it, unless it is outside the limits.'''
    data = bytearray(_cci())
    struct.pack_into('<I', data, 0x104, size // 0x200)
    path = tmp_path / ('game.zcci' if wrapped else 'game.cci')
    path.write_bytes(_zcci(bytes(data)) if wrapped else data)

    rom = (Nintendo3DSZCCI if wrapped else Nintendo3DSCCI)(path)
    assert rom.padding_candidates() == tuple(Padding(size=size, byte=byte) for byte in (0x00, 0xff) if accepted)
    if accepted:
        view = rom.untrimmed_view(Padding(size=size, byte=0xff))
        decompressed = frozenset({ViewDerivation.DECOMPRESSED}) if wrapped else frozenset()
        assert view.derivations == decompressed | {ViewDerivation.PADDING_RESTORED}
        assert view.data.size == size
        # The padding directly follows the data that is present, and reaches up to the end.
        view.data.seek(len(data) - 2)
        assert view.data.read(4) == data[-2:] + b'\xff\xff'
        view.data.seek(-2, 2)
        assert view.data.read() == b'\xff\xff'


def test_padding_candidates_of_full_dump(tmp_path: Path) -> None:
    '''An image with the size that its header states MUST NOT have candidates.'''
    data = bytearray(_cci())
    size = 128 * 1024 * 1024
    struct.pack_into('<I', data, 0x104, size // 0x200)
    path = tmp_path / 'game.cci'
    with path.open('wb') as file:
        file.write(data)
        file.truncate(size)
    assert Nintendo3DSCCI(path).padding_candidates() == ()


def test_trimming_rules() -> None:
    '''Only cartridge images MUST have trimming rules, and the full dump of a ZCCI is a CCI.'''
    module = FORMAT_REGISTRY['nintendo-3ds-cci'].__module__
    rules = {fmt: fmt.META.trimming for fmt in FORMAT_REGISTRY.formats.values() if fmt.__module__ == module}
    assert {fmt for fmt, rule in rules.items() if rule is not None} == {
        Nintendo3DSCCI, Nintendo3DSCCIRomWeaver, Nintendo3DSZCCI, Nintendo3DSZCCIRomWeaver,
    }
    for fmt in (Nintendo3DSCCIRomWeaver, Nintendo3DSZCCI, Nintendo3DSZCCIRomWeaver):
        assert fmt.META.trimming is not None
        assert fmt.META.trimming.part_format == Nintendo3DSCCI.META.id


def test_z3ds_options(tmp_path: Path) -> None:
    '''The compression level and block size MUST be used for every Z3DS format, without changing the data.'''
    source = tmp_path / 'game.3ds'
    source.write_bytes(_cci())
    rom = Nintendo3DSCCI(source)
    sizes = []
    cases: tuple[dict[str, int | str | None], ...] = (
        {}, {'compression-level': 19}, {'block-size': 0x200}, {'compression': None, 'block-size': 1 << 30},
    )
    for index, options in enumerate(cases):
        target = tmp_path / f'{index}.zcci'
        Nintendo3DSZCCI.convert(rom, target, options)
        assert Nintendo3DSZCCI(target)['data'].read() == source.read_bytes()
        sizes.append(int.from_bytes(target.read_bytes()[-9:-5], 'little'))
    assert sizes == [-(-source.stat().st_size // block) for block in (0x40000, 0x40000, 0x200, 1 << 30)]

    for fmt in (Nintendo3DSZCCI, Nintendo3DSZCCIRomWeaver, Nintendo3DSZCXI, Nintendo3DSZ3DSX, Nintendo3DSZCIA):
        assert fmt.META.converter is not None
        assert fmt.META.converter.options.keys() == {'compression', 'compression-level', 'block-size'}


@pytest.mark.parametrize(('options', 'error'), (
    ({'compression': 'none'}, "Invalid value 'none'"),
    ({'compression-level': 0}, 'from 1 to 22'),
    ({'compression-level': 23}, 'from 1 to 22'),
    ({'block-size': 0}, 'power of two'),
    ({'block-size': 3000}, 'power of two'),
    ({'block-size': 1 << 31}, 'power of two'),
))
def test_z3ds_invalid_options(options: dict[str, str | int], error: str) -> None:
    '''Options that are not valid MUST be rejected without needing a source.'''
    assert Nintendo3DSZCXI.META.converter is not None
    with pytest.raises(ValueError, match=error):
        Nintendo3DSZCXI.META.converter.check_options(options)
