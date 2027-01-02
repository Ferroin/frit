# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Optical conversion through the registered ROM formats.'''

import io

from typing import TYPE_CHECKING, Self

import pytest

lazy from frit.core.file import open_file
lazy from frit.core.formats.fallback.disc import GenericCCD, GenericCUE, GenericISO9660, GenericMDS, GenericUDF
lazy from frit.core.formats.sega.saturn import SaturnCHD, SaturnCUE, SaturnISO
lazy from frit.core.rom.optical.base import load_cue
lazy from frit.core.rom.optical.convert import _write_cue, _write_gdi
lazy from frit.core.rom.optical.cue import CUETrack, CUETrackType
lazy from frit.core.rom.optical.gdi import GDISheet
lazy from frit.core.types.format import InvalidFormat
lazy from tests.core.formats.media._builder import build_iso9660, write_cue
lazy from tests.disc_descriptors import DescriptorTrack, write_ccd, write_mds
lazy from tests.helpers import private_rom_plugin

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Any, Final


@pytest.mark.parametrize('mode', ('MODE1/2048', 'MODE1/2352', 'MODE2/2048', 'MODE2/2336', 'MODE2/2352'))
def test_iso_roundtrip(tmp_path: Path, mode: str) -> None:
    iso = build_iso9660({'DATA.TXT': b'round trip'})
    size = int(mode.split('/')[1])
    offset = {2048: 0, 2336: 8, 2352: 16 if mode.startswith('MODE1') else 24}[size]
    sectors = b''.join(bytes(offset) + iso[i:i + 2048] + bytes(size - offset - 2048) for i in range(0, len(iso), 2048))
    rom = GenericCUE(write_cue(tmp_path, [(mode, sectors)]))
    output = tmp_path / 'result.iso'
    GenericISO9660.convert(rom, output)
    assert output.read_bytes() == iso
    sheet = tmp_path / 'round trip.cue'
    GenericCUE.convert(GenericISO9660(output), sheet)
    assert sheet.with_suffix('.bin').read_bytes() == iso
    assert GenericCUE(sheet)['track01'].size == len(iso)
    with pytest.raises(InvalidFormat, match='udf'):
        GenericUDF.convert(rom, tmp_path / 'bad.iso')
    assert not (tmp_path / 'bad.iso').exists()


@pytest.mark.parametrize('mode,subheader', (
    ('AUDIO', b''), ('CDG', b''), ('MODE2/2324', b''), ('MODE2/2336', bytes.fromhex('0000200000002000')),
    ('MODE2/2352', bytes(16) + bytes.fromhex('0000000001000000')),
))
def test_unrepresentable_sector(tmp_path: Path, mode: str, subheader: bytes) -> None:
    size = {'AUDIO': 2352, 'CDG': 2448}.get(mode) or int(mode.split('/')[1])
    image = GenericCUE(write_cue(tmp_path, [(mode, subheader.ljust(size, b'\0'))]))
    output = tmp_path / 'bad.iso'
    with pytest.raises(InvalidFormat):
        GenericISO9660.convert(image, output)
    assert not output.exists()


@pytest.mark.parametrize('stored', (True, False))
def test_mixed_mode(tmp_path: Path, stored: bool) -> None:
    data = bytes([0x11]) * 2352
    audio = bytes([0x22]) * 2352
    tracks = (DescriptorTrack(number=1, mode='MODE1', data=data, lba=0), DescriptorTrack(number=2, mode='AUDIO', data=audio, lba=6, pregap=5))
    image = GenericCCD(write_ccd(tmp_path, tracks)) if stored else GenericMDS(write_mds(tmp_path, tracks))
    sheet = tmp_path / 'result.cue'
    collision = tmp_path / 'result (Track 02).bin'
    collision.write_bytes(b'existing')
    before = set(tmp_path.iterdir())
    with pytest.raises(FileExistsError):
        GenericCUE.convert(image, sheet)
    assert set(tmp_path.iterdir()) == before
    assert collision.read_bytes() == b'existing'
    collision.unlink()
    GenericCUE.convert(image, sheet)
    assert collision.read_bytes() == (bytes(5 * 2352) if stored else b'') + audio
    assert ('INDEX 01 00:00:05' if stored else 'PREGAP 00:00:05') in sheet.read_text()
    assert GenericCUE(sheet)['track02'].read() == audio
    with pytest.raises(InvalidFormat, match='one data track'):
        GenericISO9660.convert(image, tmp_path / 'bad.iso')
    assert not (tmp_path / 'bad.iso').exists()


