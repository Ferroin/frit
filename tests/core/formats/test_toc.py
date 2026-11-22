# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for cdrdao TOC detection and registered conversions.'''

from typing import TYPE_CHECKING
lazy from zipfile import ZipFile

import pytest

lazy from frit.core.file import open_file
lazy from frit.core.formats.fallback.disc import GenericCHD, GenericISO9660, GenericTOC
lazy from frit.core.formats.media import CDGCHD, CDGCUE, CDGTOC, AudioCDCHD, AudioCDCUE, AudioCDTOC
lazy from frit.core.formats.sega.dreamcast import DreamcastCHD, DreamcastCUE, DreamcastGDI, DreamcastTOC
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.optical.base import load_toc
lazy from frit.core.rom.optical.chd.cd import CHDCD
lazy from frit.core.rom.optical.chd.content import open_chd
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.core.formats.media._builder import build_iso9660

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def test_toc_registry_and_conversion_targets() -> None:
    formats = FORMAT_REGISTRY.formats
    cues = {identifier for identifier, fmt in formats.items() if '.cue' in fmt.META.file_extensions}
    tocs = {identifier for identifier, fmt in formats.items() if '.toc' in fmt.META.file_extensions}
    assert tocs == {cue.removesuffix('-cue') + '-toc' for cue in cues}
    compounds = tuple(FORMAT_REGISTRY.compound.values())
    destinations = {
        identifier: fmt.META.converter.formats
        for identifier, fmt in formats.items() if fmt.META.converter
    }
    for cue in cues:
        toc = cue.removesuffix('-cue') + '-toc'
        assert formats[toc].META.multi_file
        assert formats[toc].META.platform == formats[cue].META.platform
        assert not formats[toc].META.converter
        for compound in compounds:
            assert (formats[cue] in compound.formats) == (formats[toc] in compound.formats)
        assert {identifier for identifier, sources in destinations.items() if toc in sources} == {
            cue, *(identifier for identifier, sources in destinations.items() if cue in sources),
        }


def test_toc_in_archive(tmp_path: Path) -> None:
    path = tmp_path / 'disc.zip'
    data = b'\x01\x02\x03\x04' * 588
    descriptor = b'CD_DA\nTRACK AUDIO\nFILE "disc.raw" SWAP 0\n'
    with ZipFile(path, 'w') as archive:
        archive.writestr('nested/disc.toc', descriptor)
        archive.writestr('nested/disc.raw', data)
    toc = path / 'nested/disc.toc'
    assert AudioCDTOC._match_format(toc) is FormatMatch.FULL_MATCH
    rom = AudioCDTOC(toc)
    assert tuple(view.name for view in rom.match_views) == ('disc.toc', 'disc.raw')
    assert rom['raw'].read() == descriptor
    assert rom['file01'].read() == rom['track01'].read() == data
    output = tmp_path / 'result.cue'
    AudioCDCUE.convert(rom, output)
    assert AudioCDCUE(output)['track01'].read() == data
    chd = tmp_path / 'result.chd'
    AudioCDCHD.convert(rom, chd)
    assert AudioCDCHD(chd)['track01'].read() == data


def test_generic_toc_conversion(tmp_path: Path) -> None:
    data = build_iso9660({'FILE.TXT': b'TOC conversion'})
    (tmp_path / 'data.bin').write_bytes(b'prefix' + data)
    desc = tmp_path / 'source.toc'
    desc.write_text('CD_ROM\nTRACK MODE1\nDATAFILE "data.bin" #6\n', encoding='ascii')
    assert GenericTOC._match_format(desc) is FormatMatch.FULL_MATCH
    rom = GenericTOC(desc)
    iso = tmp_path / 'result.iso'
    GenericISO9660.convert(rom, iso)
    assert iso.read_bytes() == data
    chd = tmp_path / 'result.chd'
    GenericCHD.convert(rom, chd)
    assert GenericCHD(chd)['data'].read() == data
    desc.write_text('CD_ROM\nTRACK MODE1\nDATAFILE "missing.bin"', encoding='ascii')
    assert GenericTOC._match_format(desc) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat, match='missing.bin'):
        GenericTOC(desc)


