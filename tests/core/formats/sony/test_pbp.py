# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Synthetic PBP packages based on PPSSPP's PBP and NPDRM readers and DuckStation's CDImagePBP layout.'''

import struct

from typing import TYPE_CHECKING
lazy import hashlib
lazy import zlib

lazy from zipfile import ZipFile

import pytest

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.cmac import CMAC

from frit.core.formats.sony import (
    PLAYSTATION_PORTABLE,
    PSPCHD,
    PSPCHDCD,
    PSPCSO,
    PSPISO,
    PSPNPDRM,
    PSPPBP,
    PSPZSO,
    PlayStationCCD,
    PlayStationCHD,
    PlayStationCUE,
    PlayStationISO,
    PlayStationMDS,
    PlayStationPBP,
    PlayStationTOC,
    PSPEbootPBP,
)
lazy from frit.core.file import open_file
lazy from frit.core.formats.sony._lzrc import decompress_lzrc
lazy from frit.core.formats.sony._pbp import build_sfo
lazy from frit.core.formats.sony.ps1 import _convert_ps1_pbp
lazy from frit.core.formats.sony.psp import _convert_psp_pbp
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.optical.base import DiscSource
lazy from frit.core.rom.optical.cue import CUETrack, CUETrackType
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.disc_descriptors import DescriptorTrack, write_ccd, write_mds
lazy from tests.helpers import private_rom_plugin

lazy from .ciso_builder import ciso
lazy from .conftest import RAW_SECTOR, Disc, DiscWriter, build_track, exe
lazy from .psp_builder import chd as psp_chd, image, sfo

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

# Encoded independently with tpunix/kirk_engine's npdpc/tlzrc.c.
_LZRC_A: Final = bytes.fromhex('05df00010ed61b36f6ef4f8c66e7a37214dd899982000000')


def _pbp(metadata: bytes = b'', executable: bytes = b'', archive: bytes = b'') -> bytes:
    data_psp = 0x28 + len(metadata)
    return struct.pack('<4s9I', b'\0PBP', 0x10000, 0x28, *((data_psp,) * 6), data_psp + len(executable)) + metadata + executable + archive


