# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Nero fixtures based on the NRG track tables in psx-spx and libMirage.'''

from io import BytesIO
from struct import pack
from typing import TYPE_CHECKING
lazy from zipfile import ZipFile

import pytest

lazy from frit.core.formats.fallback.disc import GenericCHD, GenericCUE, GenericISO9660, GenericNRG
lazy from frit.core.formats.media import (
    CDEGCHD,
    CDEGCUE,
    CDEGNRG,
    CDGCHD,
    CDGCUE,
    CDGNRG,
    AudioCDNRG,
    DVDVideoCHD,
    DVDVideoCUE,
    DVDVideoISO,
    DVDVideoNRG,
)
lazy from frit.core.formats.sony import PlayStation2CHD, PlayStation2CHDCD, PlayStation2CUE, PlayStation2ISO, PlayStation2NRG
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.optical.base import OpticalMedia
lazy from frit.core.rom.optical.chd.content import open_chd
lazy from frit.core.rom.optical.cue import CUETrackType
lazy from frit.core.rom.optical.nrg import read_nrg
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.core.formats.media._builder import build_iso9660
lazy from tests.helpers import make_sparse, require_sparse_files

if TYPE_CHECKING:
    from pathlib import Path

    from frit.core.rom.optical.nrg import NRGImage


def _chunk(tag: bytes, data: bytes = b'') -> bytes:
    return tag + pack('>I', len(data)) + data


def _image(data: bytes, chunks: bytes, *, old: bool = False) -> bytes:
    footer = pack('>4sI', b'NERO', len(data)) if old else pack('>4sQ', b'NER5', len(data))
    return data + chunks + _chunk(b'END!') + footer


def _read(data: bytes, *, cd_limit: int = 847_000_000) -> NRGImage:
    stream = BytesIO(data)
    stream.seek(3)
    result = read_nrg(stream, name='disc.nrg', cd_limit=cd_limit, dvd_limit=8_511_160_320)
    assert stream.tell() == 3
    return result


def _tao(data: bytes, *, mode: int = 0, medium: int | None = None) -> bytes:
    metadata = _chunk(b'ETN2', pack('>QQIIII', 0, len(data), mode, 0, 0, 0))
    if medium is not None:
        metadata += _chunk(b'MTYP', pack('>I', medium))
    return _image(data, metadata)


@pytest.mark.parametrize('old', (False, True))
def test_nrg_dao(old: bool) -> None:
    '''DAO variants preserve stored pregaps, track indexes, mixed sector sizes, and session boundaries.'''
    mode1 = b'a' * 2048
    audio = b'b' * 2352
    data = mode1 * 152 + audio * 3
    second = 152 * len(mode1)
    header = pack('>I16xBB', 0, 1, 2)
    record = '>12xHBBHIII' if old else '>12xHBBHQQQ'
    dao = header + pack(record, 2048, 0, 0, 1, 0, 150 * 2048, second)
    dao += pack(record, 2352, 7, 0, 1, second, second + 2352, len(data))

    if old:
        addresses = (bytes.fromhex(address) for address in ('00000000', '00000200', '00000400', '00000401', '00000402'))
    else:
        addresses = (pack('>i', lba) for lba in (-150, 0, 150, 151, 152))
    points = ((0x41, 1, 0, 0), (0x41, 1, 1, 0), (0x01, 2, 0, 0), (0x01, 2, 1, 0), (0x01, 2, 2, 0))
    cue = b''.join(bytes(point) + address for point, address in zip(points, addresses, strict=True))
    chunks = (
        _chunk(b'CUES' if old else b'CUEX', cue) + _chunk(b'DAOI' if old else b'DAOX', dao)
        + _chunk(b'SINF', pack('>I', 1)) * 2 + _chunk(b'JUNK', b'ignored')
    )
    image = _read(_image(data, chunks, old=old))

    assert image.session_starts == (1, 2)
    assert image.lbas == (0, 151)
    assert not image.dvd
    first, second_track = image.tracks
    assert first.track_type is CUETrackType.MODE1_2048
    assert first.stored_pregap == 0
    assert first.read() == mode1 * 2
    assert second_track.track_type is CUETrackType.AUDIO
    assert second_track.stored_pregap == 1
    assert second_track.indexes == (1,)
    assert second_track.read() == audio * 2