@pytest.mark.parametrize('subcode', ('RW', 'RW_RAW'))
def test_cdg_toc_conversion(tmp_path: Path, subcode: str) -> None:
    toc = tmp_path / 'graphics.toc'
    toc.write_text(f'CD_DA\nTRACK AUDIO {subcode}\nDATAFILE "audio.bin"', encoding='ascii')
    graphics = b'\x09' + bytes(23)
    original = b'\x02\x01' * 1176 + graphics * 4
    normalized = b'\x01\x02' * 1176 + graphics * 4
    (tmp_path / 'audio.bin').write_bytes(original)
    rom = CDGTOC(toc)
    rom['track01'].seek(0)
    assert rom['track01'].read() == normalized
    rom['track01'].seek(2353)
    assert rom['track01'].read(95) == normalized[2353:]
    cue = tmp_path / 'result.cue'
    CDGCUE.convert(rom, cue)
    cue_track = CDGCUE(cue)['track01']
    cue_track.seek(0)
    assert cue_track.read() == normalized
    chd = tmp_path / 'result.chd'
    CDGCHD.convert(rom, chd)
    chd_track = CDGCHD(chd)['track01']
    chd_track.seek(0)
    assert chd_track.read() == normalized[:2352]


def test_data_subchannels_to_chd(tmp_path: Path) -> None:
    descriptor = tmp_path / 'source.toc'
    descriptor.write_text('CD_ROM\nTRACK MODE1 RW_RAW\nDATAFILE "tracks.bin"\nSTART 00:00:01', encoding='ascii')
    first, second = b'1' * 2048, b'2' * 2048
    first_sub, second_sub = bytes(range(96)), bytes(range(96, 192))
    (tmp_path / 'tracks.bin').write_bytes(first + first_sub + second + second_sub)
    rom = GenericTOC(descriptor)
    rom['track01'].seek(0)
    assert rom['track01'].read() == second
    output = tmp_path / 'result.chd'
    GenericCHD.convert(rom, output)
    with output.open('rb') as file:
        image = open_chd(file)
        assert isinstance(image, CHDCD)
        assert image.track_info[0].subcode == 'RW_RAW'
        assert image.lbas == (1,)
        assert image.tracks[0].read() == second
        assert image.subcodes[1].read() == first_sub + second_sub


def test_dreamcast_toc_conversion(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    source = DreamcastCHD(get_test_data('dreamcast-synthetic.chd'))
    # Use the same track data with cdrdao's explicit offsets and a high-density marker.
    DreamcastCUE.convert(source, tmp_path / 'input.cue')
    cue = tmp_path / 'input.cue'
    toc = tmp_path / 'input.toc'
    lines = ['CD_ROM']
    for line in cue.read_text().splitlines():
        words = line.split()
        if words[:2] == ['REM', 'HIGH-DENSITY']:
            lines.append('// HIGH-DENSITY AREA')
        elif words[0] == 'FILE':
            filename = line.split('"')[1]
        elif words[0] == 'TRACK':
            mode = words[-1]
            lines.append('TRACK ' + {'MODE1/2048': 'MODE1', 'MODE1/2352': 'MODE1_RAW', 'AUDIO': 'AUDIO'}[mode])
            lines.append(f'FILE "{filename}" SWAP 0' if mode == 'AUDIO' else f'DATAFILE "{filename}"')
    toc.write_text('\n'.join(lines), encoding='ascii')
    rom = DreamcastTOC(toc)
    with open_file(toc) as opened:
        assert 45000 in load_toc(opened).lbas
    output = tmp_path / 'result.gdi'
    DreamcastGDI.convert(rom, output)
    assert DreamcastGDI(output).serial == source.serial
