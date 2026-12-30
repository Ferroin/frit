# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for hashing unrecognized files.'''

import hashlib

from io import BytesIO
from typing import TYPE_CHECKING
from zipfile import ZipFile

import pytest

from frit.core.file import open_file
from frit.core.file.node import Archive, get_node
from frit.core.file.patch.ips import IPSPatch
from frit.core.formats.fallback.raw import UnknownRaw
from frit.core.formats.nintendo.nes import iNES
from frit.core.registry import FORMAT_REGISTRY
from frit.core.rom.exceptions import ROMTooSmall
from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.upstream_ids import check_ids, check_libretro_id

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize('content', (b'', b'arbitrary data'))
def test_raw_file(content: bytes, tmp_path: Path) -> None:
    '''The fallback MUST match and hash extensionless files, including empty files.'''
    source = tmp_path / 'source'
    source.write_bytes(content)
    assert UnknownRaw.file_match(source) is FormatMatch.POSSIBLE_MATCH
    assert UnknownRaw.file_match(open_file(source)) is FormatMatch.POSSIBLE_MATCH
    assert FORMAT_REGISTRY.detect_format(source, formats=('unknown-raw',)) == [(UnknownRaw, FormatMatch.POSSIBLE_MATCH)]
    assert not FORMAT_REGISTRY.detect_format(source)
    assert FORMAT_REGISTRY.detect_format(source, last_resort=True) == [(UnknownRaw, FormatMatch.POSSIBLE_MATCH)]
    digest = hashlib.sha1(content, usedforsecurity=False).hexdigest()
    report = UnknownRaw(source).serializable_info_with_hashes(('sha1',))
    assert isinstance(report, dict)
    hashes = report['hashes']
    assert isinstance(hashes, dict)
    assert hashes['sha1'] == digest
    assert UnknownRaw.file_match(tmp_path) is FormatMatch.INVALID

    if not content:
        with pytest.raises(ROMTooSmall):
            iNES(source)


def test_raw_patches(tmp_path: Path) -> None:
    '''The raw part MUST preserve stored bytes when a softpatch is applied.'''
    source = tmp_path / 'source.unknown'
    source.write_bytes(b'old')
    patch = source.with_suffix('.ips')
    patch.write_bytes(IPSPatch.generate(BytesIO(b'old'), BytesIO(b'new')))
    rom = UnknownRaw(source, autopatch=True)
    assert rom['raw'].read() == b'old'
    assert rom['data'].read() == b'new'


@pytest.mark.parametrize('name', ('..', '../..', '/.', '.'))
def test_raw_archive_member_without_path(name: str, tmp_path: Path) -> None:
    '''An archive with only a member that no path refers to MUST NOT match, and MUST be rejected like other unusable ones.'''
    source = tmp_path / 'archive.zip'
    with ZipFile(source, 'w') as archive:
        archive.writestr(name, b'data')

    node = get_node(source)
    assert isinstance(node, Archive)
    assert UnknownRaw.file_match(source) is FormatMatch.UNDETECTABLE
    assert not FORMAT_REGISTRY.archive_candidates(UnknownRaw, node)
    assert not FORMAT_REGISTRY.archive_candidates(iNES, node, ignore_extensions=True)
    with pytest.raises(InvalidFormat):
        UnknownRaw(source)


@pytest.mark.parametrize('extra_file', (False, True))
def test_raw_archive(extra_file: bool, tmp_path: Path) -> None:
    '''Only a lone non-directory member can be detected and loaded as raw.'''
    source = tmp_path / 'archive.zip'
    with ZipFile(source, 'w') as archive:
        archive.writestr('folder/', b'')
        archive.writestr('folder/readme.txt', b'data')
        if extra_file:
            archive.writestr('second', b'other')

    match = FormatMatch.UNDETECTABLE if extra_file else FormatMatch.POSSIBLE_MATCH
    assert UnknownRaw.file_match(source) is match
    for return_all in (False, True):
        assert FORMAT_REGISTRY.detect_format(
            source, formats=('unknown-raw',), return_all=return_all,
        ) == [(UnknownRaw, match)]
    node = get_node(source)
    assert isinstance(node, Archive)
    assert FORMAT_REGISTRY.archive_candidates(UnknownRaw, node) == (() if extra_file else ('folder/readme.txt',))
    if extra_file:
        assert UnknownRaw not in {
            fmt for fmt, _ in FORMAT_REGISTRY.detect_format(source, last_resort=True, return_all=True)
        }
        with pytest.raises(InvalidFormat):
            UnknownRaw(source)
    else:
        assert UnknownRaw(source)['raw'].read() == b'data'


@pytest.mark.parametrize('name', ('file', 'file.xyz', 'file.bin', 'file.img', 'file.3DS', 'file.pbp', 'file.xex'))
def test_raw_libretro_id(name: str, tmp_path: Path) -> None:
    '''RetroArch identifies files by the CRC32 of the file, also those of other kinds that it finds no serial number in.'''
    path = tmp_path / name
    path.write_bytes(b'arbitrary data')
    check_ids(UnknownRaw(path), b'arbitrary data')


@pytest.mark.parametrize('suffix', (
    '7z', 'apk', 'bz2', 'chd', 'ciso', 'cue', 'gdi', 'ISO', 'lutro', 'rar', 'rvz', 'wbfs', 'wia', 'wua', 'wud', 'wux', 'xiso', 'zar', 'zip', 'zst',
))
def test_raw_libretro_id_missing(suffix: str, tmp_path: Path) -> None:
    '''RetroArch never uses the CRC32 of files with the extension of an archive or of an image it reads.'''
    path = tmp_path / f'file.{suffix}'
    path.write_bytes(b'arbitrary data')
    check_libretro_id(UnknownRaw(path), None)
