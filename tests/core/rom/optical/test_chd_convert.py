# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for optical-to-CHD conversion and CHD plugin configuration options.'''

from typing import TYPE_CHECKING

import pytest

from frit.core._chd_plugin import CHDCDPluginConfig, CHDDVDPluginConfig, CHDPluginConfig
from frit.core.formats import REGISTRY
from frit.core.formats.fallback.disc import GenericCCD, GenericCHD, GenericCUE, GenericISO9660, GenericMDS
from frit.core.formats.media.bd import BDVideoCHD, BDVideoCHDCD
from frit.core.formats.media.dvd import DVDVideoCHD, DVDVideoCHDCD
from frit.core.formats.media.sacd import SACDCHD, SACDCHDCD
from frit.core.formats.media.umd import UMDVideoCHD, UMDVideoCHDCD
from frit.core.formats.sega.dreamcast import DreamcastCHD, DreamcastGDI
from frit.core.formats.sony.ps2 import PlayStation2CHD, PlayStation2CHDCD
from frit.core.formats.sony.psp import PSPCHD, PSPCHDCD
from frit.core.plugin import PLUGIN_MANAGER
from frit.core.types.format import InvalidFormat
from tests.core.formats.media._builder import build_iso9660, write_cue
from tests.disc_descriptors import DescriptorTrack, write_ccd, write_mds

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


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


def test_chd_plugin_config_validation_and_reload(tmp_path: Path) -> None:
    '''CHD plugin config options MUST validate inputs and control conversion output.'''
    with pytest.raises(TypeError, match='sequence'):
        CHDCDPluginConfig(chd_cd_compression='cdlz')
    with pytest.raises(ValueError, match='Unknown'):
        CHDCDPluginConfig(chd_cd_compression=('nope',))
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

    PLUGIN_MANAGER.reload_plugin(
        'frit.core.formats',
        'fallback_disc',
        {'chd_dvd_compression': ['zstd'], 'chd_dvd_hunk_size': 8192},
    )
    try:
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
    finally:
        PLUGIN_MANAGER.reload_plugin('frit.core.formats', 'fallback_disc', {})
