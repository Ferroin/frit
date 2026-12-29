# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for PCFX disc identification in CUE and CHD images.'''

from typing import TYPE_CHECKING
lazy import hashlib
lazy import struct

import pytest

lazy from frit.core.formats.nec.pcfx import PCFXCCD, PCFXCHD, PCFXCUE, PCFXMDS, PCFXNRG, PCFXTOC
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.core.rom.optical.chd.builder import build_v5_uncompressed, cht2
lazy from tests.disc_descriptors import check_descriptor_formats
lazy from tests.pregap_images import check_chd_pregap, check_cue_pregap
lazy from tests.upstream_ids import check_libretro_id, retroarch_chd_crc, retroarch_cue_crc

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize('suffix', ('cue', 'chd'))
@pytest.mark.parametrize('bootable', (True, False))
def test_disc(tmp_path: Path, suffix: str, bootable: bool) -> None:
    signature = b'PC-FX:Hu_CD-ROM' if bootable else b'other data'
    program = b'example program'.ljust(2048, b'\0')
    header = bytes(32) + struct.pack('<II', 2, 1) + bytes(88)
    sectors = [signature.ljust(2048, b'\0'), header.ljust(2048, b'\0'), program]
    expected = hashlib.md5(header + program, usedforsecurity=False).hexdigest()
    path = tmp_path / f'disc.{suffix}'
    if suffix == 'cue':
        (tmp_path / 'disc.bin').write_bytes(b''.join(sectors))
        path.write_text('FILE "disc.bin" BINARY\n  TRACK 01 MODE1/2048\n    INDEX 01 00:00:00\n')
        fmt: type[PCFXCUE | PCFXCHD] = PCFXCUE
    else:
        frames = len(sectors)
        data = b''.join(sector.ljust(2448, b'\0') for sector in sectors) + bytes(-frames % 4 * 2448)
        chd = bytearray(build_v5_uncompressed(hunk_bytes=len(data), blocks=(1,), data=data, metadata=(cht2(1, 'MODE1', frames),)))
        struct.pack_into('>I', chd, 0x3c, 2448)
        path.write_bytes(chd)
        fmt = PCFXCHD

    if bootable:
        assert fmt.file_match(path) is FormatMatch.FULL_MATCH
        rom = fmt(path)
        assert rom.disc_regions == {'whole_disc': (rom['track01'],)}
        assert rom.hashes['retroachievements_hash'] == expected
        # RetroArch detects no serial number on PC-FX discs, and identifies them by the CRC32 of their data track.
        check_libretro_id(rom, retroarch_cue_crc(path) if suffix == 'cue' else retroarch_chd_crc([('MODE1', b''.join(sectors))]))
    else:
        assert fmt.file_match(path) is FormatMatch.BAD_STRUCTURE
        with pytest.raises(InvalidFormat):
            fmt(path)


def _raw_cue(tmp_path: Path, sectors: list[bytes]) -> Path:
    '''Write sectors of 2048 bytes as a raw Mode 1 BIN/CUE image (ECMA-130 section 14).'''
    raw = b''
    for lba, sector in enumerate(sectors):
        minutes, rest = divmod(lba + 150, 75 * 60)
        msf = bytes(int(f'{value:02}', 16) for value in (minutes, *divmod(rest, 75)))
        raw += b'\x00' + b'\xff' * 10 + b'\x00' + msf + b'\x01' + sector + bytes(288)
    (tmp_path / 'raw.bin').write_bytes(raw)
    path = tmp_path / 'raw.cue'
    path.write_text('FILE "raw.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n')
    return path


def test_ccd_mds_nrg(tmp_path: Path) -> None:
    '''CloneCD, MDS/MDF, and NRG images describe the same disc as the BIN/CUE image, with the same RetroAchievements hash.'''
    header = bytes(32) + struct.pack('<II', 2, 1) + bytes(88)
    sectors = [b'PC-FX:Hu_CD-ROM'.ljust(2048, b'\0'), header.ljust(2048, b'\0'), b'example program'.ljust(2048, b'\0')]
    check_descriptor_formats(_raw_cue(tmp_path, sectors), PCFXCUE, PCFXCCD, PCFXMDS, ra_hash=True, nrg_format=PCFXNRG, toc_format=PCFXTOC)


def test_pregap_crc(tmp_path: Path) -> None:
    '''RetroArch includes the pregap of the data track in the CRC32 if the image stores it, and zero bytes for others in CHD images.'''
    header = bytes(32) + struct.pack('<II', 2, 1) + bytes(88)
    sectors = [b'PC-FX:Hu_CD-ROM'.ljust(2048, b'\0'), header.ljust(2048, b'\0'), b'example program'.ljust(2048, b'\0')]
    check_cue_pregap(PCFXCUE, tmp_path, 'MODE1/2048', b''.join(sectors), audio_first=True)
    check_chd_pregap(PCFXCHD, tmp_path, 'MODE1', b''.join(sectors), audio_first=True)
