# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for optical-to-CHD conversion and CHD plugin configuration options.'''

from typing import TYPE_CHECKING

import pytest

from frit.core.formats import REGISTRY
from frit.core.formats._plugin.chd import CHDCDPluginConfig, CHDDVDPluginConfig, CHDPluginConfig
from frit.core.formats.fallback.disc import GenericCCD, GenericCHD, GenericCUE, GenericISO9660, GenericMDS
from frit.core.formats.media.bd import BDVideoCHD, BDVideoCHDCD
from frit.core.formats.media.dvd import DVDVideoCHD, DVDVideoCHDCD
from frit.core.formats.media.sacd import SACDCHD, SACDCHDCD
from frit.core.formats.media.umd import UMDVideoCHD, UMDVideoCHDCD
from frit.core.formats.sega.dreamcast import DreamcastCHD, DreamcastGDI
from frit.core.formats.sony.ps2 import PlayStation2CHD, PlayStation2CHDCD
from frit.core.formats.sony.psp import PSPCHD, PSPCHDCD
from frit.core.rom.optical.chd.cd import CHDCD
from frit.core.rom.optical.chd.content import open_chd
from frit.core.types.format import InvalidFormat
from tests.core.formats.media._builder import build_iso9660, write_cue
from tests.disc_descriptors import DescriptorTrack, write_ccd, write_mds
from tests.helpers import private_rom_plugin

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import BinaryIO


def test_chd_converter_registration() -> None:
    '''PS2 and SACD MUST support both CD and DVD CHD conversion; BD/DVD/UMD/PSP MUST only support DVD CHD.'''
    assert PlayStation2CHD.META.converter is not None
    assert PlayStation2CHDCD.META.converter is not None
    assert SACDCHD.META.converter is not None
    assert SACDCHDCD.META.converter is not None

    for dvd_only in (BDVideoCHD, DVDVideoCHD, UMDVideoCHD, PSPCHD):
        assert dvd_only.META.converter is not None
    for no_conv in (BDVideoCHDCD, DVDVideoCHDCD, UMDVideoCHDCD, PSPCHDCD):
        assert no_conv.META.converter is None

    assert 'sega-dreamcast-gdi' in DreamcastCHD.META.converter.formats  # type: ignore[union-attr]
    assert 'unknown-iso9660' in GenericCHD.META.converter.formats  # type: ignore[union-attr]
    assert REGISTRY['sony-playstation-2-chd'] is PlayStation2CHD


def test_convert_to_chd_cd_and_dvd(tmp_path: Path) -> None:
    '''ISO, CUE, CCD, and MDS images MUST convert losslessly to CHD.'''
    iso_data = build_iso9660({'HELLO.TXT': b'chd convert'})
    iso_path = tmp_path / 'disc.iso'
    iso_path.write_bytes(iso_data)
    iso_rom = GenericISO9660(iso_path)

    dvd_chd = tmp_path / 'disc-dvd.chd'
    GenericCHD.convert(iso_rom, dvd_chd)
    assert GenericCHD(dvd_chd)['data'].read() == iso_data

    cue_path = write_cue(tmp_path, [('MODE1/2352', b'\x00\xff' * 1176)])
    cue_rom = GenericCUE(cue_path)
    cd_chd = tmp_path / 'disc-cd.chd'
    GenericCHD.convert(cue_rom, cd_chd)
    assert GenericCHD(cd_chd)['data'].read() == b'\x00\xff' * 1176

    ccd_path = write_ccd(tmp_path, (DescriptorTrack(number=1, mode='MODE1', data=b'\x01' * 2352, lba=0),))
    ccd_chd = tmp_path / 'ccd.chd'
    GenericCHD.convert(GenericCCD(ccd_path), ccd_chd)
    assert GenericCHD(ccd_chd)['data'].read() == b'\x01' * 2352

    mds_path = write_mds(tmp_path, (DescriptorTrack(number=1, mode='MODE1', data=b'\x02' * 2352, lba=0),))
    mds_chd = tmp_path / 'mds.chd'
    GenericCHD.convert(GenericMDS(mds_path), mds_chd)
    assert GenericCHD(mds_chd)['data'].read() == b'\x02' * 2352

    # Subchannel data stored after each sector of an MDF file is kept as RW_RAW subcode.
    subcode = bytes(range(96))
    sub_path = tmp_path / 'sub'
    sub_path.mkdir()
    mds_path = write_mds(sub_path, (DescriptorTrack(number=1, mode='MODE1', data=b'\x03' * 2352, lba=0, subcode=subcode),))
    sub_chd = sub_path / 'mds.chd'
    GenericCHD.convert(GenericMDS(mds_path), sub_chd)
    with sub_chd.open('rb') as stream:
        image = open_chd(stream, name=sub_chd.name)
        assert isinstance(image, CHDCD)
        assert image.subcodes[1].read() == subcode