@pytest.mark.parametrize(('tag', 'record'), (
    (b'TINF', pack('>III', 0, 2048, 2)),
    (b'ETNF', pack('>IIIII', 0, 2048, 2, 0, 0)),
    (b'ETN2', pack('>QQIIII', 0, 2048, 2, 0, 0, 1)),
))
def test_nrg_tao(tag: bytes, record: bytes) -> None:
    data = b's' * 2048
    image = _read(_image(data, _chunk(tag, record), old=tag != b'ETN2'))
    assert image.lbas == (0,)
    assert image.session_starts == (1,)
    assert image.tracks[0].track_type is CUETrackType.MODE2_2048
    assert image.tracks[0].read() == data


@pytest.mark.parametrize(('size', 'medium', 'expected'), (
    (2048, None, False),
    (4096, None, True),
    (4096, 0x0400, False),
    (2048, 0x0200, True),
    (2048, 0x0008_0000, True),
))
def test_nrg_medium(size: int, medium: int | None, expected: bool) -> None:
    assert _read(_tao(bytes(size), medium=medium), cd_limit=2048).dvd is expected


@pytest.mark.parametrize(('data', 'error'), (
    (b'short', 'Missing NRG footer'),
    (bytes(16), 'Missing NRG footer'),
    (pack('>4sQ', b'NER5', 100), 'end chunk'),
    (_image(b'', pack('>4sI', b'JUNK', 24)), 'end chunk'),
    (_image(b'', _chunk(b'END!', b'x')), 'end chunk'),
    (_image(b'', _chunk(b'ETN2', b'')), 'metadata chunk size'),
    (_image(b'', _chunk(b'ETN2', b'too short')), 'TAO chunk size'),
    (_image(b'', _chunk(b'DAOI', b'too short')), 'DAO chunk size'),
    (_image(b'', _chunk(b'CUEX', b'short')), 'cue chunk size'),
    (_image(b'', _chunk(b'SINF', b'x')), 'medium or session chunk size'),
    (_image(b'', _chunk(b'SINF', pack('>I', 1))), 'session or cue track count'),
    (_image(b'', _chunk(b'DAOX', bytes(22))), 'track count'),
    (_image(b'', _chunk(b'CUEX', bytes.fromhex('419f010000000000'))), 'Invalid BCD'),
    (_image(b'', _chunk(b'CUEX', bytes.fromhex('4101010000000000') * 2)), 'Duplicate NRG cue index'),
    (_tao(bytes(2049)), 'partial sector'),
    (_tao(bytes(2048), mode=0xff), 'Unsupported NRG track mode'),
    (_tao(bytes(2352), mode=7, medium=0x200), 'DVD must hold one'),
    (_tao(bytes(2048), medium=0x10_0000), 'neither CD nor DVD'),
))
def test_nrg_malformed(data: bytes, error: str) -> None:
    stream = BytesIO(data)
    stream.seek(2)
    with pytest.raises(ValueError, match=error):
        read_nrg(stream, name='bad.nrg', cd_limit=2048, dvd_limit=4096)
    assert stream.tell() == 2


def test_nrg_fallback_and_archive(tmp_path: Path) -> None:
    data = build_iso9660({'IMAGE.TXT': b'generic DVD'})
    image = _tao(data, medium=0x0200)
    archive = tmp_path / 'disc.zip'
    with ZipFile(archive, 'w') as output:
        output.writestr('disc.nrg', image)
    path = archive / 'disc.nrg'
    assert FORMAT_REGISTRY.detect_format(path) == [(GenericNRG, FormatMatch.FULL_MATCH)]
    rom = GenericNRG(path)
    assert rom.media is OpticalMedia.DVD_5
    assert rom['raw'].read() == image
    assert rom['data'].read() == data
    assert rom['fs0'] is rom['track01']
    assert 'file01' not in rom

    for target, ext in ((GenericCHD, 'chd'), (GenericCUE, 'cue'), (GenericISO9660, 'iso')):
        converted = tmp_path / f'out.{ext}'
        assert target.convert(rom, converted) is None
        assert target(converted)['data'].read() == data


