# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for ROM byte-size constraints, including copier-header alignment offsets, ROM file wrappers, and ROM format matching.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'bz2',
    'dataclasses',
    'frit.core.file',
    'frit.core.file.node',
    'frit.core.file.patch.ips',
    'frit.core.formats.atari.a2600',
    'frit.core.formats.sega.sms',
    'frit.core.types.format',
    'frit.core.registry',
    'frit.core.rom',
    'frit.core.rom.base',
    'frit.core.rom.flat',
    'frit.core.rom.exceptions',
    'gzip',
    'io',
    'lzma',
    'pytest',
    'tests.helpers',
    'typing',
    'zipfile',
)

import bz2
import gzip
import lzma

from dataclasses import replace
from io import BytesIO
from typing import TYPE_CHECKING, cast
from zipfile import ZipFile

import pytest

from frit.core.file import file_source, open_file
from frit.core.file.node import Archive, CompressedFile
from frit.core.file.patch.ips import IPSPatch
from frit.core.formats.atari.a2600 import Atari2600
from frit.core.formats.sega.sms import SMSModern
from frit.core.registry import FORMAT_REGISTRY
from frit.core.rom import flat
from frit.core.rom.base import FileSizeConstraint, ROMFile
from frit.core.rom.exceptions import ROMTooSmall
from frit.core.types.format import FormatMatch

from ...helpers import ambiguous_archive

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final


@pytest.mark.parametrize('value, expected', (
    (0x200, True),
    (0x2200, True),
    (0x4200, True),
    (0x2000, False),
    (0x201, False),
    (0, False),
    (-1, False),
    (0x6200, False),
    ('0x2200', False),
    (None, False),
))
def test_file_size_alignment_offset(value: int | str | None, expected: bool) -> None:
    '''Constraints MUST apply alignment to payload size while checking bounds on total file size.'''
    constraint = FileSizeConstraint(minimum=0x200, maximum=0x4200, alignment=0x2000, alignment_offset=0x200)
    assert (value in constraint) is expected


@pytest.mark.parametrize('value, expected', ((0, True), (0x2000, True), (0x4000, True), (0x200, False)))
def test_file_size_without_offset(value: int, expected: bool) -> None:
    '''An omitted alignment offset MUST preserve ordinary size alignment.'''
    constraint = FileSizeConstraint(minimum=0, maximum=0x4000, alignment=0x2000)
    assert (value in constraint) is expected


DATA: Final = bytes(range(0x40))


def region(start: int = 0x10, size: int = 0x10) -> ROMFile:
    return ROMFile(file=BytesIO(DATA), name='region', start=start, size=size)


@pytest.mark.parametrize('size', (-1, None))
def test_region_read_all(size: int | None) -> None:
    '''Unbounded reads MUST stop at the end of the region.'''
    part = region()
    assert part.read(cast(int, size)) == DATA[0x10:0x20]
    assert part.tell() == 0x10
    assert part.read() == b''


def test_region_bounded_reads() -> None:
    '''Sized reads MUST NOT extend past the region, including after seeking past its end.'''
    part = region()
    part.seek(0xc)
    assert part.read(8) == DATA[0x1c:0x20]
    assert part.tell() == 0x10
    assert part.read(1) == b''
    assert part.seek(0x20) == 0x20
    assert part.read() == b''
    assert part.read(4) == b''
    assert part.tell() == 0x20
    part.seek(0)
    assert part.read(0) == b''
    assert part.read(2) == DATA[0x10:0x12]


def test_region_truncated() -> None:
    '''A region extending past the end of the file MUST end with the file.'''
    part = region(0x38, 0x10)
    assert part.size == 8
    assert part.read() == DATA[0x38:]

    with pytest.raises(ROMTooSmall):
        region(0x40, 1)


def test_region_seek() -> None:
    '''Seeks MUST support every origin and reject negative positions without moving.'''
    part = region()
    assert part.seek(4) == 4
    assert part.seek(2, 1) == 6
    assert part.seek(-4, 2) == 0xc
    assert part.read() == DATA[0x1c:0x20]

    for offset, whence in ((-1, 0), (-0x11, 1), (-0x11, 2)):
        with pytest.raises(ValueError):
            part.seek(offset, whence)

        assert part.tell() == 0x10

    with pytest.raises(ValueError):
        part.seek(0, 3)


