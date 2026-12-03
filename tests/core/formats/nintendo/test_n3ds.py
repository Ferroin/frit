# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for NCSD cartridge images and the Azahar Z3DS wrapper.'''

from typing import TYPE_CHECKING
lazy import io
lazy import struct
lazy import zlib

lazy from compression.zstd import CompressionParameter, compress, decompress

import pytest

lazy from frit.core.file import open_file
lazy from frit.core.formats.nintendo.n3ds import Nintendo3DSCCI, Nintendo3DSZCCI, _libretro_product_code, _ZCCIStream
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.base import ROMFSDir, ROMFSFile, ROMFSImage
lazy from frit.core.rom.fs.access import resolve_path
lazy from frit.core.types.format import FormatMatch, InvalidFormat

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
    with pytest.raises(InvalidFormat, match='Invalid ZCCI frame'):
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
    with pytest.raises(ValueError, match='Empty compressed ZCCI frame'):
        _ZCCIStream(io.BytesIO(image))


def test_zcci_frame_size_mismatch() -> None:
    '''A frame whose decompressed size differs from its seek table entry MUST be rejected when read.'''
    image = bytearray(_zcci(_cci()))
    first = _seek_table_entry(image, 0) + 4
    second = _seek_table_entry(image, 1) + 4
    struct.pack_into('<I', image, first, struct.unpack_from('<I', image, first)[0] + 1)
    struct.pack_into('<I', image, second, struct.unpack_from('<I', image, second)[0] - 1)
    stream = _ZCCIStream(io.BytesIO(image))
    with pytest.raises(ValueError, match='ZCCI frame does not match its seek table entry'):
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
