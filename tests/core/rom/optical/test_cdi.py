# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''DiscJuggler fixtures based on the psx-spx track tables and CDIrip's legacy layout.'''

from io import BytesIO
from struct import pack
from typing import TYPE_CHECKING

import pytest

from tests.disc_descriptors import CDI_MARK, CDI_V35, CDITrack, cdi_image
lazy from frit.core.formats.atari import AtariJaguarCDCDI, AtariJaguarCDCHD, AtariJaguarCDCUE
lazy from frit.core.formats.sega import MILCDCDI, MILCDCHD, MILCDCUE, MILCDISO, DreamcastCDI, DreamcastCHD, DreamcastCUE, DreamcastGDI
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.optical.cdi import read_cdi
lazy from frit.core.rom.optical.chd.file import METADATA_CD_SESSION, CHDFile
lazy from frit.core.rom.optical.convert import track_stream
lazy from frit.core.types.format import FormatMatch, InvalidFormat

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from frit.core.rom.base import ROMPart

_BOOT: Final = b'SEGA SEGAKATANA '.ljust(2048, b'\0')


def _legacy(version: int, *, extension: bool) -> bytes:
    # https://github.com/flyinghead/flycast/blob/master/core/deps/chdpsr/cdipsr.cpp
    sector = b'a' * 2352
    prelude = pack('<I', 1) + bytes(8) if extension else bytes(4)
    header = pack('<HH', 1, 1) + prelude + CDI_MARK * 2 + bytes(4)
    header += b'\x01x' + bytes(19)
    header += pack('<I', 0x8000_0000) + bytes(8) if extension else bytes(4)
    header += pack('<HII', 2, 0, 1) + bytes(6) + pack('<I', 0) + bytes(12)
    header += pack('<II', 0, 1) + bytes(16) + pack('<I', 2) + bytes(29)
    if version != 0x8000_0004:
        header += bytes(5) + (b'\xff' * 4 + bytes(78) if extension else bytes(4))
    header += bytes(12 if version == 0x8000_0004 else 13)
    offset = len(header) + 8 if version == CDI_V35 else len(sector)
    return sector + header + pack('<II', version, offset)


@pytest.mark.parametrize(('version', 'extension'), ((0x8000_0004, False), (0x8000_0005, True), (CDI_V35, False)))
def test_cdi_legacy(version: int, extension: bool) -> None:
    source = BytesIO(_legacy(version, extension=extension))
    source.seek(23)
    tracks, lbas, sessions = read_cdi(source, name='disc.cdi')
    assert lbas == (0,)
    assert sessions == (1,)
    assert source.tell() == 23
    assert tracks[0].read() == b'a' * 2352


@pytest.mark.parametrize(('read_mode', 'sub_size'), ((2, 0), (3, 16), (4, 96)))
def test_cdi_sectors_and_indexes(read_mode: int, sub_size: int) -> None:
    sector = b'a' * 2352
    subcode = b's' * sub_size
    packet = sector + subcode
    image = cdi_image((
        (CDITrack(data=packet * 151, address=0, read_mode=read_mode, pregap=150),),
        (CDITrack(data=packet * 4, address=312, read_mode=read_mode, pregap=1, extra_index=True, text=b'x'),),
    ))
    tracks, lbas, sessions = read_cdi(BytesIO(image), name='disc.cdi')
    assert lbas == (0, 163)
    assert sessions == (1, 2)
    assert tracks[0].stored_pregap == 0
    assert tracks[1].stored_pregap == 1
    assert tracks[1].indexes == (1,)
    assert tracks[1].read() == sector * 3
    assert track_stream(tracks[1]).read() == sector * 4
    if sub_size == 96:
        assert tracks[1].packed_data is not None
        assert tracks[1].packed_data.read() == packet * 4


