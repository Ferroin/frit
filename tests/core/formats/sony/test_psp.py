# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''PSP game UMD tests.

   Disc paths and signatures follow PPSSPP Core/Loaders.cpp, and SFO layout follows Core/ELF/ParamSFO.cpp.
   Hash expectations follow rcheevos rc_hash_psp() / rc_hash_cd_file(), and RetroArch detect_psp_game() /
   detect_system() in tasks/task_database_cue.c. All ROM bytes are synthetic (see psp_builder.py).
'''

from typing import TYPE_CHECKING, cast
lazy import hashlib
lazy import struct
lazy import zlib

lazy from zipfile import ZipFile

import pytest

from frit.core.formats.sony import PLAYSTATION_PORTABLE, PSPCHD, PSPCHDCD, PSPCSO, PSPISO, PSPZSO, PSPDisc, psp
lazy from frit.core.file import SharedFileView, open_file
lazy from frit.core.formats.sony.psp import RAPSPHash
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.base import ROM
lazy from frit.core.rom.fs.iso9660 import ISO9660File
lazy from frit.core.rom.optical.base import OPTICAL_MEDIA_TYPES, OpticalMedia
lazy from frit.core.rom.optical.chd._native import NativeHunks
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.helpers import canonical_files, require_sparse_files
lazy from tests.upstream_ids import check_libretro_id, libretro_crc, retroarch_chd_crc, retroarch_serial, retroarch_single_track_id

from .ciso_builder import ciso
from .psp_builder import EXECUTABLE, chd, image, sfo

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

FORMATS: Final = (('iso', PSPISO), ('chd', PSPCHD), ('chd-cd', PSPCHDCD), ('cso', PSPCSO), ('zso', PSPZSO))


@pytest.fixture(params=('python', 'libchdr'))
def backend(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    if request.param == 'python':
        monkeypatch.setattr(NativeHunks, 'open', classmethod(lambda *_args, **_kwargs: None))
    return str(request.param)


def _cso(data: bytes, *, version: int = 1, shift: int = 2, block_size: int = 4096) -> bytes:
    count = (len(data) + block_size - 1) // block_size
    start = 0x18 + (count + 1) * 4
    offsets = []
    blocks = bytearray()
    for index in range(count):
        blocks.extend(bytes((-(start + len(blocks))) % (1 << shift)))
        offset = (start + len(blocks)) >> shift
        block = data[index * block_size:(index + 1) * block_size]
        if index % 2:
            encoder = zlib.compressobj(wbits=-15)
            block = encoder.compress(block) + encoder.flush()
        else:
            offset |= 0x8000_0000
        offsets.append(offset)
        blocks.extend(block)
    blocks.extend(bytes((-(start + len(blocks))) % (1 << shift)))
    offsets.append((start + len(blocks)) >> shift)
    return struct.pack('<4sIQIBB2x', b'CISO', 0, len(data), block_size, version, shift) + struct.pack(f'<{count + 1}I', *offsets) + blocks


def write(tmp_path: Path, kind: str, data: bytes | None = None) -> Path:
    data = image() if data is None else data
    if kind == 'cso':
        suffix, contents = 'cso', _cso(data)
    elif kind == 'zso':
        suffix, contents = 'zso', ciso(data, lz4=True)
    elif kind == 'iso':
        suffix, contents = 'iso', data
    else:
        suffix, contents = 'chd', chd(data, cd=kind == 'chd-cd')
    path = tmp_path / f'Synthetic (Disc 2).{suffix}'
    path.write_bytes(contents)
    return path


@pytest.mark.parametrize('kind,fmt', FORMATS)
def test_game(tmp_path: Path, backend: str, kind: str, fmt: type[PSPDisc]) -> None:
    path = write(tmp_path, kind)
    assert fmt.file_match(path) is FormatMatch.FULL_MATCH
    with open_file(path) as opened:
        assert fmt.file_match(opened) is FormatMatch.FULL_MATCH
    rom = fmt(path)
    assert rom.serial == 'UCUS00001'
    assert rom.media is OpticalMedia.UMD_SL
    assert rom.parameters['TITLE'] == 'Synthetic Game 日本語'
    assert rom.parameters['PARENTAL_LEVEL'] == 1
    assert rom.parameters['BINARY'] == b'\0\xff\0'
    assert rom['fs0'] is rom.filesystem is rom['track01']
    assert rom.disc_regions['whole_disc'] == (rom.filesystem,)
    assert set(rom) == {'raw', 'data', 'track01', 'fs0'}
    rom['raw'].seek(0)
    assert rom['raw'].read() == path.read_bytes()
    rom['track01'].seek(0)
    assert rom['track01'].read(len(image())) == image()
    expected_data = image()
    assert rom.hashes['md5'] == hashlib.md5(expected_data, usedforsecurity=False).hexdigest()
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(sfo() + EXECUTABLE, usedforsecurity=False).hexdigest()
    if kind in ('cso', 'zso'):
        # RetroArch does not decode CSO or ZSO images, and identifies them by the CRC32 of the whole file.
        assert rom.hashes['libretro_crc'] == f'{zlib.crc32(path.read_bytes()):08X}|crc'
    else:
        assert rom.hashes['libretro_crc'] == 'UCUS-00001-1|serial'
    assert rom.info['parameters'] == rom.parameters
    # A CD holds the sectors as a BIN file, and an ISO image is in this form already.
    assert canonical_files(rom) == (None if kind == 'iso' else {'.bin' if kind == 'chd-cd' else '.iso': expected_data})
    assert PLAYSTATION_PORTABLE.file_match(path) is FormatMatch.FULL_MATCH
    path2 = path.with_suffix('.unknown')
    path.rename(path2)
    assert fmt.file_match(path2) is FormatMatch.STRUCTURE_MATCH


@pytest.mark.parametrize('kind,fmt', FORMATS)
def test_registry(kind: str, fmt: type[PSPDisc]) -> None:
    for prefix in ('sony-playstation-portable', 'sony-psp', 'playstation-portable', 'psp'):
        assert FORMAT_REGISTRY[f'{prefix}-{kind}'] is fmt
        assert FORMAT_REGISTRY[prefix] is PLAYSTATION_PORTABLE


@pytest.mark.parametrize('fmt', (PSPCHD, PSPCHDCD, PSPCSO, PSPISO, PSPZSO))
@pytest.mark.parametrize('contents', (b'', b'MComprHD', bytes(2048)))
def test_invalid(tmp_path: Path, fmt: type[PSPDisc], contents: bytes) -> None:
    path = tmp_path / 'bad.iso'
    path.write_bytes(contents)
    assert fmt.file_match(path) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat):
        fmt(path)


@pytest.mark.parametrize('kind,fmt', FORMATS)
def test_layouts_distinct(tmp_path: Path, backend: str, kind: str, fmt: type[PSPDisc]) -> None:
    path = write(tmp_path, kind)
    for other_kind, other in FORMATS:
        if other_kind != kind:
            assert other.file_match(path) is FormatMatch.BAD_STRUCTURE
            with pytest.raises(InvalidFormat):
                other(path)


@pytest.mark.parametrize('files', (
    {}, {'UMD_VIDEO\\PARAM.SFO': sfo()}, {'UMD_AUDIO\\PARAM.SFO': sfo()},
    {'PSP_GAME\\SYSDIR\\UPDATE\\EBOOT.BIN': EXECUTABLE},
    {'PSP_GAME\\PARAM.SFO': b'bad', 'PSP_GAME\\SYSDIR\\EBOOT.BIN': EXECUTABLE},
    {'PSP_GAME\\PARAM.SFO': sfo((('CATEGORY', 0x0204, b'UV\0'),)), 'PSP_GAME\\SYSDIR\\EBOOT.BIN': EXECUTABLE},
    {'PSP_GAME\\PARAM.SFO': sfo()},
    {'PSP_GAME\\PARAM.SFO': sfo(), 'PSP_GAME\\SYSDIR\\EBOOT.BIN': b'bad!'},
    {'PSP_GAME\\PARAM.SFO\\CHILD': b'', 'PSP_GAME\\SYSDIR\\EBOOT.BIN': EXECUTABLE},
    {'PSP_GAME': b'file'},
))
def test_non_game(tmp_path: Path, files: dict[str, bytes]) -> None:
    path = write(tmp_path, 'iso', image(files))
    assert PSPISO.file_match(path) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat):
        PSPISO(path)


@pytest.mark.parametrize('kind,fmt', (('iso', PSPISO), ('chd', PSPCHD), ('chd-cd', PSPCHDCD)))
def test_homebrew(tmp_path: Path, kind: str, fmt: type[PSPDisc]) -> None:
    # No UMD_DATA.BIN, retail system identifier, or serial is needed for an unencrypted homebrew game.
    data = bytearray(image({'PSP_GAME\\PARAM.SFO': sfo((('CATEGORY', 0x0204, b'UG\0'),)),
                            'PSP_GAME\\SYSDIR\\EBOOT.BIN': b'\x7fELF'}))
    data[0x8008:0x8028] = b'HOMEBREW'.ljust(32)
    path = write(tmp_path, kind, bytes(data))
    rom = fmt(path)
    assert rom.serial is None
    check_libretro_id(rom, retroarch_single_track_id(kind, path, bytes(data)))


def test_iso_other_extension(tmp_path: Path) -> None:
    '''RetroArch only reads files with the .iso extension as ISO images, and identifies others by the CRC32 of the file.'''
    path = tmp_path / 'game.img'
    path.write_bytes(image())
    check_libretro_id(PSPISO(path), libretro_crc(image()))


def test_archive(tmp_path: Path) -> None:
    path = tmp_path / 'disc.zip'
    with ZipFile(path, 'w') as archive:
        archive.writestr('game.iso', image())
    assert PSPISO._match_format(path) is FormatMatch.UNDETECTABLE
    assert FORMAT_REGISTRY.match(PSPISO, path) is FormatMatch.FULL_MATCH
    assert PSPISO(path).serial == 'UCUS00001'


def test_chd_track_validation(tmp_path: Path, backend: str) -> None:
    path = tmp_path / 'disc.chd'
    for kwargs in ({'track_type': 'AUDIO'}, {'tracks': 2}):
        path.write_bytes(chd(image(), cd=True, **kwargs))
        assert PSPCHDCD.file_match(path) is FormatMatch.BAD_STRUCTURE
    path.write_bytes(chd(image(), parent=True))
    assert PSPCHD.file_match(path) is FormatMatch.BAD_STRUCTURE


def test_hash_type() -> None:
    with pytest.raises(TypeError):
        RAPSPHash().update(cast(ROM, object()))


def test_media_sizes(tmp_path: Path) -> None:
    require_sparse_files(tmp_path)
    # Sparse cooked ISOs exercise capacity checks without allocating full UMDs.
    path = write(tmp_path, 'iso')
    with path.open('r+b') as stream:
        stream.truncate(OPTICAL_MEDIA_TYPES[OpticalMedia.UMD_SL].max_size + 2048)
    assert PSPISO(path).media is OpticalMedia.UMD_DL
    with path.open('r+b') as stream:
        stream.truncate((OPTICAL_MEDIA_TYPES[OpticalMedia.UMD_DL].max_size // 2048 + 1) * 2048)
    assert PSPISO.file_match(path) is FormatMatch.BAD_STRUCTURE


def test_large_sfo(tmp_path: Path) -> None:
    path = write(tmp_path, 'iso', image({'PSP_GAME\\PARAM.SFO': bytes(0x10_0001),
                                         'PSP_GAME\\SYSDIR\\EBOOT.BIN': EXECUTABLE}))
    assert PSPISO.file_match(path) is FormatMatch.BAD_STRUCTURE


def test_hash_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rom = PSPISO(write(tmp_path, 'iso'))
    digest = RAPSPHash()
    assert digest.value == ''
    monkeypatch.setattr(ISO9660File, 'read', lambda self, size=-1: b'')
    digest.update(rom)
    assert digest.value == 'Hashing failed: could not read PARAM.SFO or EBOOT.BIN'


def test_hash_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rom = PSPISO(write(tmp_path, 'iso'))
    monkeypatch.setattr(psp, '_RA_MAX_FILE_SIZE', 8)
    digest = RAPSPHash()
    digest.update(rom)
    assert digest.value == hashlib.md5(sfo()[:8] + EXECUTABLE[:8], usedforsecurity=False).hexdigest()


def test_abstract_loader(tmp_path: Path) -> None:
    with open_file(write(tmp_path, 'iso')) as opened:
        with pytest.raises(NotImplementedError):
            PSPDisc._load(opened)


@pytest.mark.parametrize('cd,track_type,fmt', (
    (False, 'MODE1', PSPCHD), (True, 'MODE1', PSPCHDCD), (True, 'MODE1_RAW', PSPCHDCD),
))
def test_compressed_chd(tmp_path: Path, backend: str, cd: bool, track_type: str, fmt: type[PSPDisc]) -> None:
    path = tmp_path / 'compressed.chd'
    path.write_bytes(chd(image(), cd=cd, track_type=track_type, compressed=True))
    rom = fmt(path)
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(sfo() + EXECUTABLE, usedforsecurity=False).hexdigest()
    rom.filesystem.seek(0)
    assert rom.filesystem.read() == image()
    if track_type == 'MODE1_RAW':
        # Standard hashes include all 2352 bytes of each extracted raw Mode 1 sector.
        expected = b''.join(
            b'\0' + b'\xff' * 10 + b'\0' + bytes((0, 2, index % 75, 1)) + image()[offset:offset + 2048] + bytes(288)
            for index, offset in enumerate(range(0, len(image()), 2048))
        )
        # RetroArch scans raw sectors as they are stored, in which it does not detect the system of PSP discs.
        assert retroarch_serial(expected, path.name) is None
        check_libretro_id(rom, retroarch_chd_crc([('MODE1_RAW', expected)]))
    else:
        expected = image()
        assert rom.hashes['libretro_crc'] == 'UCUS-00001|serial'
    assert rom.hashes['md5'] == hashlib.md5(expected, usedforsecurity=False).hexdigest()


def test_zso_conversion(tmp_path: Path) -> None:
    '''ZSO images MUST convert losslessly to every PSP conversion target.'''
    data = image()
    path = tmp_path / 'game.zso'
    path.write_bytes(ciso(data, lz4=True, block_size=2048))
    rom = PSPZSO(path)
    assert rom.media is OpticalMedia.UMD_SL
    iso = tmp_path / 'export.iso'
    PSPISO.convert(rom, iso)
    assert iso.read_bytes() == data
    target = tmp_path / 'export.chd'
    PSPCHD.convert(rom, target)
    converted = PSPCHD(target)
    converted.filesystem.seek(0)
    assert converted.filesystem.read() == data


def test_cso_legacy_and_partial_block(tmp_path: Path) -> None:
    data = image()
    data += bytes(2048) if len(data) % 4096 == 0 else b''
    path = tmp_path / 'legacy.cso'
    path.write_bytes(_cso(data, version=0, shift=0, block_size=8192))
    rom = PSPCSO(path)
    target = tmp_path / 'export.iso'
    PSPISO.convert(rom, target)
    assert target.read_bytes() == data
    rom['data'].seek(-2049, 2)
    assert rom['data'].read() == data[-2049:]


@pytest.mark.parametrize('lz4', (False, True))
def test_cso_coalesces_padded_block_reads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lz4: bool) -> None:
    '''Stored and compressed extents share a read across alignment padding.'''
    data = bytes(range(256)) * 40
    path = tmp_path / ('padded.zso' if lz4 else 'padded.cso')
    path.write_bytes(ciso(data, lz4=lz4, shift=13))
    read = SharedFileView.read
    sizes = []

    def count_read(self: SharedFileView, size: int = -1) -> bytes:
        sizes.append(size)
        return read(self, size)

    monkeypatch.setattr(SharedFileView, 'read', count_read)
    with open_file(path) as opened:
        source = (PSPZSO if lz4 else PSPCSO)._load(opened)
        image = source.files[path.name]
        sizes.clear()
        image.seek(11)
        assert image.read() == data[11:]
        assert len(sizes) == 1


@pytest.mark.parametrize('damage', ('version', 'index', 'extent', 'stored', 'deflate'))
def test_invalid_cso(tmp_path: Path, damage: str) -> None:
    data = bytearray(_cso(image(), block_size=2048, shift=0))
    if damage == 'version':
        data[0x14] = 3
    elif damage == 'index':
        del data[0x1c:]
    elif damage == 'extent':
        struct.pack_into('<I', data, 0x18, 0x8000_0018)
    elif damage == 'stored':
        start, = struct.unpack_from('<I', data, 0x18)
        struct.pack_into('<I', data, 0x1c, (start & 0x7fff_ffff) + 1)
    else:
        # The primary volume descriptor occupies sector 16. Damage the Deflate stream for sector 17.
        offset, = struct.unpack_from('<I', data, 0x18 + 17 * 4)
        data[offset] = 7

    path = tmp_path / 'bad.cso'
    path.write_bytes(data)
    if damage in ('stored', 'deflate'):
        with open_file(path) as opened, pytest.raises(ValueError):
            source = PSPCSO._load(opened)
            part = source.files[path.name]
            part.seek(17 * 2048 if damage == 'deflate' else 0)
            part.read(2048)
    else:
        assert PSPCSO.file_match(path) is FormatMatch.BAD_STRUCTURE