def test_lossy_chd_conversions_rejected(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Conversions that would lose raw sector headers, tracks, pregaps, or CD+G data MUST be rejected.'''
    from frit.core.rom.optical.convert import _convert

    raw_cue = write_cue(tmp_path, [('MODE1/2352', b'\x00' * 2352)])
    raw_rom = GenericCUE(raw_cue)
    bad_dvd = tmp_path / 'bad-dvd.chd'
    with pytest.raises(InvalidFormat, match='losing data'):
        _convert(raw_rom, bad_dvd, destination='chd-dvd', plugin_id='sony_ps2')
    assert not bad_dvd.exists()

    cdg_cue = write_cue(tmp_path, [('CDG', b'\x00' * 2448)])
    cdg_rom = GenericCUE(cdg_cue)
    bad_cd = tmp_path / 'bad-cd.chd'
    with pytest.raises(InvalidFormat):
        GenericCHD.convert(cdg_rom, bad_cd)
    assert not bad_cd.exists()

    # Dreamcast GDI -> DreamcastCHD round-trip
    gdi = tmp_path / 'disc.gdi'
    DreamcastGDI.convert(DreamcastCHD(get_test_data('dreamcast-synthetic.chd')), gdi)
    dc_chd = tmp_path / 'dc.chd'
    DreamcastCHD.convert(DreamcastGDI(gdi), dc_chd)
    dc_rom = DreamcastCHD(dc_chd)
    assert 'high_density' in dc_rom.disc_regions


def test_chd_plugin_config_validation_and_reload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''CHD plugin config options MUST validate inputs and control conversion output.'''
    with pytest.raises(TypeError, match='sequence'):
        CHDCDPluginConfig(chd_cd_compression='cdlz')
    with pytest.raises(ValueError, match='Unknown'):
        CHDCDPluginConfig(chd_cd_compression=('nope',))
    with pytest.raises(ValueError, match='unsupported CHD codec: .*avhu'):
        CHDCDPluginConfig(chd_cd_compression=('avhu',))
    with pytest.raises(ValueError, match='unsupported CHD codec: .*avhu'):
        CHDDVDPluginConfig(chd_dvd_compression=('avhu',))
    with pytest.raises(ValueError, match='at most four'):
        CHDCDPluginConfig(chd_cd_compression=('cdlz',) * 5)
    with pytest.raises(ValueError, match='2448'):
        CHDCDPluginConfig(chd_cd_hunk_size=4096)
    with pytest.raises(ValueError, match='CD-only'):
        CHDDVDPluginConfig(chd_dvd_compression=('cdzl',))
    with pytest.raises(ValueError, match='2048'):
        CHDDVDPluginConfig(chd_dvd_hunk_size=2448)
    cfg = CHDPluginConfig(chd_cd_compression=('cdzs',), chd_dvd_compression=('zstd',), chd_dvd_hunk_size=8192)
    assert cfg.chd_cd_compression == ('cdzs',)
    assert cfg.chd_dvd_hunk_size == 8192

    with private_rom_plugin(monkeypatch, 'fallback_disc', {'chd_dvd_compression': ['zstd'], 'chd_dvd_hunk_size': 8192}):
        iso_data = build_iso9660({'CFG.TXT': b'configured'})
        iso_path = tmp_path / 'cfg.iso'
        iso_path.write_bytes(iso_data)
        out = tmp_path / 'cfg.chd'
        GenericCHD.convert(GenericISO9660(iso_path), out)
        with out.open('rb') as f:
            from frit.core.rom.optical.chd.file import read_header
            header = read_header(f)
            assert header.codecs == ('zstd',)
            assert header.hunk_bytes == 8192


def _channel_form(frames: list[bytes]) -> bytes:
    '''CloneCD SUB data holding the given Q frames, with the P subchannel set and nothing in R through W.'''
    return b''.join(b'\xff' * 12 + frame + bytes(72) for frame in frames)


def test_subchannel_conversions(tmp_path: Path) -> None:
    '''CCD SUB data and CUE SBI data MUST be kept by CHD output, and CUE output MUST write FLAGS and an SBI file
       holding the Q frames that differ from those implied by the TOC.'''
    from frit.core.rom.optical.subchannel import channels_to_interleaved, parse_sbi, q_crc, q_frame

    modified = bytes((0x21, 0x02, 0x01, 0x10, 0, 0, 0, 0, 0x02, 0x05))
    frames = [q_frame(control=4, track=1, index=1, relative=lba, absolute=lba) for lba in range(2)]
    frames += [q_frame(control=2, track=2, index=1, relative=lba - 2, absolute=lba) for lba in range(2, 6)]
    frames[5] = modified + b'\0\0'
    sub = _channel_form(frames)
    ccd = write_ccd(tmp_path, (
        DescriptorTrack(number=1, mode='MODE1', data=b'\x01' * 2352 * 2, lba=0),
        DescriptorTrack(number=2, mode='AUDIO', data=b'\x02' * 2352 * 4, lba=2),
    ), sub=sub)
    ccd.write_bytes(ccd.read_bytes().replace(b'Control=0x00', b'Control=0x02'))

    cue = tmp_path / 'out.cue'
    GenericCUE.convert(GenericCCD(ccd), cue)
    assert b'  TRACK 02 AUDIO\n    FLAGS DCP\n' in cue.read_bytes()
    with (tmp_path / 'out.sbi').open('rb') as sbi:
        assert parse_sbi(sbi) == {5: modified}

    chd = tmp_path / 'ccd.chd'
    GenericCHD.convert(GenericCCD(ccd), chd)
    source = GenericCHD(chd)._disc_source
    assert source is not None
    tracks = source.tracks
    subchannels = [track.subchannel for track in tracks]
    assert subchannels[0] is not None and subchannels[1] is not None
    assert subchannels[0].read() + subchannels[1].read() == channels_to_interleaved(sub)

    # A CHD without control flags in its metadata still records them in its subchannel data.
    again = tmp_path / 'again' / 'out.cue'
    again.parent.mkdir()
    GenericCUE.convert(GenericCHD(chd), again)
    assert b'    FLAGS DCP\n' in again.read_bytes()
    assert (again.parent / 'out.sbi').read_bytes() == (tmp_path / 'out.sbi').read_bytes()

    # CUE and SBI files synthesize the same subchannel data, apart from the CRC of replaced frames.
    synthesized = tmp_path / 'synthesized.chd'
    GenericCHD.convert(GenericCUE(cue), synthesized)
    source = GenericCHD(synthesized)._disc_source
    assert source is not None
    tracks = source.tracks
    subchannels = [track.subchannel for track in tracks]
    assert subchannels[0] is not None and subchannels[1] is not None
    replaced = modified + bytes(value ^ 0xFF for value in q_crc(modified))
    expected = b''.join(bytes(12) + frame + bytes(72) for frame in (*frames[:5], replaced))
    assert subchannels[0].read() + subchannels[1].read() == channels_to_interleaved(expected)


def test_cue_output_without_subchannels(tmp_path: Path) -> None:
    '''CUE output MUST NOT write an SBI file for tracks without subchannel data.'''
    ccd = write_ccd(tmp_path, (DescriptorTrack(number=1, mode='MODE1', data=b'\x01' * 2352, lba=0),))
    cue = tmp_path / 'out.cue'
    GenericCUE.convert(GenericCCD(ccd), cue)
    assert not (tmp_path / 'out.sbi').exists()
    assert b'FLAGS' not in cue.read_bytes()


def test_mds_flags(tmp_path: Path) -> None:
    '''CUE output MUST write the control field of MDS tracks as FLAGS.'''
    mds = write_mds(tmp_path, (
        DescriptorTrack(number=1, mode='MODE1', data=b'\x01' * 2352, lba=0),
        DescriptorTrack(number=2, mode='AUDIO', data=b'\x02' * 2352, lba=1, control=0x2),
    ))
    cue = tmp_path / 'out.cue'
    GenericCUE.convert(GenericMDS(mds), cue)
    assert b'  TRACK 02 AUDIO\n    FLAGS DCP\n' in cue.read_bytes()
    assert not (tmp_path / 'out.sbi').exists()


@pytest.mark.parametrize('layout', ('multi-track', 'postgap'))
def test_dvd_chd_rejects_cd_track_layout(tmp_path: Path, layout: str) -> None:
    from frit.core.rom.optical.convert import _convert

    tracks = [('MODE1/2048', b'A' * 4096)]
    if layout == 'multi-track':
        tracks.append(('AUDIO', bytes(2352)))
    cue = write_cue(tmp_path, tracks)
    if layout == 'postgap':
        with cue.open('a', encoding='ascii') as file:
            file.write('    POSTGAP 00:00:01\n')
    target = tmp_path / 'disc.chd'
    with pytest.raises(InvalidFormat, match='requires one data track starting at LBA 0'):
        _convert(GenericCUE(cue), target, destination='chd-dvd', plugin_id='sony_ps2')
    assert not target.exists()


def test_chd_writer_failure_discards_partial_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from frit.core.rom.optical import convert

    cue = write_cue(tmp_path, [('MODE1/2048', b'A' * 4096)])

    def fail(output: BinaryIO, *_args: object, **_kwargs: object) -> None:
        output.write(b'partial CHD')
        raise ValueError('incompatible track')

    monkeypatch.setattr(convert, 'write_cd_chd', fail)
    target = tmp_path / 'disc.chd'
    with pytest.raises(InvalidFormat, match='incompatible track'):
        convert._convert(GenericCUE(cue), target, destination='chd-cd')
    assert not target.exists()


@pytest.mark.parametrize('destination', ('chd-cd', 'chd-dvd'))
def test_chd_rejects_partial_sector(tmp_path: Path, destination: str) -> None:
    from frit.core.rom.optical.convert import _convert

    source = tmp_path / 'disc.iso'
    source.write_bytes(build_iso9660({'HELLO.TXT': b'payload'}) + b'\0')
    target = tmp_path / 'disc.chd'
    with pytest.raises(InvalidFormat, match='whole number of 2048-byte sectors'):
        _convert(GenericISO9660(source), target, destination=destination)
    assert not target.exists()


def test_chd_rejects_separate_subcodes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from frit.core.rom.optical.convert import _convert

    cue = write_cue(tmp_path, [('MODE1/2048', b'A' * 4096)])
    monkeypatch.setattr(GenericCUE, '_has_subcodes', property(lambda _rom: True))
    target = tmp_path / 'disc.chd'
    with pytest.raises(InvalidFormat, match='does not preserve subcode data'):
        _convert(GenericCUE(cue), target, destination='chd-cd')
    assert not target.exists()
