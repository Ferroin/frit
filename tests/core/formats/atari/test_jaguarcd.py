# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.formats.atari.jaguarcd.'''

from typing import TYPE_CHECKING
lazy import hashlib

lazy from dataclasses import replace
lazy from zipfile import ZipFile

import pytest

lazy from frit.core.file import open_file
lazy from frit.core.formats.atari import ATARI_JAGUAR_CD, AtariJaguarCDCHD, AtariJaguarCDCUE, AtariJaguarCDDisc
lazy from frit.core.formats.atari.jaguarcd import AtariJaguarCDCCD, AtariJaguarCDCDI, AtariJaguarCDMDS, AtariJaguarCDNRG, AtariJaguarCDTOC
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.optical.base import OpticalMedia
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.core.rom.optical.chd.builder import V5Hunk, build_v5, cht2, deflate
lazy from tests.disc_descriptors import check_descriptor_formats
lazy from tests.upstream_ids import check_libretro_id, libretro_crc

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

_RAW_SECTOR: Final = 2352
_JAG_HEADER: Final = b'ATRI' * 16 + b'ATARI APPROVED DATA HEADER ATRI '
_PROGRAM: Final = bytes(range(256)) * 10


def _audio_sector(fill: int = 0) -> bytes:
    return bytes([fill]) * _RAW_SECTOR


def _jaguar_data_track(sectors: int = 2) -> bytes:
    header = _JAG_HEADER + bytes(4) + len(_PROGRAM).to_bytes(4, 'big')
    return (header + _PROGRAM).ljust(sectors * _RAW_SECTOR, b'\0')[:sectors * _RAW_SECTOR]


def _write_cue(tmp_path: Path, name: str, tracks: list[tuple[str, bytes]], *, session: int = 0) -> Path:
    '''Write a CUE sheet with one file per track. If `session` is given, a remark marks that track as the start of session 2.'''
    lines: list[str] = []
    for idx, (track_type, data) in enumerate(tracks, start=1):
        if idx == session:
            lines.append('REM SESSION 02')
        bin_name = f'{name}_t{idx}.bin'
        (tmp_path / bin_name).write_bytes(data)
        lines.append(f'FILE "{bin_name}" BINARY')
        lines.append(f'  TRACK {idx:02d} {track_type}')
        lines.append('    INDEX 01 00:00:00')
    cue_path = tmp_path / f'{name}.cue'
    cue_path.write_text('\n'.join(lines) + '\n', encoding='ascii')
    return cue_path


def _swap16(data: bytes) -> bytes:
    out = bytearray(len(data))
    out[0::2] = data[1::2]
    out[1::2] = data[0::2]
    return bytes(out)


def _build_jaguar_chd(tracks: list[tuple[str, bytes]]) -> bytes:
    frame_size = _RAW_SECTOR + 96
    chunks = bytearray()
    metadata: list[tuple[bytes, bytes]] = []
    for idx, (track_type, data) in enumerate(tracks, start=1):
        frames = len(data) // _RAW_SECTOR
        metadata.append(cht2(idx, track_type, frames, subtype='NONE'))
        stored = _swap16(data) if track_type == 'AUDIO' else data
        for off in range(0, len(stored), _RAW_SECTOR):
            chunks += stored[off:off + _RAW_SECTOR] + bytes(96)
        chunks += bytes(-frames % 4 * frame_size)
    hunk = max(frame_size, len(chunks))
    padded = bytes(chunks).ljust(hunk, b'\0')
    return build_v5(
        hunk_bytes=hunk,
        unit_bytes=frame_size,
        codecs=(b'zlib',),
        symbols=(0,),
        hunks=(V5Hunk(code=0, data=deflate(padded), plain=padded),),
        logical_bytes=len(chunks),
        metadata=metadata,
    )


def _build_dvd_chd() -> bytes:
    data = bytes(2048 * 4)
    return build_v5(
        hunk_bytes=2048 * 4,
        unit_bytes=2048,
        codecs=(b'zlib',),
        symbols=(0,),
        hunks=(V5Hunk(code=0, data=deflate(data), plain=data),),
        logical_bytes=len(data),
        metadata=[(b'DVD ', b'\0')],
    )


def test_jaguar_cd_registry() -> None:
    assert FORMAT_REGISTRY['atari-jaguar-cd'] is ATARI_JAGUAR_CD
    assert FORMAT_REGISTRY['jaguar-cd'] is ATARI_JAGUAR_CD
    assert FORMAT_REGISTRY['atari-jaguar-cd-cue'] is AtariJaguarCDCUE
    assert FORMAT_REGISTRY['jaguar-cd-cue'] is AtariJaguarCDCUE
    assert FORMAT_REGISTRY['atari-jaguar-cd-chd'] is AtariJaguarCDCHD
    assert FORMAT_REGISTRY['jaguar-cd-chd'] is AtariJaguarCDCHD


