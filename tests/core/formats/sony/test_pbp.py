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

from frit.core.formats.sony import PLAYSTATION_PORTABLE, PSPNPDRM, PSPPBP, PlayStationCUE, PlayStationPBP, PSPEbootPBP
lazy from frit.core._psp_plugin import PSPPlugin
lazy from frit.core.file import open_file
lazy from frit.core.formats import FRIT_PLUGINS
lazy from frit.core.formats.sony._lzrc import decompress_lzrc
lazy from frit.core.plugin import PluginKind, PluginManager
lazy from frit.core.registry import FORMAT_REGISTRY, ROMAutodetectionRegistry
lazy from frit.core.types.format import FormatMatch, InvalidFormat

lazy from .conftest import RAW_SECTOR, Disc, build_track, exe
lazy from .psp_builder import image, sfo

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

    manager = PluginManager()
    registry = ROMAutodetectionRegistry(plugin_kind=PluginKind.ROM, plugin_manager=manager)
    monkeypatch.setattr(PSPPlugin, 'REGISTRY', lambda: registry)
    monkeypatch.setattr(PSPNPDRM, '_keys', None)
    module = 'frit.core.formats'
    plugin = 'sony_psp'
    manager.load_plugin_module(module, exclude=tuple(pid for pid in FRIT_PLUGINS if pid != plugin))
    try:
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
    finally:
        manager.shutdown()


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