@pytest.mark.parametrize('extended', (False, True))
def test_nrg_graphics_conversion(tmp_path: Path, extended: bool) -> None:
    audio = bytes(range(256)) * 9 + bytes(48)
    graphics = bytes((0x10 if extended else 0x09,)) + b'g' * 95
    packed = audio + graphics
    path = tmp_path / 'graphics.nrg'
    path.write_bytes(_tao(packed, mode=0x10))
    source_class, cue_class, chd_class = (CDEGNRG, CDEGCUE, CDEGCHD) if extended else (CDGNRG, CDGCUE, CDGCHD)
    assert FORMAT_REGISTRY.detect_format(path) == [(source_class, FormatMatch.FULL_MATCH)]
    rom = source_class(path)
    assert rom['track01'].read() == audio
    subchannel = _read(path.read_bytes()).tracks[0].subchannel
    assert subchannel is not None
    assert subchannel.read() == graphics

    cue = tmp_path / 'out.cue'
    assert cue_class.convert(rom, cue) is None
    assert 'TRACK 01 CDG' in cue.read_text()
    assert (tmp_path / 'out.bin').read_bytes() == packed

    chd = tmp_path / 'out.chd'
    assert chd_class.convert(rom, chd) is None
    with chd.open('rb') as stream:
        image = open_chd(stream, name=chd.name)
        assert hasattr(image, 'subcodes')
        assert image.subcodes[1].read() == graphics


def test_nrg_audio_with_no_graphics(tmp_path: Path) -> None:
    path = tmp_path / 'audio.nrg'
    audio = b'a' * 2352
    path.write_bytes(_tao(audio + b'\xc0' * 96, mode=0x10))
    assert FORMAT_REGISTRY.detect_format(path) == [(AudioCDNRG, FormatMatch.FULL_MATCH)]
    assert AudioCDNRG(path)['data'].read() == audio


def test_nrg_dvd_video(tmp_path: Path) -> None:
    ifo = b'DVDVIDEO-VMG'.ljust(0x23, b'\0') + b'\xfe'
    data = build_iso9660({'VIDEO_TS/VIDEO_TS.IFO': ifo})
    path = tmp_path / 'movie.nrg'
    path.write_bytes(_tao(data, medium=0x200))
    assert FORMAT_REGISTRY.detect_format(path) == [(DVDVideoNRG, FormatMatch.FULL_MATCH)]
    rom = DVDVideoNRG(path)
    assert rom.info['regions'] == (1,)
    for target, ext in ((DVDVideoCHD, 'chd'), (DVDVideoCUE, 'cue'), (DVDVideoISO, 'iso')):
        converted = tmp_path / f'out.{ext}'
        assert target.convert(rom, converted) is None
        assert target(converted)['data'].read() == data

    path.write_bytes(_tao(data, medium=1))
    with pytest.raises(InvalidFormat, match='does not hold a DVD'):
        DVDVideoNRG(path)


@pytest.mark.parametrize('dvd', (False, True))
def test_nrg_playstation_2(tmp_path: Path, dvd: bool) -> None:
    data = build_iso9660({'SYSTEM.CNF': b'BOOT2 = cdrom0:\\SLUS_123.45;1\r\n', 'SLUS_123.45': b'\x7fELF'})
    path = tmp_path / 'game.nrg'
    path.write_bytes(_tao(data, medium=0x200 if dvd else 1))
    assert FORMAT_REGISTRY.detect_format(path) == [(PlayStation2NRG, FormatMatch.FULL_MATCH)]
    rom = PlayStation2NRG(path)
    assert rom.serial == 'SLUS-12345'
    assert rom.media is (OpticalMedia.DVD_5 if dvd else OpticalMedia.CD)
    for target, ext in ((PlayStation2CHD, 'chd'), (PlayStation2CHDCD, 'cd.chd'), (PlayStation2CUE, 'cue'), (PlayStation2ISO, 'iso')):
        converted = tmp_path / f'out.{ext}'
        assert target.convert(rom, converted) is None
        assert target(converted)['data'].read() == data