def test_jaguar_cd_cue_and_chd(tmp_path: Path) -> None:
    audio = _audio_sector(0x11) * 2
    data_track = _jaguar_data_track(2)

    cue_path = _write_cue(tmp_path, 'jagcd', [('AUDIO', audio), ('AUDIO', data_track)])
    chd_path = tmp_path / 'jagcd.chd'
    chd_path.write_bytes(_build_jaguar_chd([('AUDIO', audio), ('AUDIO', data_track)]))

    for path, fmt in ((cue_path, AtariJaguarCDCUE), (chd_path, AtariJaguarCDCHD)):
        assert fmt.file_match(path) is FormatMatch.FULL_MATCH
        assert ATARI_JAGUAR_CD.file_match(path) is FormatMatch.FULL_MATCH
        with open_file(path) as opened:
            assert fmt.file_match(opened) is FormatMatch.FULL_MATCH

        # Takes precedence over generic Audio CD (priority 500).
        assert FORMAT_REGISTRY.detect_format(path) == [(fmt, FormatMatch.FULL_MATCH)]

        rom = fmt(path)
        assert rom.META.platform == 'Atari Jaguar CD'
        assert rom.media is OpticalMedia.CD
        assert rom.serial is None
        assert rom.disc_regions['whole_disc'] == (rom['track01'], rom['track02'])
        assert rom.disc_regions['data'] == (rom['track02'],)
        assert rom.disc_regions['audio'] == (rom['track01'],)
        assert rom.hashes['retroachievements_hash'] == hashlib.md5(_PROGRAM, usedforsecurity=False).hexdigest()
        assert rom.hashes['md5'] == hashlib.md5(audio + data_track, usedforsecurity=False).hexdigest()
        assert rom.hashes.components['track02']['md5'] == hashlib.md5(data_track, usedforsecurity=False).hexdigest()
        rom['raw'].seek(0)
        assert rom['raw'].read() == path.read_bytes()

        if fmt is AtariJaguarCDCUE:
            assert sorted(rom) == ['data', 'file01', 'file02', 'raw', 'track01', 'track02']
            assert (rom['file01'].name, rom['file02'].name) == ('jagcd_t1.bin', 'jagcd_t2.bin')
            assert rom['file02'].read() == data_track
        else:
            assert sorted(rom) == ['data', 'raw', 'track01', 'track02']
            exported = tmp_path / 'converted.cue'
            AtariJaguarCDCUE.convert(rom, exported)
            data = AtariJaguarCDCUE(exported)['data']
            data.seek(0)
            assert data.read() == data_track


def test_libretro_id(tmp_path: Path) -> None:
    '''Images MUST be identified as RetroArch does, which only selects a track of a disc without data tracks for some CUE sheets.

       cue_find_track_internal() in tasks/task_database_cue.c falls back to the first track of the second session, given by a
       REM SESSION remark. chdstream_find_special_track() in libretro-common/streams/chd_stream.c has no such fallback.'''
    first = _jaguar_data_track(2)
    tracks = [('AUDIO', _audio_sector(0x11) * 2), ('AUDIO', first), ('AUDIO', _audio_sector(0x22) * 3)]
    check_libretro_id(AtariJaguarCDCUE(_write_cue(tmp_path, 'sessions', tracks, session=2)), libretro_crc(first))
    check_libretro_id(AtariJaguarCDCUE(_write_cue(tmp_path, 'unmarked', tracks)), None)

    path = tmp_path / 'disc.chd'
    path.write_bytes(_build_jaguar_chd(tracks))
    check_libretro_id(AtariJaguarCDCHD(path), None)


def test_jaguar_cd_invalid(tmp_path: Path) -> None:
    audio = _audio_sector(0) * 2
    data_track = _jaguar_data_track(2)

    # Single track rejected (even with ATARI header)
    single_cue = _write_cue(tmp_path, 'single', [('AUDIO', data_track)])
    assert AtariJaguarCDCUE.file_match(single_cue) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat):
        AtariJaguarCDCUE(single_cue)

    # Non-audio track rejected
    mode1_cue = _write_cue(tmp_path, 'mode1', [('AUDIO', audio), ('MODE1/2352', data_track)])
    assert AtariJaguarCDCUE.file_match(mode1_cue) is FormatMatch.BAD_STRUCTURE

    # Audio-only disc without ATARI APPROVED DATA HEADER rejected
    plain_audio_cue = _write_cue(tmp_path, 'audio', [('AUDIO', audio), ('AUDIO', audio)])
    assert AtariJaguarCDCUE.file_match(plain_audio_cue) is FormatMatch.BAD_STRUCTURE

    # DVD CHD rejected
    dvd_chd = tmp_path / 'dvd.chd'
    dvd_chd.write_bytes(_build_dvd_chd())
    assert AtariJaguarCDCHD.file_match(dvd_chd) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat):
        AtariJaguarCDCHD(dvd_chd)

    # Undetectable archive and base-class _load
    archive = tmp_path / 'empty.zip'
    with ZipFile(archive, 'w') as zf:
        zf.writestr('readme.txt', b'not a disc')
    assert AtariJaguarCDCUE.file_match(archive) is FormatMatch.UNDETECTABLE
    assert AtariJaguarCDCHD.file_match(archive) is FormatMatch.UNDETECTABLE

    with pytest.raises(NotImplementedError), open_file(single_cue) as opened:
        AtariJaguarCDDisc._load(opened)