@pytest.mark.parametrize('start, size', ((-1, 4), (0, -2)))
def test_region_invalid(start: int, size: int) -> None:
    '''Negative region bounds MUST be rejected.'''
    with pytest.raises(ValueError):
        region(start, size)


def test_file_default_size_and_start() -> None:
    '''Omitted start and size MUST default to 0 and whole file size.'''
    part = ROMFile(file=BytesIO(DATA), name='file')
    assert part.size == len(DATA)
    assert part.read() == DATA

    part_slice = ROMFile(file=BytesIO(DATA), name='file', start=0x10)
    assert part_slice.size == len(DATA) - 0x10
    assert part_slice.read() == DATA[0x10:]


def test_region_preserves_position() -> None:
    '''Construction MUST NOT move the underlying file.'''
    stream = BytesIO(DATA)
    stream.seek(5)
    part = ROMFile(file=stream, name='header', start=0, size=0x10)
    assert stream.tell() == 5
    assert part.name == 'header'
    assert part.size == 0x10


def test_file_seek() -> None:
    '''ROMFile seeks MUST support every origin and reject negative positions without moving.'''
    part = ROMFile(file=BytesIO(DATA), name='file')
    assert part.seek(4) == 4
    assert part.seek(2, 1) == 6
    assert part.seek(-4, 2) == 0x3c
    assert part.read() == DATA[0x3c:]
    assert part.seek(0x50) == 0x50
    assert part.read() == b''

    for offset, whence in ((-1, 0), (-0x51, 1), (-0x41, 2)):
        with pytest.raises(ValueError):
            part.seek(offset, whence)

        assert part.tell() == 0x50

    with pytest.raises(ValueError):
        part.seek(0, 3)

    part.seek(0)
    assert part.read(2) == DATA[:2]


def test_file_preserves_position() -> None:
    '''ROMFile construction MUST NOT move the underlying file.'''
    stream = BytesIO(DATA)
    stream.seek(5)
    part = ROMFile(file=stream, name='file')
    assert stream.tell() == 5
    assert part.name == 'file'
    assert part.size == len(DATA)
    assert part.tell() == 0