def _npumd(data: bytes, *, flags: int = 4, compressed: bool = False) -> bytes:
    archive = bytearray(0x100)
    archive[:8] = b'NPUMDIMG'
    struct.pack_into('<I', archive, 0x0c, 1)
    struct.pack_into('<I', archive, 0x64, len(data) // 0x800 - 1)
    struct.pack_into('<I', archive, 0x6c, 0x100)
    start = len(archive) + len(data) // 0x800 * 0x20
    contents = bytearray()
    for index in range(0, len(data), 0x800):
        block = _LZRC_A if compressed and not index else data[index:index + 0x800]
        offset = start + len(contents)
        # All four checksum words are distinct to exercise the independent XOR masks.
        archive += struct.pack('<8I', 1, 2, 4, 8, offset ^ 12, len(block) ^ 6, flags ^ 9, 3)
        contents += block
    return bytes(archive + contents)


def _encrypted_npumd(data: bytes, keys: tuple[bytes, ...], *, compressed: bool) -> bytes:
    kirk_38, kirk_39, kirk_63, mac_mask, prefix_mask, wrap_mask = keys
    header = bytearray(_npumd(data)[:0x100])

    def xor(left: bytes, right: bytes) -> bytes:
        return bytes(a ^ b for a, b in zip(left, right, strict=True))

    def encrypt(key: bytes, value: bytes) -> bytes:
        encryptor = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
        return encryptor.update(value) + encryptor.finalize()

    prefix = b'Synthetic IV'
    version = hashlib.sha256(b'Synthetic version').digest()[:16]
    wrapped = encrypt(kirk_39, xor(prefix + bytes(4), prefix_mask))
    header[0xa0:0xb0] = xor(xor(wrapped, version), wrap_mask)
    stream_cipher = Cipher(algorithms.AES(kirk_63), modes.ECB())

    def scramble(value: bytes, seed: int) -> bytes:
        previous = prefix + struct.pack('<I', seed) if seed else bytes(16)
        decryptor = stream_cipher.decryptor()
        result = bytearray()
        for start in range(0, len(value), 16):
            seed += 1
            counter = prefix + struct.pack('<I', seed)
            result.extend(xor(value[start:start + 16], xor(decryptor.update(counter), previous)))
            previous = counter
        decryptor.finalize()
        return bytes(result)

    header[0x40:0xa0] = scramble(bytes(header[0x40:0xa0]), 0)
    mac = CMAC(algorithms.AES(kirk_38))
    mac.update(bytes(header[:0xc0]))
    header[0xc0:0xd0] = encrypt(kirk_63, encrypt(kirk_38, xor(xor(mac.finalize(), mac_mask), version)))

    table = bytearray()
    contents = bytearray()
    start = len(header) + len(data) // 2048 * 0x20
    for index in range(0, len(data), 2048):
        offset = start + len(contents)
        block = data[index:index + 2048]
        if compressed and not index:
            block = _LZRC_A.ljust(32, b'\0')
        flags = 4 if index == 2048 else 0
        table += struct.pack('<8I', 1, 2, 4, 8, offset ^ 12, len(block) ^ 6, flags ^ 9, 3)
        contents += block if flags else scramble(block, offset >> 4)
    return bytes(header + table + contents)


@pytest.mark.parametrize('compressed', (False, True))
def test_psp_npdrm(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, compressed: bool) -> None:
    names = ('kirk_38', 'kirk_39', 'kirk_63', 'amctrl_1cd4', 'amctrl_1ce4', 'amctrl_1cf4')
    keys = tuple(hashlib.sha256(name.encode()).digest()[:16] for name in names)
    settings = dict(zip(names, (key.hex() for key in keys), strict=True))
    data = b'A' * 2048 + image()[2048:]
    pbp = _pbp(sfo(), archive=_encrypted_npumd(data, keys, compressed=compressed))
    path = tmp_path / 'Encrypted.pbp'
    path.write_bytes(pbp)
    assert FORMAT_REGISTRY['sony-playstation-portable-npdrm'] is PSPNPDRM

    module = 'frit.core.formats'
    plugin = 'sony_psp'
    with private_rom_plugin(monkeypatch, plugin) as manager:
        assert PSPNPDRM.file_match(path) is FormatMatch.BAD_STRUCTURE
        with pytest.raises(InvalidFormat, match='requires configured PSP KIRK keys'):
            PSPNPDRM(path)
        manager.reload_plugin(module, plugin, {'kirk_38': 'invalid'})
        assert PSPNPDRM.file_match(path) is FormatMatch.BAD_STRUCTURE
        manager.reload_plugin(module, plugin, settings | {'kirk_38': keys[-1].hex()})
        assert PSPNPDRM.file_match(path) is FormatMatch.BAD_STRUCTURE
        manager.reload_plugin(module, plugin, settings)
        assert PLAYSTATION_PORTABLE.file_match(path) is FormatMatch.FULL_MATCH
        assert PSPPBP.file_match(path) is FormatMatch.BAD_STRUCTURE
        assert PlayStationPBP.file_match(path) is FormatMatch.BAD_STRUCTURE
        assert PSPEbootPBP.file_match(path) is FormatMatch.BAD_STRUCTURE
        rom = PSPNPDRM(path)
        assert rom.serial == 'UCUS00001'
        assert rom['data'].read() == data
        assert rom['raw'].read() == pbp
        assert rom.hashes['retroachievements_hash'] == hashlib.md5(pbp, usedforsecurity=False).hexdigest()
        assert rom.hashes['libretro_crc'] == 'UCUS-00001|serial'
        manager.reload_plugin(module, plugin, {})
        assert PSPNPDRM.file_match(path) is FormatMatch.BAD_STRUCTURE
        rom['data'].seek(0)
        assert rom['data'].read() == data


def _msf(frames: int) -> bytes:
    return bytes(int(str(value), 16) for value in (frames // 4500, frames // 75 % 60, frames % 75))


def _psiso(data: bytes, audio: bytes, compression: int, *, relative_toc: bool = False) -> bytes:
    data_start = 0x10_0000
    archive = bytearray(data_start)
    archive[:12] = b'PSISOIMG0000'
    struct.pack_into('<I', archive, 0xbfc, data_start)

    audio_start = len(data) // RAW_SECTOR + 150
    audio_end = audio_start + len(audio) // RAW_SECTOR
    toc = (
        (0x41, 0xa0, 0, 75),
        (0x01, 0xa1, 0, 150),
        (0x01, 0xa2, 0, audio_end - 150 if relative_toc else audio_end),
        (0x41, 1, 0, 150),
        (0x01, 2, audio_start - 150 if relative_toc else audio_start, audio_start),
    )
    for index, (kind, point, pregap, start) in enumerate(toc):
        offset = 0x800 + index * 10
        archive[offset:offset + 10] = bytes((kind, 0, point)) + _msf(pregap) + b'\0' + _msf(start)
    archive[0x807] = 1
    archive[0x811] = 2

    sectors = data + audio
    block_size = 16 * RAW_SECTOR
    for index, start in enumerate(range(0, len(sectors), block_size)):
        block = sectors[start:start + block_size].ljust(block_size, b'\0')
        if compression:
            encoder = zlib.compressobj(wbits=compression)
            block = encoder.compress(block) + encoder.flush()
        struct.pack_into('<II', archive, 0x4000 + 0x20 * index, len(archive) - data_start, len(block))
        archive += block
    return bytes(archive)


@pytest.mark.parametrize('compressed', (False, True))
def test_psp_pbp(tmp_path: Path, compressed: bool) -> None:
    data = b'A' * 2048 + image()[2048:]
    pbp = _pbp(sfo(), archive=_npumd(data, compressed=compressed))
    path = tmp_path / 'Synthetic.pbp'
    path.write_bytes(pbp)
    assert PSPPBP.file_match(path) is FormatMatch.FULL_MATCH
    assert PlayStationPBP.file_match(path) is FormatMatch.BAD_STRUCTURE
    assert PSPEbootPBP.file_match(path) is FormatMatch.BAD_STRUCTURE
    assert FORMAT_REGISTRY['sony-playstation-portable-pbp'] is PSPPBP
    rom = PSPPBP(path)
    assert rom.serial == 'UCUS00001'
    assert rom['data'].read() == data
    assert rom['raw'].read() == pbp
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(pbp, usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == 'UCUS-00001|serial'


def test_psp_eboot_pbp(tmp_path: Path) -> None:
    metadata = sfo((('CATEGORY', 0x0204, b'MG\0'), ('TITLE', 0x0204, b'Synthetic\0')))
    executable = b'\x7fELF' + bytes(48)
    data = _pbp(metadata, executable)
    archive = tmp_path / 'homebrew.zip'
    with ZipFile(archive, 'w') as zipped:
        zipped.writestr('PSP/GAME/Synthetic/EBOOT.PBP', data)
    path = archive / 'PSP/GAME/Synthetic/EBOOT.PBP'
    with open_file(path) as opened:
        assert PSPEbootPBP.file_match(opened) is FormatMatch.FULL_MATCH
        assert PSPPBP.file_match(opened) is FormatMatch.BAD_STRUCTURE
    assert FORMAT_REGISTRY['sony-playstation-portable-eboot-pbp'] is PSPEbootPBP
    rom = PSPEbootPBP(path)
    assert rom.info['parameters'] == {'CATEGORY': 'MG', 'TITLE': 'Synthetic'}
    rom['data'].seek(0)
    assert rom['data'].read() == data
    assert rom['PARAM.SFO'].read() == metadata
    assert rom['DATA.PSP'].read() == executable
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(data, usedforsecurity=False).hexdigest()
    assert rom.hashes['libretro_crc'] == f'{zlib.crc32(data):08X}|crc'


@pytest.mark.parametrize('compression', (0, -15, 15))
@pytest.mark.parametrize('multi', (False, True))
@pytest.mark.parametrize('relative_toc', (False, True))
def test_playstation_pbp(tmp_path: Path, compression: int, multi: bool, relative_toc: bool) -> None:
    first = build_track(Disc(files={'PSX.EXE': exe()}))
    second = build_track(Disc(files={'PSX.EXE': exe(b'\x02' * 2048)}))
    audio = b'\x7f' * RAW_SECTOR
    disc = _psiso(first, audio, compression, relative_toc=relative_toc)
    if multi:
        header = bytearray(0x8000)
        header[:16] = b'PSTITLEIMG000000'
        struct.pack_into('<2I', header, 0x200, len(header), len(header) + len(disc))
        disc = bytes(header) + disc + _psiso(second, audio, compression, relative_toc=relative_toc)

    path = tmp_path / 'Synthetic (Disc 2).pbp'
    path.write_bytes(_pbp(sfo((('DISC_ID', 0x0204, b'SLUS00000\0'),)), archive=disc))
    assert PlayStationPBP.file_match(path) is FormatMatch.FULL_MATCH
    assert PSPPBP.file_match(path) is FormatMatch.BAD_STRUCTURE
    assert PSPEbootPBP.file_match(path) is FormatMatch.BAD_STRUCTURE
    assert FORMAT_REGISTRY['sony-playstation-1-pbp'] is PlayStationPBP
    rom = PlayStationPBP(path)
    assert rom.boot_executable == 'PSX.EXE'
    assert rom['track02'].read() == audio
    assert rom['data'].read() == first + audio + (second + audio if multi else b'')
    assert rom.hashes['libretro_crc'] == 'SLUS-00000-1|serial'
    if multi:
        assert rom['disc02'].read() == second + audio
        assert rom['disc02_track02'].read() == audio
        assert rom['fs1'] is rom['disc02_track01']
        with pytest.raises(InvalidFormat, match='one disc'):
            PlayStationCUE.convert(rom, tmp_path / 'export.cue')
    else:
        sheet = tmp_path / 'export.cue'
        PlayStationCUE.convert(rom, sheet)
        assert PlayStationCUE(sheet)['data'].read() == first + audio


@pytest.mark.parametrize('payload', (b'', b'\0PBP', struct.pack('<4s9I', b'\0PBP', 0x10000, 0x29, *([0x28] * 7))))
def test_invalid_pbp_headers(tmp_path: Path, payload: bytes) -> None:
    path = tmp_path / 'bad.pbp'
    path.write_bytes(payload)
    for format_type in (PlayStationPBP, PSPPBP, PSPEbootPBP):
        assert format_type.file_match(path) is FormatMatch.BAD_STRUCTURE
        with pytest.raises(InvalidFormat):
            format_type(path)


def test_encrypted_pbp(tmp_path: Path) -> None:
    path = tmp_path / 'encrypted.pbp'
    path.write_bytes(_pbp(sfo(), archive=_npumd(image(), flags=0)))
    assert PSPPBP.file_match(path) is FormatMatch.BAD_STRUCTURE

    disc = bytearray(_psiso(build_track(Disc(files={'PSX.EXE': exe()})), bytes(RAW_SECTOR), 0))
    disc[0x400:0x404] = b'\0PGD'
    path.write_bytes(_pbp(archive=bytes(disc)))
    assert PlayStationPBP.file_match(path) is FormatMatch.BAD_STRUCTURE

    metadata = sfo((('CATEGORY', 0x0204, b'MG\0'),))
    path.write_bytes(_pbp(metadata, b'~PSP' + bytes(48)))
    assert PSPEbootPBP.file_match(path) is FormatMatch.BAD_STRUCTURE


def test_lzrc_bounds() -> None:
    assert decompress_lzrc(b'\x80\0\0\0\x01X', 1) == b'X'
    for payload, size in ((_LZRC_A, 2047), (_LZRC_A, 2049), (_LZRC_A[:7], 2048), (b'\x80\0\0\0\x01', 1), (b'', 1)):
        with pytest.raises(ValueError):
            decompress_lzrc(payload, size)


def test_build_sfo() -> None:
    from frit.core.formats.sony.psp import parse_sfo

    encoded = build_sfo({'CATEGORY': 'ME', 'DISC_ID': 'SLUS00000', 'PARENTAL_LEVEL': 1})
    assert parse_sfo(encoded) == {'CATEGORY': 'ME', 'DISC_ID': 'SLUS00000', 'PARENTAL_LEVEL': 1}


def _cso_bytes(data: bytes, block_size: int = 2048) -> bytes:
    count = len(data) // block_size
    start = 0x18 + (count + 1) * 4
    offsets = []
    blocks = bytearray()
    for index in range(count):
        offsets.append((start + len(blocks)) | 0x8000_0000)
        blocks += data[index * block_size:(index + 1) * block_size]
    offsets.append(start + len(blocks))
    return struct.pack('<4sIQIBB2x', b'CISO', 0, len(data), block_size, 1, 0) + struct.pack(f'<{count + 1}I', *offsets) + blocks


def test_convert_to_psp_pbp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 25 sectors exercises partial final block padding in NPUMDIMG.
    data = image() + b'\0' * 2048
    assert len(data) == 25 * 2048
    iso_path = tmp_path / 'game.iso'
    iso_path.write_bytes(data)
    cso_path = tmp_path / 'game.cso'
    cso_path.write_bytes(_cso_bytes(data))
    zso_path = tmp_path / 'game.zso'
    zso_path.write_bytes(ciso(data, lz4=True))
    chd_path = tmp_path / 'game.chd'
    chd_path.write_bytes(psp_chd(data, cd=False))
    chd_cd_path = tmp_path / 'game_cd.chd'
    chd_cd_path.write_bytes(psp_chd(data, cd=True))

    assert PSPPBP.META.converter is not None
    assert PSPPBP.META.converter.formats == frozenset({
        'sony-playstation-portable-chd',
        'sony-playstation-portable-chd-cd',
        'sony-playstation-portable-cso',
        'sony-playstation-portable-iso',
        'sony-playstation-portable-isz',
        'sony-playstation-portable-npdrm',
        'sony-playstation-portable-zso',
    })

    for index, (fmt, source_path) in enumerate((
        (PSPISO, iso_path),
        (PSPCSO, cso_path),
        (PSPZSO, zso_path),
        (PSPCHD, chd_path),
        (PSPCHDCD, chd_cd_path),
    )):
        source_rom = fmt(source_path)
        target = tmp_path / f'out_{index}.pbp'
        PSPPBP.convert(source_rom, target)
        pbp_rom = PSPPBP(target)
        assert pbp_rom['data'].read() == data
        assert pbp_rom.serial == 'UCUS00001'
        assert pbp_rom.hashes['libretro_crc'] == 'UCUS-00001|serial'

    names = ('kirk_38', 'kirk_39', 'kirk_63', 'amctrl_1cd4', 'amctrl_1ce4', 'amctrl_1cf4')
    keys = tuple(hashlib.sha256(name.encode()).digest()[:16] for name in names)
    settings = dict(zip(names, (key.hex() for key in keys), strict=True))
    npdrm_path = tmp_path / 'encrypted.pbp'
    npdrm_path.write_bytes(_pbp(sfo(), archive=_encrypted_npumd(data, keys, compressed=False)))
    with private_rom_plugin(monkeypatch, 'sony_psp', settings):
        npdrm_rom = PSPNPDRM(npdrm_path)
        out_npdrm = tmp_path / 'from_npdrm.pbp'
        PSPPBP.convert(npdrm_rom, out_npdrm)
        assert PSPPBP(out_npdrm)['data'].read() == data

    bad_rom = PSPISO(iso_path)
    bad_track = CUETrack(bad_rom['data'], start=0, size=100, number=1, track_type=CUETrackType.MODE1_2048)
    monkeypatch.setattr(bad_rom, '_disc_source', DiscSource(
        raw=bad_rom['raw'], files=frozendict({'bad': bad_rom['data']}),
        separate_files=False, tracks=(bad_track,), libretro_source='bad', lbas=(0,),
    ))
    with pytest.raises(InvalidFormat, match='2048-byte sectors'):
        _convert_psp_pbp(bad_rom, tmp_path / 'bad.pbp')


def test_convert_to_ps1_pbp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    track1 = build_track(Disc(files={'SLUS_000.00': exe(), 'SYSTEM.CNF': b'BOOT = cdrom:\\SLUS_000.00;1\n'}))
    audio = b'\x7f' * (2 * RAW_SECTOR)
    cue_path = tmp_path / 'game.cue'
    bin1_path = tmp_path / 'game (Track 01).bin'
    bin2_path = tmp_path / 'game (Track 02).bin'
    bin1_path.write_bytes(track1)
    bin2_path.write_bytes(audio)
    start_lba = len(track1) // RAW_SECTOR
    # Include a 2-sector unstored pregap before track 2 to exercise gap padding.
    gap_lba = start_lba + 2
    cue_path.write_text(
        f'FILE "{bin1_path.name}" BINARY\n'
        '  TRACK 01 MODE2/2352\n'
        '    INDEX 01 00:00:00\n'
        f'FILE "{bin2_path.name}" BINARY\n'
        '  TRACK 02 AUDIO\n'
        '    PREGAP 00:00:02\n'
        '    INDEX 01 00:00:00\n',
    )
    cue_rom = PlayStationCUE(cue_path)
    toc_path = tmp_path / 'game.toc'
    toc_path.write_text(
        'CD_ROM_XA\nTRACK MODE2_RAW\n'
        f'DATAFILE "{bin1_path.name}"\n'
        'TRACK AUDIO\nPREGAP 00:00:02\n'
        f'FILE "{bin2_path.name}" SWAP 0\n',
        encoding='ascii',
    )
    toc_rom = PlayStationTOC(toc_path)

    chd_path = tmp_path / 'game.chd'
    PlayStationCHD.convert(cue_rom, chd_path)
    chd_rom = PlayStationCHD(chd_path)

    iso_path = tmp_path / 'single.iso'
    bin1_single = tmp_path / 'single.bin'
    bin1_single.write_bytes(track1)
    cue_single = tmp_path / 'single.cue'
    cue_single.write_text(f'FILE "{bin1_single.name}" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n')
    PlayStationISO.convert(PlayStationCUE(cue_single), iso_path)
    iso_rom = PlayStationISO(iso_path)

    # Synthesize CCD and MDS descriptors referencing a single-track image.
    ccd_rom = PlayStationCCD(write_ccd(tmp_path, (DescriptorTrack(number=1, mode='MODE2', data=track1, lba=0),), name='ccd_disc'))
    mds_rom = PlayStationMDS(write_mds(tmp_path, (DescriptorTrack(number=1, mode='MODE2', data=track1, lba=0),), name='mds_disc'))

    assert PlayStationPBP.META.converter is not None
    assert PlayStationPBP.META.converter.formats == frozenset({
        'sony-playstation-1-cbin',
        'sony-playstation-1-ccd',
        'sony-playstation-1-chd',
        'sony-playstation-1-cue',
        'sony-playstation-1-ecm',
        'sony-playstation-1-iso',
        'sony-playstation-1-isz',
        'sony-playstation-1-mds',
        'sony-playstation-1-nrg',
        'sony-playstation-1-toc',
    })

    for name, src_rom, expected_track2 in (
        ('cue', cue_rom, audio),
        ('toc', toc_rom, audio),
        ('chd', chd_rom, audio),
        ('iso', iso_rom, None),
        ('ccd', ccd_rom, None),
        ('mds', mds_rom, None),
    ):
        target = tmp_path / f'{name}.pbp'
        PlayStationPBP.convert(src_rom, target)
        pbp_rom = PlayStationPBP(target)
        assert pbp_rom.serial == 'SLUS-00000'
        assert pbp_rom.boot_executable == 'SLUS_000.00'
        assert pbp_rom.hashes['retroachievements_hash'] == src_rom.hashes['retroachievements_hash']
        assert pbp_rom.hashes['libretro_crc'] == 'SLUS-00000|serial'
        if expected_track2 is not None:
            assert pbp_rom['track02'].read() == expected_track2
            assert pbp_rom._conversion_source is not None
            assert pbp_rom._conversion_source.lbas == (0, gap_lba)

    # Exercise MODE2_2336 sector wrapping, partial final block padding, and missing serial.
    raw_2336 = b''.join(track1[i + 16:i + RAW_SECTOR] for i in range(0, len(track1), RAW_SECTOR))
    mem_2336 = tmp_path / 't2336.bin'
    mem_2336.write_bytes(raw_2336)
    with open_file(mem_2336) as opened_2336:
        t2336 = CUETrack(opened_2336.file, start=0, size=len(raw_2336), number=1, track_type=CUETrackType.MODE2_2336)
        monkeypatch.setattr(iso_rom, '_disc_source', DiscSource(
            raw=iso_rom['raw'], files=frozendict({'t': t2336}), separate_files=False,
            tracks=(t2336,), libretro_source='', lbas=(0,),
        ))
        out_2336 = tmp_path / 'out_2336.pbp'
        _convert_ps1_pbp(iso_rom, out_2336)
        assert PlayStationPBP(out_2336).hashes['retroachievements_hash'] == cue_rom.hashes['retroachievements_hash']

    no_serial_track = build_track(Disc(files={'PSX.EXE': exe()}))[:23 * RAW_SECTOR]
    no_serial_bin = tmp_path / 'noserial.bin'
    no_serial_bin.write_bytes(no_serial_track)
    no_serial_cue = tmp_path / 'noserial.cue'
    no_serial_cue.write_text(f'FILE "{no_serial_bin.name}" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n')
    no_serial_rom = PlayStationCUE(no_serial_cue)
    assert no_serial_rom.serial is None
    out_noserial = tmp_path / 'noserial.pbp'
    PlayStationPBP.convert(no_serial_rom, out_noserial)
    assert PlayStationPBP(out_noserial).boot_executable == 'PSX.EXE'

    # Exercise error branches in _convert_ps1_pbp.
    def check_bad(tracks: tuple[CUETrack, ...], lbas: tuple[int, ...], match: str) -> None:
        monkeypatch.setattr(iso_rom, '_disc_source', DiscSource(
            raw=iso_rom['raw'], files=frozendict({'t': iso_rom['data']}), separate_files=False,
            tracks=tracks, libretro_source='', lbas=lbas,
        ))
        with pytest.raises(InvalidFormat, match=match):
            _convert_ps1_pbp(iso_rom, tmp_path / 'err.pbp')

    t_bad_num = CUETrack(iso_rom['data'], start=0, size=2048, number=2, track_type=CUETrackType.MODE2_2048)
    check_bad((t_bad_num,), (0,), 'Track layout')
    t_bad_type = CUETrack(iso_rom['data'], start=0, size=2048, number=1, track_type=CUETrackType.MODE1_2048)
    check_bad((t_bad_type,), (0,), 'Cannot store')
    t_ok = CUETrack(iso_rom['data'], start=0, size=2048, number=1, track_type=CUETrackType.MODE2_2048)
    check_bad((t_ok,), (1,), 'LBA 0')
    t_two = CUETrack(iso_rom['data'], start=0, size=2048, number=2, track_type=CUETrackType.MODE2_2048)
    check_bad((t_ok, t_two), (0, 0), 'Track layout')
    t_huge = CUETrack(iso_rom['data'], start=0, size=450000 * 2048, number=1, track_type=CUETrackType.MODE2_2048)
    check_bad((t_huge,), (0,), 'exceeds')


def _write_ps1_pbp(tmp_path: Path, disc: bytes) -> Path:
    path = tmp_path / 'Synthetic.pbp'
    path.write_bytes(_pbp(sfo((('DISC_ID', 0x0204, b'SLUS00000\0'),)), archive=disc))
    return path


def _toc_entry(index: int, field: int) -> int:
    '''Offset in a PSISOIMG disc of byte `field` of TOC entry `index`: A0, A1, A2, then the tracks.'''
    return 0x800 + index * 10 + field


def _psiso_with(changes: dict[int, bytes]) -> bytes:
    disc = bytearray(_psiso(build_track(Disc(files={'PSX.EXE': exe()})), b'\x7f' * RAW_SECTOR, 0))
    for offset, value in changes.items():
        disc[offset:offset + len(value)] = value
    return bytes(disc)


@pytest.mark.parametrize(('changes', 'message'), [
    pytest.param({_toc_entry(2, 9): b'\x7a'}, 'Invalid BCD in PBP table of contents', id='bcd'),
    pytest.param({_toc_entry(2, 8): b'\x60'}, 'Invalid time in PBP table of contents', id='time'),
    pytest.param({_toc_entry(0, 2): b'\xa3'}, 'Invalid PlayStation PBP table of contents', id='points'),
    pytest.param({0x807: b'\x02'}, 'Invalid PlayStation PBP table of contents', id='first-track'),
    pytest.param({0x811: b'\x00'}, 'PlayStation PBP has no tracks', id='no-tracks'),
    pytest.param({0xbfc: struct.pack('<I', 0x4000)}, 'Invalid PlayStation PBP block table', id='data-start'),
    # Blocks hold 16 raw 2352-byte sectors.
    pytest.param({0x4004: struct.pack('<I', 16 * 2352 + 1)}, 'Invalid PlayStation PBP block extent', id='block-length'),
    pytest.param({_toc_entry(2, 7): _msf(152)}, 'lead-out does not match its block table', id='lead-out'),
    pytest.param({_toc_entry(3, 2): b'\x02'}, 'Invalid PlayStation PBP track number', id='track-number'),
    pytest.param({_toc_entry(4, 3): _msf(140)}, 'Invalid PlayStation PBP track extent', id='pregap'),
])
def test_invalid_playstation_pbp_disc(tmp_path: Path, changes: dict[int, bytes], message: str) -> None:
    '''PSISOIMG discs MUST be rejected unless their TOC and block table are consistent.'''
    path = _write_ps1_pbp(tmp_path, _psiso_with(changes))
    assert PlayStationPBP.file_match(path) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat) as raised:
        PlayStationPBP(path)
    assert message in f'{raised.value} {raised.value.__cause__}'


@pytest.mark.parametrize('corrupt', ('garbage', 'short'))
def test_invalid_playstation_pbp_block(tmp_path: Path, corrupt: str) -> None:
    '''Blocks that do not decode to a whole block as raw or zlib-wrapped DEFLATE data MUST be rejected when read.'''
    disc = bytearray(_psiso(build_track(Disc(files={'PSX.EXE': exe()})), b'\x7f' * RAW_SECTOR, -15))
    start = 0x10_0000
    length, = struct.unpack_from('<I', disc, 0x4004)
    if corrupt == 'garbage':
        block = b'\xff' * length
    else:
        encoder = zlib.compressobj(wbits=-15)
        block = (encoder.compress(b'short') + encoder.flush()).ljust(length, b'\0')
    disc[start:start + length] = block
    rom = PlayStationPBP(_write_ps1_pbp(tmp_path, bytes(disc)))
    with pytest.raises(ValueError, match='Invalid compressed PlayStation PBP block'):
        rom['data'].read()


@pytest.mark.parametrize(('starts', 'message'), [
    pytest.param((0x200,), 'Invalid or encrypted PlayStation PBP disc table', id='inside-header'),
    pytest.param((0x8000, 0), 'Invalid or encrypted PlayStation PBP disc table', id='gap'),
    pytest.param((), 'Invalid or encrypted PlayStation PBP disc table', id='empty'),
    pytest.param((0x9000, 0x8000), 'Invalid PlayStation PBP disc order', id='order'),
])
def test_invalid_playstation_pbp_disc_table(tmp_path: Path, starts: tuple[int, ...], message: str) -> None:
    disc = _psiso(build_track(Disc(files={'PSX.EXE': exe()})), b'\x7f' * RAW_SECTOR, 0)
    header = bytearray(0x8000)
    header[:16] = b'PSTITLEIMG000000'
    entries = (0x8000, 0, 0x8000) if starts == (0x8000, 0) else starts
    struct.pack_into(f'<{len(entries)}I', header, 0x200, *entries)
    path = _write_ps1_pbp(tmp_path, bytes(header) + disc + disc)
    with pytest.raises(InvalidFormat) as raised:
        PlayStationPBP(path)
    assert message in f'{raised.value} {raised.value.__cause__}'


def test_convert_to_ps1_pbp_whole_blocks(write_disc: DiscWriter, tmp_path: Path) -> None:
    '''A disc filling a whole number of 16-sector blocks MUST NOT gain a padding block.'''
    track = build_track(Disc(files={'PSX.EXE': exe()}))
    audio = b'\x7f' * (32 * RAW_SECTOR - len(track))
    rom = PlayStationCUE(write_disc(Disc(files={'PSX.EXE': exe()}, audio=(audio,))))
    output = tmp_path / 'converted.pbp'
    PlayStationPBP.convert(rom, output)
    converted = PlayStationPBP(output)
    assert converted['data'].read() == track + audio


def test_npumd_invalid_table_and_extents(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = image()
    # Invalid block table offset (too small: < 0x100)
    bad_tbl = bytearray(_npumd(data))
    struct.pack_into('<I', bad_tbl, 0x6c, 0x80)
    p1 = tmp_path / 'bad_tbl.pbp'
    p1.write_bytes(_pbp(sfo(), archive=bytes(bad_tbl)))
    with pytest.raises(InvalidFormat, match='Invalid NPUMDIMG block table offset'):
        PSPPBP(p1)

    # Invalid block extent (offset inside table)
    bad_ext = bytearray(_npumd(data))
    # First block entry starts at 0x100; offset word is at 0x100 + 16, XORed with mac2^mac3 = 12
    struct.pack_into('<I', bad_ext, 0x110, 0x10 ^ 12)
    p2 = tmp_path / 'bad_ext.pbp'
    p2.write_bytes(_pbp(sfo(), archive=bytes(bad_ext)))
    with pytest.raises(InvalidFormat, match='Invalid NPUMDIMG block extent'):
        PSPPBP(p2)

    # Unaligned encrypted NPUMDIMG block
    names = ('kirk_38', 'kirk_39', 'kirk_63', 'amctrl_1cd4', 'amctrl_1ce4', 'amctrl_1cf4')
    keys = tuple(hashlib.sha256(name.encode()).digest()[:16] for name in names)
    settings = dict(zip(names, (key.hex() for key in keys), strict=True))
    enc = bytearray(_encrypted_npumd(data, keys, compressed=False))
    # First block entry is encrypted (flags=0); change its length to 15 (unaligned) XORed with mac1^mac2 = 6
    struct.pack_into('<I', enc, 0x114, 15 ^ 6)
    p3 = tmp_path / 'unaligned_enc.pbp'
    p3.write_bytes(_pbp(sfo(), archive=bytes(enc)))
    with private_rom_plugin(monkeypatch, 'sony_psp') as manager:
        manager.reload_plugin('frit.core.formats', 'sony_psp', settings)
        with pytest.raises(InvalidFormat, match='Unaligned encrypted NPUMDIMG block'):
            PSPNPDRM(p3)


def test_psp_eboot_pbp_edge_cases(tmp_path: Path) -> None:
    # Archive starts with disc/encrypted magic
    p1 = tmp_path / 'disc_archive.pbp'
    p1.write_bytes(_pbp(build_sfo({'CATEGORY': 'MG'}), executable=b'\x7fELF' + b'\0' * 16, archive=b'NPUMDIMG' + b'\0' * 16))
    assert PSPEbootPBP.file_match(p1) is FormatMatch.BAD_STRUCTURE

    # PARAM.SFO CATEGORY != 'MG'
    p2 = tmp_path / 'wrong_cat.pbp'
    p2.write_bytes(_pbp(build_sfo({'CATEGORY': 'UG'}), executable=b'\x7fELF' + b'\0' * 16))
    assert PSPEbootPBP.file_match(p2) is FormatMatch.BAD_STRUCTURE