def test_ccd_mds(tmp_path: Path) -> None:
    '''CloneCD and MDS/MDF images of a disc describe the same disc as its BIN/CUE image.'''
    cue = _write_cue(tmp_path, 'jagcd', [('AUDIO', _audio_sector(0x11) * 2), ('AUDIO', _jaguar_data_track(2))])
    check_descriptor_formats(
        cue, AtariJaguarCDCUE, AtariJaguarCDCCD, AtariJaguarCDMDS, ra_hash=True, nrg_format=AtariJaguarCDNRG,
        toc_format=AtariJaguarCDTOC, cdi_format=AtariJaguarCDCDI,
    )


def test_jaguar_cd_without_separate_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Images whose track data is not stored in separate files expose no file parts.'''
    path = _write_cue(tmp_path, 'jagcd', [('AUDIO', _audio_sector(0x11) * 2), ('AUDIO', _jaguar_data_track(2))])
    load = AtariJaguarCDCUE._load
    monkeypatch.setattr(AtariJaguarCDCUE, '_load', classmethod(lambda cls, file: replace(load(file), separate_files=False)))

    assert sorted(AtariJaguarCDCUE(path)) == ['data', 'raw', 'track01', 'track02']


@pytest.mark.parametrize('sectors, swapped', ((1, False), (2, True)))
def test_boot_payload_hash(tmp_path: Path, sectors: int, swapped: bool) -> None:
    '''A swapped track has the same hash, and a truncated payload has no hash.'''
    data = _jaguar_data_track(sectors)
    if swapped:
        data = _swap16(data)
    cue = _write_cue(tmp_path, 'jagcd', [('AUDIO', _audio_sector()), ('AUDIO', data)])
    expected = hashlib.md5(_PROGRAM, usedforsecurity=False).hexdigest() if sectors == 2 else ''
    assert AtariJaguarCDCUE(cue).hashes['retroachievements_hash'] == expected


def test_homebrew_hash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The shared byte-swapped boot payload selects the KART executable on track two.'''
    from frit.core.formats.atari import jaguarcd

    monkeypatch.setattr(jaguarcd, '_RA_HOMEBREW_BOOT_HASH', hashlib.md5(_PROGRAM, usedforsecurity=False).hexdigest())
    program = b'custom homebrew'
    kart = bytearray(_RAW_SECTOR)
    kart[:96] = b'ATRI' * 16 + b'ATARI APPROVED DATA HEADER ATRI!'
    kart[0xa6:0xaa] = len(program).to_bytes(4, 'big')
    kart[0xaa:0xaa + len(program)] = program
    swapped = bytearray(_swap16(bytes(kart)))
    swapped[0x5e:0x66] = b'RT!IRTKA'
    cue = _write_cue(tmp_path, 'jagcd', [
        ('AUDIO', _audio_sector()), ('AUDIO', bytes(swapped)), ('AUDIO', _swap16(_jaguar_data_track())),
    ])
    assert AtariJaguarCDCUE(cue).hashes['retroachievements_hash'] == hashlib.md5(program, usedforsecurity=False).hexdigest()


def test_second_session_hash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Explicit session metadata selects its first track over an earlier approved header.'''
    program = b'second session'
    boot = _JAG_HEADER + bytes(4) + len(program).to_bytes(4, 'big') + program
    cue = _write_cue(tmp_path, 'jagcd', [
        ('AUDIO', _audio_sector()), ('AUDIO', _jaguar_data_track()), ('AUDIO', boot.ljust(_RAW_SECTOR, b'\0')),
    ])
    load = AtariJaguarCDCUE._load
    monkeypatch.setattr(AtariJaguarCDCUE, '_load', classmethod(lambda _cls, file: replace(load(file), session_starts=(1, 3))))
    assert AtariJaguarCDCUE(cue).hashes['retroachievements_hash'] == hashlib.md5(program, usedforsecurity=False).hexdigest()