def test_platform_chd(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    source = SaturnCHD(get_test_data('saturn-synthetic.chd'))
    sheet = tmp_path / 'result.cue'
    SaturnCUE.convert(source, sheet)
    assert SaturnCUE(sheet).hashes['sha1'] == source.hashes['sha1']
    with pytest.raises(InvalidFormat):
        SaturnISO.convert(source, tmp_path / 'result.iso')
    with pytest.raises(InvalidFormat, match='filename'):
        SaturnCUE.convert(source, tmp_path / 'bad"name.cue')
    assert GenericCUE.convert(source, sheet) is NotImplemented


def _track_writes(monkeypatch: pytest.MonkeyPatch, sheet: Path, fail: int | None = None) -> list[bool]:
    '''Record whether `sheet` exists as each track file is written, failing the write numbered `fail`.'''
    from frit.core.rom.optical import convert as convert_module

    seen: list[bool] = []
    real = convert_module.copy_file_data

    def copy(*args: Any, **kwargs: Any) -> Any:
        seen.append(sheet.exists())
        if len(seen) == fail:
            raise OSError('write failed')
        return real(*args, **kwargs)

    monkeypatch.setattr(convert_module, 'copy_file_data', copy)
    return seen


def _mixed_image(tmp_path: Path) -> GenericCCD:
    tracks = (
        DescriptorTrack(number=1, mode='MODE1', data=bytes([0x11]) * 2352, lba=0),
        DescriptorTrack(number=2, mode='AUDIO', data=bytes([0x22]) * 2352, lba=6, pregap=5),
    )
    return GenericCCD(write_ccd(tmp_path / 'source', tracks))


def test_cue_sheet_published_last(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The CUE sheet MUST only appear after its track files, and a failed write MUST leave no files.'''
    (tmp_path / 'source').mkdir()
    image = _mixed_image(tmp_path)
    out = tmp_path / 'out'
    out.mkdir()
    sheet = out / 'result.cue'
    with pytest.MonkeyPatch.context() as context:
        _track_writes(context, sheet, fail=2)
        with pytest.raises(OSError, match='write failed'):
            GenericCUE.convert(image, sheet)
    assert not list(out.iterdir())

    seen = _track_writes(monkeypatch, sheet)
    GenericCUE.convert(image, sheet)
    assert seen == [False, False]
    assert sorted(path.name for path in out.iterdir()) == ['result (Track 01).bin', 'result (Track 02).bin', 'result.cue']

    for path in out.iterdir():
        path.unlink()
    sheet.write_bytes(b'existing')
    with pytest.raises(FileExistsError):
        GenericCUE.convert(image, sheet)
    assert list(out.iterdir()) == [sheet]


_CUE_FILES: Final = frozendict({
    'track': ('result (Track 01).bin', 'result (Track 02).bin', 'result (Track 03).bin', 'result (Track 04).bin'),
    'session': ('result (Session 01).bin', 'result (Session 02).bin'),
    'rom': ('result.bin',),
})


@pytest.mark.parametrize('layout', _CUE_FILES)
def test_cue_layout(tmp_path: Path, layout: str) -> None:
    '''Every BIN layout MUST preserve the data and position of all tracks, including their stored pregaps.'''
    (tmp_path / 'source').mkdir()
    image = GenericCCD(write_ccd(tmp_path / 'source', (
        DescriptorTrack(number=1, mode='MODE1', data=b'\x11' * 2352 * 3, lba=0),
        DescriptorTrack(number=2, mode='AUDIO', data=b'\x22' * 2352 * 2, lba=5, pregap=2),
        DescriptorTrack(number=3, mode='MODE2', data=b'\x33' * 2352, lba=11_407, session=2),
        DescriptorTrack(number=4, mode='AUDIO', data=b'\x44' * 2352 * 2, lba=11_411, pregap=3, session=2),
    )))
    out = tmp_path / 'out'
    out.mkdir()
    sheet = out / 'result.cue'
    source = image._conversion_source
    assert source is not None
    _write_cue(source.tracks, source.lbas, sheet, gd_rom=False, session_starts=(1, 3), layout=layout)
    files = _CUE_FILES[layout]
    assert sorted(path.name for path in out.iterdir()) == sorted((*files, sheet.name))
    assert b''.join((out / name).read_bytes() for name in files) == (tmp_path / 'source/disc.img').read_bytes()
    lines = sheet.read_text().splitlines()
    assert [line for line in lines if line.startswith('FILE')] == [f'FILE "{name}" BINARY' for name in files]
    assert 'REM SESSION 02' in lines

    result = GenericCUE(sheet)._conversion_source
    assert result is not None
    assert result.lbas == source.lbas
    for before, after in zip(source.tracks, result.tracks, strict=True):
        assert (after.track_type, after.stored_pregap, after.read()) == (before.track_type, before.stored_pregap, before.read())


@pytest.mark.parametrize('layout', ('session', 'rom'))
def test_cue_layout_sector_sizes(tmp_path: Path, layout: str) -> None:
    '''Positions in a BIN file shared by tracks with different sector sizes MUST count sectors, not bytes.'''
    tracks = (('MODE1/2048', b'\x11' * 2048 * 3), ('AUDIO', b'\x22' * 2352 * 2), ('MODE2/2336', b'\x33' * 2336))
    sheet = tmp_path / 'result.cue'
    source = GenericCUE(write_cue(tmp_path, tracks))._conversion_source
    assert source is not None
    _write_cue(source.tracks, source.lbas, sheet, gd_rom=False, layout=layout)
    with open_file(sheet) as opened:
        result = load_cue(opened)
        assert result.lbas == source.lbas
        assert [(track.track_type, track.read()) for track in result.tracks] == list(tracks)


@pytest.mark.parametrize(('layout', 'files'), (
    ('track', {'disc (Track 01).bin': (1,), 'disc (Track 02).raw': (2,), 'disc (Track 03).bin': (3,), 'disc (Track 04).raw': (4,)}),
    ('area', {'disc (Low-Density).bin': (1, 2), 'disc (High-Density).bin': (3, 4)}),
    ('rom', {'disc.bin': (1, 2, 3, 4)}),
))
def test_gdi_layout_stored_pregaps(tmp_path: Path, layout: str, files: dict[str, tuple[int, ...]]) -> None:
    '''Only the first track of each file MUST keep its stored pregap, so that no other track includes it when read back.'''
    kinds = (CUETrackType.MODE1_2048, CUETrackType.AUDIO, CUETrackType.MODE1_2352, CUETrackType.AUDIO)
    lbas = (2, 5, 45002, 45005)
    gaps = {number: b'\xee' * 2 * kind.sector_size for number, kind in enumerate(kinds, 1)}
    payloads = {number: bytes([number]) * kind.sector_size for number, kind in enumerate(kinds, 1)}
    tracks = tuple(
        CUETrack(
            io.BytesIO(gaps[number] + payloads[number]), start=len(gaps[number]), size=len(payloads[number]), number=number,
            track_type=kind, stored_pregap=2,
        )
        for number, kind in enumerate(kinds, 1)
    )
    sheet = tmp_path / 'disc.gdi'
    _write_gdi(tracks, lbas, sheet, layout=layout)

    assert {path.name: path.read_bytes() for path in tmp_path.iterdir() if path != sheet} == {
        name: gaps[numbers[0]] + b''.join(payloads[number] for number in numbers) for name, numbers in files.items()
    }
    result = GDISheet(io.BytesIO(sheet.read_bytes()), files={name: io.BytesIO((tmp_path / name).read_bytes()) for name in files})
    assert result.lbas == lbas
    assert [(track.size, track.read()) for track in result.tracks] == [(len(data), data) for data in payloads.values()]


@pytest.mark.parametrize(('value', 'ending'), (('lf', b'\n'), ('crlf', b'\r\n'), (None, b'\n')))
def test_cue_line_ending(tmp_path: Path, value: str | None, ending: bytes) -> None:
    '''Every line of the sheet MUST end with the selected line ending.'''
    iso = tmp_path / 'source.iso'
    iso.write_bytes(build_iso9660({'DATA.TXT': b'line ending'}))
    sheet = tmp_path / 'result.cue'
    GenericCUE.convert(GenericISO9660(iso), sheet, {'line-ending': value})
    assert sheet.read_bytes() == ending.join((b'FILE "result.bin" BINARY', b'  TRACK 01 MODE1/2048', b'    INDEX 01 00:00:00', b''))


def test_cue_configured_options(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Options configured for the plugin that provides the target format MUST apply to conversions that do not give them.'''
    iso = tmp_path / 'source.iso'
    iso.write_bytes(build_iso9660({'DATA.TXT': b'configured'}))
    image = GenericISO9660(iso)
    results = {}
    with private_rom_plugin(monkeypatch, 'fallback_disc', {'conversion': {'unknown-cue': {'line-ending': 'crlf', 'bin-layout': 'session'}}}):
        GenericCUE.convert(image, tmp_path / 'configured.cue')
        GenericCUE.convert(image, tmp_path / 'given.cue', {'bin-layout': 'rom'})
        GenericCUE.convert(image, tmp_path / 'default.cue', use_plugin_defaults=False)
        for name in ('configured', 'given', 'default'):
            results[name] = (b'\r\n' in (tmp_path / f'{name}.cue').read_bytes(), (tmp_path / f'{name} (Session 01).bin').exists())
    assert results == {'configured': (True, True), 'given': (True, False), 'default': (False, False)}


def test_iso_unpublished_until_checked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''ISO outputs MUST be checked before they appear, and a failed check MUST leave nothing.'''
    from frit.core.rom.optical import convert as convert_module

    iso = build_iso9660({'DATA.TXT': b'staged'})
    rom = GenericCUE(write_cue(tmp_path, [('MODE1/2048', iso)]))
    output = tmp_path / 'result.iso'
    real = convert_module.ISO9660Image
    seen: list[bool] = []

    def check(stream: Any) -> Any:
        seen.append(output.exists())
        return real(stream)

    monkeypatch.setattr(convert_module, 'ISO9660Image', check)
    GenericISO9660.convert(rom, output)
    assert seen == [False]
    assert output.read_bytes() == iso
    with pytest.raises(InvalidFormat, match='udf'):
        GenericUDF.convert(rom, tmp_path / 'bad.iso')
    assert sorted(path.name for path in tmp_path.iterdir() if path.name.startswith(('.frit-', 'bad'))) == []


class _SizedStream(io.BytesIO):
    @property
    def size(self: Self) -> int:
        return len(self.getbuffer())


@pytest.mark.parametrize('sized', (True, False))
def test_nfs_stream_positions(sized: bool) -> None:
    '''The NFS stream adapter MUST keep one position across size lookups, reads and seeks of every kind.'''
    from frit.core.rom.optical.convert import _NFSUnencryptedStream

    backing = (_SizedStream if sized else io.BytesIO)(b'abcdef')
    stream = _NFSUnencryptedStream(backing)
    assert stream.seek(1) == 1
    assert stream.size == 6
    assert stream.tell() == 1
    assert stream.seek(1, io.SEEK_CUR) == 2
    assert stream.read(2) == b'cd'
    assert stream.size == 6
    assert stream.seek(-1, io.SEEK_CUR) == 3
    assert stream.read(1) == b'd'
    assert stream.seek(-2, io.SEEK_END) == 4
    assert stream.read() == b'ef'
    assert stream.tell() == 6
    with pytest.raises(ValueError, match='Negative'):
        stream.seek(-7, io.SEEK_END)
    with pytest.raises(ValueError, match='whence'):
        stream.seek(0, 3)
    assert stream.tell() == 6


def test_nfs_stream_header_flag() -> None:
    '''Byte 0x61 MUST read as 1 however the adapter reached it.'''
    from frit.core.rom.optical.convert import _NFSUnencryptedStream

    stream = _NFSUnencryptedStream(io.BytesIO(bytes(0x80)))
    stream.seek(0x60)
    assert stream.read(1) == b'\0'
    _ = stream.size
    stream.seek(0, io.SEEK_CUR)
    assert stream.read(1) == b'\1'
    stream.seek(-0x20, io.SEEK_END)
    stream.seek(0x5f)
    assert stream.read(4) == b'\0\0\1\0'


def test_convert_edge_cases(tmp_path: Path) -> None:
    '''Cover _msf bounds, _write_iso raw Mode 1 check, _convert_chd without source, and CUE gap/postgap handling.'''
    from frit.core.rom.base import ROMFile
    from frit.core.rom.optical.base import OpticalMedia
    from frit.core.rom.optical.convert import _convert_chd, _msf, _write_iso
    from frit.core.rom.optical.cue import CUETrack, CUETrackType
    from frit.core.types.format import InvalidFormat

    with pytest.raises(InvalidFormat, match='Sector address exceeds'):
        _msf(-1)
    with pytest.raises(InvalidFormat, match='Sector address exceeds'):
        _msf(450000)

    bad_raw = CUETrack(io.BytesIO(bytes(2352)), start=0, size=2352, number=1, track_type=CUETrackType.MODE1_2352)
    with pytest.raises(InvalidFormat, match='3DO raw ISO requires a Mode 1 sector header'):
        _write_iso(bad_raw, io.BytesIO(), raw=True)

    class _RawDataROM:
        __slots__ = ('_parts', '_conversion_source', '_has_subcodes', 'media')

        def __init__(self: '_RawDataROM') -> None:
            self._parts = {'data': ROMFile(file=io.BytesIO(bytes(2048)), name='disc.iso')}
            self._conversion_source = None
            self._has_subcodes = False
            self.media = OpticalMedia.CD

        def __getitem__(self: '_RawDataROM', key: str) -> ROMFile:
            return self._parts[key]

    chd_path = tmp_path / 'out.chd'
    _convert_chd(_RawDataROM(), chd_path, destination='chd-cd', plugin_id='generic')  # type: ignore[arg-type]
    assert chd_path.exists()

    # Negative gap in write_cue.
    t1 = CUETrack(io.BytesIO(bytes(2048 * 2)), start=0, size=2048 * 2, number=1, track_type=CUETrackType.MODE1_2048)
    t2 = CUETrack(io.BytesIO(bytes(2048)), start=0, size=2048, number=2, track_type=CUETrackType.MODE1_2048)
    with pytest.raises(InvalidFormat, match='Track layout cannot be represented'):
        _write_cue((t1, t2), (0, 1), tmp_path / 'bad.cue', gd_rom=False)

    # Postgap emitted in _write_cue.
    t_post = CUETrack(io.BytesIO(bytes(2048)), start=0, size=2048, number=1, track_type=CUETrackType.MODE1_2048, postgap=75)
    post_cue = tmp_path / 'post.cue'
    _write_cue((t_post,), (0,), post_cue, gd_rom=False)
    assert 'POSTGAP 00:01:00' in post_cue.read_text()
