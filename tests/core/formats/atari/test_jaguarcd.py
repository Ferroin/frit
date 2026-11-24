# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.formats.atari.jaguarcd.'''

from typing import TYPE_CHECKING
lazy import hashlib

lazy from dataclasses import replace
lazy from zipfile import ZipFile

lazy import pytest

lazy from frit.core.file import open_file
lazy from frit.core.formats.atari import ATARI_JAGUAR_CD, AtariJaguarCDCHD, AtariJaguarCDCUE, AtariJaguarCDDisc
lazy from frit.core.formats.atari.jaguarcd import AtariJaguarCDCCD, AtariJaguarCDMDS
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.optical.base import OpticalMedia
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.core.rom.optical.chd.builder import V5Hunk, build_v5, cht2, deflate
lazy from tests.disc_descriptors import check_descriptor_formats

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

_RAW_SECTOR: Final = 2352
_JAG_HEADER: Final = b'ATARI APPROVED DATA HEADER ATRI ' + b'ATRI' * 16


def _audio_sector(fill: int = 0) -> bytes:
    return bytes([fill]) * _RAW_SECTOR


def _jaguar_data_track(sectors: int = 2) -> bytes:
    first = (_JAG_HEADER + bytes(_RAW_SECTOR - len(_JAG_HEADER)))
    return first + bytes((sectors - 1) * _RAW_SECTOR)


def _write_cue(tmp_path: Path, name: str, tracks: list[tuple[str, bytes]]) -> Path:
    lines: list[str] = []
    for idx, (track_type, data) in enumerate(tracks, start=1):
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
        assert rom.hashes['retroachievements_hash'] == 'Not Supported'
        assert rom.hashes['libretro_crc'] == 'Not Supported'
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
    check_descriptor_formats(cue, AtariJaguarCDCUE, AtariJaguarCDCCD, AtariJaguarCDMDS)


def test_jaguar_cd_without_separate_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Images whose track data is not stored in separate files expose no file parts.'''
    path = _write_cue(tmp_path, 'jagcd', [('AUDIO', _audio_sector(0x11) * 2), ('AUDIO', _jaguar_data_track(2))])
    load = AtariJaguarCDCUE._load
    monkeypatch.setattr(AtariJaguarCDCUE, '_load', classmethod(lambda cls, file: replace(load(file), separate_files=False)))

    assert sorted(AtariJaguarCDCUE(path)) == ['data', 'raw', 'track01', 'track02']