@pytest.mark.parametrize(('source', 'message'), (
    (b'CDI', 'Truncated CDI footer'),
    (bytes(8), 'Invalid CDI footer version'),
    (pack('<II', CDI_V35, 1), 'Invalid CDI descriptor location'),
    (b'a' + bytes(20) + pack('<II', CDI_V35, 28), 'Invalid CDI session count'),
    (b'a' + b'\x01' + pack('<II', CDI_V35, 9), 'Truncated CDI descriptor'),
    (b'a' + b'\x01' + bytes(15) + pack('<II', CDI_V35, 24), 'CDI descriptor contains no tracks'),
))
def test_cdi_bad_footer(source: bytes, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        read_cdi(BytesIO(source), name='bad.cdi')


@pytest.mark.parametrize(('track', 'message'), (
    (CDITrack(data=b'a' * 2352, address=151, mode=3), 'Unsupported CDI track mode'),
    (CDITrack(data=b'a' * 2352, address=149, pregap=0), 'outside the image or overlaps'),
    (CDITrack(data=b'a' * 2352 * 2, address=150, pregap=1), 'pregap overlaps'),
    (CDITrack(data=b'a' * 2352, address=152, extra_index=True), 'index lengths do not match'),
))
def test_cdi_bad_track(track: CDITrack, message: str) -> None:
    source = cdi_image(((CDITrack(data=b'a' * 2352, address=150), track),))
    with pytest.raises(ValueError, match=message):
        read_cdi(BytesIO(source), name='bad.cdi')


@pytest.mark.parametrize(('offset', 'value', 'message'), (
    (2, b'\x64', 'Too many CDI tracks'),
    (0x10, b'\0', 'Invalid CDI track signature'),
    (0x10 + 0x2e + len(b'embedded-file.cdi'), b'\x38', 'CDI track does not describe a CD'),
    (0x10 + 0x30 + len(b'embedded-file.cdi'), b'\0', 'Invalid CDI track index count'),
    (0x10 + 0x3a + len(b'embedded-file.cdi'), b'\xff' * 4, 'Invalid CDI track CD-Text count'),
))
def test_cdi_invalid_descriptor_fields(offset: int, value: bytes, message: str) -> None:
    sector = b'a' * 2352
    image = bytearray(cdi_image(((CDITrack(data=sector, address=150),),)))
    start = len(sector) + offset
    image[start:start + len(value)] = value
    with pytest.raises(ValueError, match=message):
        read_cdi(BytesIO(image), name='bad.cdi')


def test_cdi_truncated_legacy_section() -> None:
    image = bytearray(_legacy(0x8000_0004, extension=False))
    image[2352 + 8] = 0xff
    with pytest.raises(ValueError, match='Invalid CDI track signature'):
        read_cdi(BytesIO(image), name='bad.cdi')


def _read_part(part: ROMPart) -> bytes:
    part.seek(0)
    return part.read()


def test_dreamcast_gd_cdi(tmp_path: Path) -> None:
    path = tmp_path / 'gd.cdi'
    path.write_bytes(cdi_image((
        (CDITrack(data=b'a' * 2048, address=150, mode=1, read_mode=0), CDITrack(data=b'b' * 2352, address=151)),
        (CDITrack(data=bytes(2048) + _BOOT, address=45149, mode=1, read_mode=0, pregap=1),),
    )))
    assert FORMAT_REGISTRY.detect_format(path) == [(DreamcastCDI, FormatMatch.FULL_MATCH)]
    rom = DreamcastCDI(path)
    assert rom['raw'].read() == path.read_bytes()
    assert _read_part(rom['track03']) == _BOOT
    for target in (DreamcastGDI, DreamcastCUE, DreamcastCHD):
        extension, = target.META.file_extensions
        output = tmp_path / f'{extension[1:]}-copy{extension}'
        assert target.convert(rom, output) is None
        converted = target(output)
        assert converted._conversion_source is not None
        assert converted._conversion_source.lbas == (0, 1, 45000)
        assert _read_part(converted['track03']) == _BOOT


@pytest.mark.parametrize('first_mode', (0, 1))
def test_dreamcast_mil_cd_cdi(tmp_path: Path, first_mode: int) -> None:
    path = tmp_path / 'mil.cdi'
    boot = bytes(8) + _BOOT + bytes(280)
    path.write_bytes(cdi_image((
        (CDITrack(data=b'a' * 2352, address=150, mode=first_mode),),
        (CDITrack(data=b'p' * 2336 + boot, address=11401, mode=2, read_mode=1, pregap=1),),
    )))
    assert FORMAT_REGISTRY.detect_format(path) == [(MILCDCDI, FormatMatch.FULL_MATCH)]
    rom = MILCDCDI(path)
    assert _read_part(rom['track02']) == boot
    for target in (MILCDCUE, MILCDCHD):
        extension, = target.META.file_extensions
        output = tmp_path / f'{extension[1:]}-copy{extension}'
        assert target.convert(rom, output) is None
        converted = target(output)
        assert converted._conversion_source is not None
        assert converted._conversion_source.lbas == (0, 11252)
        assert _read_part(converted['track02']) == boot
        assert track_stream(converted._conversion_source.tracks[1]).read() == b'p' * 2336 + boot
    iso = tmp_path / 'converted.iso'
    with pytest.raises(InvalidFormat, match='requires one data track'):
        MILCDISO.convert(rom, iso)
    assert not iso.exists()
    path.write_bytes(cdi_image(((CDITrack(data=bytes(2048) + _BOOT, address=149, mode=1, read_mode=0, pregap=1),),)))
    assert MILCDISO.convert(MILCDCDI(path), iso) is None
    assert iso.read_bytes() == _BOOT


def test_jaguar_cd_cdi(tmp_path: Path) -> None:
    # Jaguar game data can be word-swapped in the audio-type sectors.
    header = b'TARA IPARPVODED TA AEHDARE'.ljust(2352, b'\0')
    pregap = b'p' * 2352
    path = tmp_path / 'jaguar.cdi'
    path.write_bytes(cdi_image((
        (CDITrack(data=b'a' * 2352, address=150),),
        (CDITrack(data=pregap + header, address=11551, pregap=1),),
    )))
    assert FORMAT_REGISTRY.detect_format(path) == [(AtariJaguarCDCDI, FormatMatch.FULL_MATCH)]
    rom = AtariJaguarCDCDI(path)
    assert _read_part(rom['data']) == header
    cue = tmp_path / 'converted.cue'
    chd = tmp_path / 'converted.chd'
    assert AtariJaguarCDCUE.convert(rom, cue) is None
    assert AtariJaguarCDCHD.convert(rom, chd) is None
    assert [line for line in cue.read_text().splitlines() if line.startswith('REM SESSION ')] == ['REM SESSION 01', 'REM SESSION 02']
    with chd.open('rb') as stream:
        assert [entry.data for entry in CHDFile(stream).find_metadata(METADATA_CD_SESSION)] == [b'SESSION:1\0', b'SESSION:2\0']
    for converted in (AtariJaguarCDCUE(cue), AtariJaguarCDCHD(chd)):
        assert converted._conversion_source.lbas == (0, 11402)
        assert _read_part(converted['data']) == header
        assert track_stream(converted._conversion_source.tracks[1]).read() == pregap + header


def test_cdi_truncated_footer_read() -> None:
    '''A stream that reports >= 8 bytes on seek but returns fewer bytes on read MUST raise ValueError.'''
    class _ShortFooterStream(BytesIO):
        __slots__ = ()

        def read(self: BytesIO, size: int | None = -1, /) -> bytes:
            return b''

    with pytest.raises(ValueError, match='Truncated CDI footer'):
        read_cdi(_ShortFooterStream(bytes(16)), name='short.cdi')