def test_match_archive_without_default_member(
    get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Archives without a default member are UNDETECTABLE for every ROM format, without opening any member.'''
    path = ambiguous_archive(get_test_data, tmp_path)

    def fail(*args: object, **kwargs: object) -> None:
        raise AssertionError('Archive opened')

    monkeypatch.setattr(Archive, 'open', fail)

    assert FORMAT_REGISTRY['nintendo-entertainment-system-ines'].file_match(path) == FormatMatch.UNDETECTABLE
    assert {match for _, match in FORMAT_REGISTRY.detect_format(path, return_all=True)} == {FormatMatch.UNDETECTABLE}


def test_match_archive_with_default_member(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Archives with a default member are matched against the contents of that member.'''
    path = tmp_path / 'rom.zip'

    with ZipFile(path, 'w') as archive:
        archive.write(get_test_data('240pee.nes'), '240pee.nes')

    assert FORMAT_REGISTRY['nintendo-entertainment-system-ines'].file_match(path) == FormatMatch.FULL_MATCH


@pytest.mark.parametrize('name', ('game.nes', 'GAME.NES', 'Game.Nes'))
def test_match_extension_case_insensitive(name: str, get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''ROM extensions MUST match regardless of case, for plain files and archive members.'''
    data = get_test_data('240pee.nes').read_bytes()
    ines = FORMAT_REGISTRY['nintendo-entertainment-system-ines']
    path = tmp_path / name
    path.write_bytes(data)
    archive = tmp_path / 'rom.zip'

    with ZipFile(archive, 'w') as zf:
        zf.writestr(name, data)

    assert ines.file_match(path) == FormatMatch.FULL_MATCH
    assert ines.file_match(archive) == FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.extension_match(name)


@pytest.mark.parametrize('patched_first', (False, True))
def test_match_file_objects_with_patches(patched_first: bool, get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Patched and unpatched views of the same path MUST be matched against their own contents.'''
    data = get_test_data('240pee.nes').read_bytes()
    damaged = b'XXXX' + data[0x4:]
    path = tmp_path / 'game.nes'
    path.write_bytes(damaged)
    patch = tmp_path / 'restore.ips'
    patch.write_bytes(IPSPatch.generate(BytesIO(damaged), BytesIO(data)))
    ines = FORMAT_REGISTRY['nintendo-entertainment-system-ines']
    order = ((True, False) if patched_first else (False, True))
    results = {}

    for patched in order:
        with open_file(path, patches=(patch,) if patched else ()) as info:
            results[patched] = ines.file_match(info)

    assert results[True] == FormatMatch.FULL_MATCH
    assert results[False] < FormatMatch.FULL_MATCH


@pytest.mark.parametrize('name, expected', (
    ('Legend of No-Intro, The (USA) (Beta).nes', {'filename_format': 'no-intro', 'development_status': 'Beta'}),
    ('game.nes', None),
))
def test_info_filename(name: str, expected: dict[str, object] | None, get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''ROM info MUST include the parsed file name information, or None if the name matches no naming format.'''
    path = tmp_path / name
    path.write_bytes(get_test_data('240pee.nes').read_bytes())
    filename = cast(dict[str, object] | None, FORMAT_REGISTRY['nintendo-entertainment-system-ines'](path).info['filename'])

    if expected is None:
        assert filename is None
    else:
        assert filename is not None
        assert expected.items() <= filename.items()


@pytest.mark.parametrize('name, member, expected', (
    ('game.a26', None, FormatMatch.EXTENSION_MATCH),
    ('game.bin', None, FormatMatch.POSSIBLE_MATCH),
    ('game.sms', None, FormatMatch.NO_MATCH),
    ('game.zip', 'game.a26', FormatMatch.EXTENSION_MATCH),
    ('game.zip', 'game.sms', FormatMatch.NO_MATCH),
))
def test_extension_checked_without_opening(
    name: str, member: str | None, expected: FormatMatch, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''The base format check MUST determine the extension match without opening the file.'''
    path = tmp_path / name

    if member is None:
        path.write_bytes(b'\0' * 4096)
    else:
        with ZipFile(path, 'w') as archive:
            archive.writestr(member, b'\0' * 4096)

    def fail(*args: object, **kwargs: object) -> None:
        raise AssertionError('file opened during extension check')

    monkeypatch.setattr(flat, 'open_file', fail)
    assert super(flat.FlatROM, Atari2600)._match_format(path) == expected


@pytest.mark.parametrize('name, member, expected', (
    ('game.zzq.zzx', None, FormatMatch.EXTENSION_MATCH),
    ('GAME.ZZQ.ZZX', None, FormatMatch.EXTENSION_MATCH),
    ('game.zzx', None, FormatMatch.NO_MATCH),
    ('game.zzq', None, FormatMatch.NO_MATCH),
    ('.zzq.zzx', None, FormatMatch.NO_MATCH),
    ('game.zip', 'game.zzq.zzx', FormatMatch.EXTENSION_MATCH),
    ('game.zip', 'game.zzx', FormatMatch.NO_MATCH),
))
def test_match_multiple_part_extension(
    name: str, member: str | None, expected: FormatMatch, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Extensions of more than one part MUST only match names that end with all of their parts.'''
    monkeypatch.setattr(Atari2600, 'META', replace(Atari2600.META, file_extensions=frozenset({'.zzq.zzx'})))
    path = tmp_path / name

    if member is None:
        path.write_bytes(b'\0' * 4096)
    else:
        with ZipFile(path, 'w') as archive:
            archive.writestr(member, b'\0' * 4096)

    assert super(flat.FlatROM, Atari2600)._match_format(path) == expected
    assert FORMAT_REGISTRY.extension_match(name if member is None else member) is (expected == FormatMatch.EXTENSION_MATCH)


@pytest.mark.parametrize('extensions, expected', (
    (frozenset({'.bin'}), FormatMatch.POSSIBLE_MATCH),
    (frozenset({'.bin', '.a26'}), FormatMatch.POSSIBLE_MATCH),
    (frozenset({'.rom.bin'}), FormatMatch.EXTENSION_MATCH),
    (frozenset({'.a26'}), FormatMatch.NO_MATCH),
))
def test_match_bin_extension(extensions: frozenset[str], expected: FormatMatch, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Only the bare `.bin` extension MUST be reduced to a possible match.'''
    monkeypatch.setattr(Atari2600, 'META', replace(Atari2600.META, file_extensions=extensions))
    path = tmp_path / 'game.rom.bin'
    path.write_bytes(b'\0' * 4096)
    assert super(flat.FlatROM, Atari2600)._match_format(path) == expected


def test_extension_checked_from_open_file(tmp_path: Path) -> None:
    '''The base format check MUST still use the extension of an already opened file.'''
    path = tmp_path / 'game.zip'

    with ZipFile(path, 'w') as archive:
        archive.writestr('game.a26', b'\0' * 4096)

    with open_file(path) as file:
        assert super(flat.FlatROM, Atari2600)._match_format(file) == FormatMatch.EXTENSION_MATCH
        assert super(flat.FlatROM, SMSModern)._match_format(file) == FormatMatch.NO_MATCH


def test_rom_file_data_source(tmp_path: Path) -> None:
    '''A ROMFile MUST share the source of an open_file() result when exposing the full file, and regions and other files MUST have no source.'''
    path = tmp_path / 'game.bin'
    path.write_bytes(b'abcdefgh')

    with open_file(path) as info:
        rom_file = ROMFile(file=info.file, name='game')
        assert rom_file.data_source == file_source(info.file)
        assert file_source(rom_file) == file_source(info.file)
        assert file_source(ROMFile(file=info.file, name='part', start=2, size=4)) is None

    assert ROMFile(file=BytesIO(b'abcd'), name='plain').data_source is None


@pytest.mark.parametrize('suffix, compress', (
    ('.gz', gzip.compress),
    ('.bz2', bz2.compress),
    ('.xz', lzma.compress),
))
@pytest.mark.parametrize('name, expected', (
    ('game.a26', FormatMatch.EXTENSION_MATCH),
    ('GAME.A26', FormatMatch.EXTENSION_MATCH),
    ('game.bin', FormatMatch.POSSIBLE_MATCH),
    ('game.sms', FormatMatch.NO_MATCH),
    ('game', FormatMatch.NO_MATCH),
))
def test_match_compressed_file_strips_extension(
    suffix: str, compress: Callable[[bytes], bytes], name: str, expected: FormatMatch, tmp_path: Path,
) -> None:
    '''The extension check MUST be performed on the name of a compressed file with its compression extension removed.'''
    path = tmp_path / f'{name}{suffix}'
    path.write_bytes(compress(b'\0' * 4096))

    with open_file(path) as file:
        assert isinstance(file.node, CompressedFile)
        assert super(flat.FlatROM, Atari2600)._match_format(file) == expected

    assert super(flat.FlatROM, Atari2600)._match_format(path) == expected


def test_match_compressed_file_only_strips_outermost_extension(tmp_path: Path) -> None:
    '''Only the compression extension MUST be removed, so a ROM extension left in the middle of the name does not match.'''
    path = tmp_path / 'game.a26.sms.gz'
    path.write_bytes(gzip.compress(b'\0' * 4096))

    assert super(flat.FlatROM, Atari2600)._match_format(path) == FormatMatch.NO_MATCH


def test_meta_info() -> None:
    info = FORMAT_REGISTRY.formats['atari-7800-a78'].META.info

    assert info['platform'] == 'Atari 7800'
    assert info['multi_file'] is False
    assert info['supports_softpatching'] is True
    assert info['convertible_to'] == frozenset({'atari-7800-raw'})
    assert info['convertible_from'] == frozenset()


@pytest.mark.parametrize('fmt, expected', (
    ('atari-7800-raw', frozenset()),
    ('nintendo-entertainment-system-tnes', frozenset({
        'nintendo-entertainment-system-ines',
        'nintendo-entertainment-system-nes2.0',
        'nintendo-entertainment-system-raw',
    })),
))
def test_meta_info_convertible_to(fmt: str, expected: frozenset[str]) -> None:
    assert FORMAT_REGISTRY.formats[fmt].META.info['convertible_to'] == expected


@pytest.mark.parametrize('fmt, expected', (
    ('atari-7800-raw', frozenset({'atari-7800-a78'})),
    ('nintendo-entertainment-system-tnes', frozenset({'nintendo-entertainment-system-raw'})),
))
def test_meta_info_convertible_from(fmt: str, expected: frozenset[str]) -> None:
    assert FORMAT_REGISTRY.formats[fmt].META.info['convertible_from'] == expected
