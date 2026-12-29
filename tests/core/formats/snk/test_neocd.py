# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for NeoGeoCD disc identification in CUE and CHD images.'''

from typing import TYPE_CHECKING
lazy import hashlib
lazy import struct

import pytest

lazy from frit.core.formats.snk.neocd import NeoGeoCDCCD, NeoGeoCDCHD, NeoGeoCDCUE, NeoGeoCDMDS, NeoGeoCDNRG, NeoGeoCDTOC
lazy from frit.core.rom.base import ROMFSFile, ROMFSImage
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.core.formats.sony.conftest import Disc, build_track
lazy from tests.core.rom.optical.chd.builder import build_v5_uncompressed, cht2
lazy from tests.disc_descriptors import check_descriptor_formats
lazy from tests.pregap_images import check_chd_pregap, check_cue_pregap
lazy from tests.upstream_ids import check_libretro_id, retroarch_chd_crc, retroarch_cue_crc

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize('suffix', ('cue', 'chd'))
@pytest.mark.parametrize('bootable', (True, False))
def test_disc(tmp_path: Path, suffix: str, bootable: bool) -> None:
    program = b'example program'
    name = 'IPL.TXT' if bootable else 'OTHER.TXT'
    raw = build_track(Disc(files={name: b'GAME.PRG,0,0\r\n', 'GAME.PRG': program}, mode=1, license=False))
    sectors = [raw[offset + 16:offset + 2064] for offset in range(0, len(raw), 2352)]
    expected = hashlib.md5(program, usedforsecurity=False).hexdigest()
    path = tmp_path / f'disc.{suffix}'
    if suffix == 'cue':
        (tmp_path / 'disc.bin').write_bytes(b''.join(sectors))
        path.write_text('FILE "disc.bin" BINARY\n  TRACK 01 MODE1/2048\n    INDEX 01 00:00:00\n')
        fmt: type[NeoGeoCDCUE | NeoGeoCDCHD] = NeoGeoCDCUE
    else:
        frames = len(sectors)
        data = b''.join(sector.ljust(2448, b'\0') for sector in sectors) + bytes(-frames % 4 * 2448)
        chd = bytearray(build_v5_uncompressed(hunk_bytes=len(data), blocks=(1,), data=data, metadata=(cht2(1, 'MODE1', frames),)))
        struct.pack_into('>I', chd, 0x3c, 2448)
        path.write_bytes(chd)
        fmt = NeoGeoCDCHD

    if bootable:
        assert fmt.file_match(path) is FormatMatch.FULL_MATCH
        rom = fmt(path)
        fs = rom['fs0']
        assert isinstance(fs, ROMFSImage)
        entry = fs.children['GAME.PRG']
        assert isinstance(entry, ROMFSFile)
        assert entry.read() == program
        assert rom.disc_regions == {'whole_disc': (rom['track01'],)}
        assert rom.hashes['retroachievements_hash'] == expected
        # RetroArch detects no serial number on Neo Geo CD discs, and identifies them by the CRC32 of their data track.
        check_libretro_id(rom, retroarch_cue_crc(path) if suffix == 'cue' else retroarch_chd_crc([('MODE1', b''.join(sectors))]))
    else:
        assert fmt.file_match(path) is FormatMatch.BAD_STRUCTURE
        with pytest.raises(InvalidFormat):
            fmt(path)


def test_ccd_mds_nrg(tmp_path: Path) -> None:
    '''CloneCD, MDS/MDF, and NRG images describe the same disc as the BIN/CUE image, with the same RetroAchievements hash.'''
    raw = build_track(Disc(files={'IPL.TXT': b'GAME.PRG,0,0\r\n', 'GAME.PRG': b'example program'}, mode=1, license=False))
    (tmp_path / 'disc.bin').write_bytes(raw)
    cue = tmp_path / 'disc.cue'
    cue.write_text('FILE "disc.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n')
    check_descriptor_formats(cue, NeoGeoCDCUE, NeoGeoCDCCD, NeoGeoCDMDS, ra_hash=True, nrg_format=NeoGeoCDNRG, toc_format=NeoGeoCDTOC)


def test_pregap_crc(tmp_path: Path) -> None:
    '''RetroArch includes the pregap of the data track in the CRC32 if the image stores it, and zero bytes for others in CHD images.'''
    raw = build_track(Disc(files={'IPL.TXT': b'GAME.PRG,0,0\r\n', 'GAME.PRG': b'example program'}, mode=1, license=False))
    check_cue_pregap(NeoGeoCDCUE, tmp_path, 'MODE1/2352', raw)
    check_chd_pregap(NeoGeoCDCHD, tmp_path, 'MODE1_RAW', raw)