def test_nrg_registered_conversion_targets() -> None:
    '''Each NRG input is accepted by every converter that already accepts its platform's MDS input.'''''
    formats = FORMAT_REGISTRY.formats
    for source_id in (key for key in formats if key.endswith('-nrg')):
        sibling_id = source_id.removesuffix('-nrg') + '-mds'
        expected = set()
        registered = set()
        for key, fmt in formats.items():
            if (converter := fmt.META.converter) is None:
                continue
            if sibling_id in converter.formats:
                expected.add(key)
            if source_id in converter.formats:
                registered.add(key)
        assert registered == expected
        assert len(registered) >= 2


def test_nrg_64_bit_offsets(tmp_path: Path) -> None:
    '''A NER5 footer can locate a track directory beyond the 32-bit address space.'''
    require_sparse_files(tmp_path)
    size = 0x1_0000_0800
    path = tmp_path / 'large.nrg'
    with path.open('wb') as output:
        # Without a sparse file, this writes 4 GiB on Windows.
        make_sparse(output)
        output.seek(size - 2048)
        output.write(b'x' * 2048)
        output.write(_chunk(b'ETN2', pack('>QQIIII', 0, size, 0, 0, 0, size // 2048)))
        output.write(_chunk(b'MTYP', pack('>I', 0x0200)))
        output.write(_chunk(b'END!'))
        output.write(pack('>4sQ', b'NER5', size))

    with path.open('rb') as source:
        image = read_nrg(source, name=path.name, cd_limit=847_000_000, dvd_limit=8_511_160_320)
        track = image.tracks[0]
        assert image.dvd
        assert track.size == size
        track.seek(-2048, 2)
        assert track.read() == b'x' * 2048


def test_nrg_playstation_pbp(tmp_path: Path) -> None:
    from frit.core.formats.sony import PlayStationISO, PlayStationNRG, PlayStationPBP

    executable = b'PS-X EXE'.ljust(2048, b'\0')
    data = build_iso9660({'PSX.EXE': executable})
    path = tmp_path / 'game.nrg'
    path.write_bytes(_tao(data, mode=2, medium=1))
    assert FORMAT_REGISTRY.detect_format(path) == [(PlayStationNRG, FormatMatch.FULL_MATCH)]
    rom = PlayStationNRG(path)

    iso = tmp_path / 'game.iso'
    assert PlayStationISO.convert(rom, iso) is None
    assert iso.read_bytes() == data

    pbp = tmp_path / 'game.pbp'
    assert PlayStationPBP.convert(rom, pbp) is None
    assert PlayStationPBP(pbp)['track01'].size == rom['track01'].size


@pytest.mark.parametrize('legacy', (False, True))
def test_nrg_tao_gaps(legacy: bool) -> None:
    first = b'a' * 2352
    second = b'b' * 2352
    if legacy:
        data = first + second
        records = pack('>10I', 0, 2352, 7, 0, 0, 2352, 2352, 7, 1, 0)
        chunks = _chunk(b'ETNF', records)
    else:
        gap = b'g' * (150 * 2352)
        data = first + gap + second
        records = pack('>QQIIII', 0, 2352, 7, 0, 0, 1) + pack('>QQIIII', len(first + gap), 2352, 7, 151, 0, 1)
        chunks = _chunk(b'ETN2', records)

    image = _read(_image(data, chunks, old=legacy))
    assert image.lbas == (0, 151)
    assert image.tracks[1].stored_pregap == (0 if legacy else 150)
    assert image.tracks[0].read() == first
    assert image.tracks[1].read() == second


def test_nrg_validation_and_cdi_dao() -> None:
    '''Cover NRG track mode mismatch, CD-I DAO mapping, short chunk reads, and track/cue overlap errors.'''
    from io import BytesIO
    from struct import Struct

    from frit.core.rom.optical.cue import CUETrackType
    from frit.core.rom.optical.nrg import _CD_I, _dao, _track_mode

    with pytest.raises(ValueError, match='sector size does not match'):
        _track_mode(0x00, 2336)

    # CD-I DAO chunk (byte 18 == _CD_I) maps MODE2_2352 to CDI_2352.
    dao_hdr = bytes(18) + bytes((_CD_I, 0, 1, 1))
    dao_rec = pack('>10sHBBQQQ', bytes(10), 2352, 0x06, 0, 0, 0, 2352)
    tracks = _dao(dao_hdr + dao_rec, Struct('>10xHBxQQQ'))
    assert tracks[0].kind is CUETrackType.CDI_2352

    # Short read on chunk header and chunk payload.
    img = _image(bytes(2048), _chunk(b'ETN2', pack('>QQIIII', 0, 2048, 0, 0, 0, 1)))

    class _ShortChunkStream(BytesIO):
        __slots__ = ('fail_at',)

        def __init__(self: '_ShortChunkStream', data: bytes, fail_at: int) -> None:
            super().__init__(data)
            self.fail_at = fail_at

        def read(self: '_ShortChunkStream', size: int | None = -1, /) -> bytes:
            if self.tell() == self.fail_at:
                return b''
            return super().read(size)

    with pytest.raises(ValueError, match='Missing or invalid NRG end chunk'):
        read_nrg(_ShortChunkStream(img, 2048), name='disc.nrg', cd_limit=847_000_000, dvd_limit=4_700_000_000)
    with pytest.raises(ValueError, match='Missing or invalid NRG end chunk'):
        read_nrg(_ShortChunkStream(img, 2048 + 8), name='disc.nrg', cd_limit=847_000_000, dvd_limit=4_700_000_000)

    # Track addresses overlap (track 2 LBA < previous LBA).
    overlap = _chunk(b'ETN2', pack('>QQIIII', 0, 4096, 0, 0, 0, 1) + pack('>QQIIII', 4096, 2048, 0, 1, 0, 1))
    with pytest.raises(ValueError, match='track addresses overlap'):
        _read(_image(bytes(6144), overlap))

    # Stored pregap overlaps preceding track (number != 1).
    dao2 = _chunk(
        b'DAOX',
        bytes(20) + bytes((1, 2))
        + pack('>12sHBB2xQQQ', bytes(12), 2048, 0, 0, 0, 0, 2048)
        + pack('>12sHBB2xQQQ', bytes(12), 2048, 0, 0, 2048, 4096, 6144),
    )
    cuex_overlap_pregap = _chunk(
        b'CUEX',
        pack('>BBBBI', 0x41, 1, 1, 0, 0) + pack('>BBBBI', 0x41, 2, 1, 0, 1),
    )
    with pytest.raises(ValueError, match='stored pregap overlaps'):
        _read(_image(bytes(6144), dao2 + cuex_overlap_pregap))

    # Invalid NRG track cue (missing index 1).
    dao1 = _chunk(b'DAOX', bytes(20) + bytes((1, 1)) + pack('>12sHBB2xQQQ', bytes(12), 2048, 0, 0, 0, 0, 4096))
    cuex_no_idx1 = _chunk(b'CUEX', pack('>BBBBI', 0x41, 1, 0, 0, 0))
    with pytest.raises(ValueError, match='Invalid NRG track cue'):
        _read(_image(bytes(4096), dao1 + cuex_no_idx1))

    # Cue index outside track.
    cuex_oob = _chunk(b'CUEX', pack('>BBBBI', 0x41, 1, 1, 0, 0) + pack('>BBBBI', 0x41, 1, 2, 0, 5))
    with pytest.raises(ValueError, match='outside its track or out of order'):
        _read(_image(bytes(4096), dao1 + cuex_oob))
