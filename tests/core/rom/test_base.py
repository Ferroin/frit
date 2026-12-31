# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for ROM byte-size constraints, including copier-header alignment offsets, ROM file wrappers, and ROM format matching.'''

import bz2
import gzip
import lzma

from typing import TYPE_CHECKING, Any, cast
lazy from dataclasses import replace
lazy from io import BytesIO
lazy from pathlib import Path
lazy from zipfile import ZipFile

import pytest

from frit.core.rom.base import (
    ROM,
    AuxiliaryFile,
    AuxiliaryRole,
    FileSizeConstraint,
    ROMFile,
    ROMMedia,
    ROMPart,
    ROMView,
    ROMViewRole,
    ViewDerivation,
)
from frit.core.rom.hash import LibRetroCRC, RAFullMD5
from frit.core.types.format import FormatMatch, InvalidFormat
lazy import frit.core.rom as rom_package

lazy from frit.core.file import file_source, open_file
lazy from frit.core.file.container.zip import Zip
lazy from frit.core.file.node import Archive, CompressedFile, get_node
lazy from frit.core.file.patch import get_autopatches
lazy from frit.core.file.patch.ips import IPSPatch
lazy from frit.core.formats.atari.a2600 import Atari2600
lazy from frit.core.formats.sega.sms import SMSModern
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom import flat
lazy from frit.core.rom.exceptions import ROMTooSmall

lazy from ...helpers import LockCheckedStream, ambiguous_archive, undetectable_archive

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final, Self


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


def test_single_file_format_rejects_archive(tmp_path: Path, get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''Single-file formats MUST report archives as UNDETECTABLE without opening any member, even with a single member.'''
    path = tmp_path / 'rom.zip'

    with ZipFile(path, 'w') as archive:
        archive.write(get_test_data('240pee.nes'), '240pee.nes')

    def fail(*args: object, **kwargs: object) -> None:
        raise AssertionError('Archive member opened')

    monkeypatch.setattr(Zip, 'open_member', fail)

    assert FORMAT_REGISTRY['nintendo-entertainment-system-ines'].file_match(path) == FormatMatch.UNDETECTABLE


def test_detect_format_scans_archive(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Detection MUST report the strongest match among the archive members for each single-file format.'''
    path = ambiguous_archive(get_test_data, tmp_path)
    members = (path / '240pee.nes', path / 'gb240p.gb')
    results = dict(FORMAT_REGISTRY.detect_format(path, return_all=True))

    for fmt, match in results.items():
        if not fmt.META.multi_file:
            assert match == max(fmt.file_match(member) for member in members), fmt.META.id

    expected = {result for member in members for result in FORMAT_REGISTRY.detect_format(member)}
    assert set(FORMAT_REGISTRY.detect_format(path)) == expected
    assert {match for _, match in expected} == {FormatMatch.FULL_MATCH}


def test_instantiate_archive(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Single-file formats instantiated with an archive MUST load the member that matches them best.'''
    path = ambiguous_archive(get_test_data, tmp_path)
    rom = FORMAT_REGISTRY['nintendo-entertainment-system-ines'](path)

    assert rom.path == path / '240pee.nes'
    [(gameboy, _)] = FORMAT_REGISTRY.detect_format(path / 'gb240p.gb')
    assert gameboy(path).path == path / 'gb240p.gb'


def test_instantiate_archive_prefers_first_listed(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Members that match equally well MUST be resolved in favor of the one listed first, not the one checked first.'''
    path = tmp_path / 'roms.zip'

    with ZipFile(path, 'w') as archive:
        archive.write(get_test_data('240pee.nes'), 'deep/first.nes')
        archive.write(get_test_data('240pee.nes'), 'second.nes')

    fmt = cast('type[ROM]', FORMAT_REGISTRY['nintendo-entertainment-system-ines'])

    assert FORMAT_REGISTRY.archive_candidates(fmt, cast(Archive, get_node(path))) == ('second.nes', 'deep/first.nes')
    assert fmt(path).path == path / 'deep' / 'first.nes'


def test_archive_drive_letters(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''ROMs MUST be detected and loaded from members with names that look like they start with a drive letter.'''
    path = tmp_path / 'rom.zip'

    with ZipFile(path, 'w') as archive:
        archive.writestr('x:y.nes', get_test_data('240pee.nes').read_bytes())

    detected = FORMAT_REGISTRY.detect_format(path)
    assert detected == FORMAT_REGISTRY.detect_format(get_test_data('240pee.nes'))
    (fmt, match), = detected
    assert match == FormatMatch.FULL_MATCH
    rom = fmt(path)
    assert rom.path == Path(f'{path}/x:y.nes')
    assert rom.hashes['sha1'] == fmt(get_test_data('240pee.nes')).hashes['sha1']


def test_archive_rooted_member(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''ROMs MUST be loaded from members named by an absolute path, and not from the file on the host at that path.'''
    host = tmp_path / 'host.nes'
    host.write_bytes(b'host')
    path = tmp_path / 'rom.zip'

    with ZipFile(path, 'w') as archive:
        archive.writestr(f'/{host.as_posix().lstrip("/")}', get_test_data('240pee.nes').read_bytes())

    detected = FORMAT_REGISTRY.detect_format(path)
    assert detected == FORMAT_REGISTRY.detect_format(get_test_data('240pee.nes'))
    rom = detected[0][0](path)
    assert rom.path.is_relative_to(path)
    assert rom.hashes['sha1'] == detected[0][0](get_test_data('240pee.nes')).hashes['sha1']


@pytest.mark.parametrize('folder', ('', 'x:/', 'dir/'))
def test_archive_sheet_drive_letters(folder: str, tmp_path: Path) -> None:
    '''A sheet in an archive MUST find files in the archive with names that look like they start with a drive letter.'''
    path = tmp_path / 'disc.zip'

    with ZipFile(path, 'w') as archive:
        archive.writestr(f'{folder}x:y.cue', 'FILE "x:y.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n')
        archive.writestr(f'{folder}x:y.bin', bytes(2352))

    fmt = cast('type[ROM]', FORMAT_REGISTRY['sony-playstation-1-cue'])
    assert fmt.file_match(path) != FormatMatch.UNDETECTABLE
    rom = cast('type[ROM]', FORMAT_REGISTRY['unknown-cue'])(path)
    assert (rom.primary_path, *rom.secondary_paths) == tuple(Path(f'{path}/{folder}x:y.{ending}') for ending in ('cue', 'bin'))


def test_archive_sheet_parent_components(tmp_path: Path) -> None:
    '''The paths of the files of a sheet MUST be within its archive, even if the names of the members have `..` components.'''
    (tmp_path / 'track.bin').write_bytes(b'\x02' * 2352)
    path = tmp_path / 'disc.zip'

    with ZipFile(path, 'w') as archive:
        archive.writestr('../disc.cue', 'FILE "track.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n')
        archive.writestr('../track.bin', b'\x01' * 2352)

    rom = cast('type[ROM]', FORMAT_REGISTRY['unknown-cue'])(path)
    assert (rom.primary_path, *rom.secondary_paths) == (path / 'disc.cue', path / 'track.bin')
    assert rom['track01'].read(4) == b'\x01' * 4


@pytest.mark.parametrize(('reference', 'member'), (
    ('../tracks/t.bin', 'tracks/t.bin'), ('../../../host.bin', 'host.bin'), ('../../../host.bin', None), ('{}/host.bin', None),
    ('{}/host.bin', 'host.bin'),
))
def test_archive_sheet_confined(reference: str, member: str | None, tmp_path: Path) -> None:
    '''A sheet in an archive MUST find files above its folder, but MUST NOT refer to files outside of the archive.'''
    (tmp_path / 'host.bin').write_bytes(b'\x02' * 2352)
    path = tmp_path / 'disc.zip'
    absolute = '{}' in reference

    with ZipFile(path, 'w') as archive:
        name = reference.format(tmp_path)
        archive.writestr('sheet/disc.cue', f'FILE "{name}" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n')
        if member is not None:
            archive.writestr(member, b'\x01' * 2352)

    fmt = cast('type[ROM]', FORMAT_REGISTRY['unknown-cue'])

    if member is None or absolute:
        with pytest.raises(InvalidFormat):
            fmt(path)
        return

    rom = fmt(path)
    assert rom.secondary_paths == (path / member,)
    assert rom['track01'].read(4) == b'\x01' * 4


@pytest.mark.parametrize('fmt', ('nintendo-entertainment-system-ines', 'sony-playstation-1-cue'))
def test_instantiate_archive_without_member(fmt: str, tmp_path: Path) -> None:
    '''Instantiating a format with an archive that holds no usable member MUST raise InvalidFormat.'''
    path = undetectable_archive(tmp_path)

    if fmt.endswith('-ines'):
        path = tmp_path / 'readme.zip'

        with ZipFile(path, 'w') as archive:
            archive.writestr('readme.txt', b'text')

    with pytest.raises(InvalidFormat):
        FORMAT_REGISTRY[fmt](path)


def test_multi_file_format_checks_primary_member(tmp_path: Path) -> None:
    '''Multi-file formats MUST check the only member with their extension, and report archives without one as UNDETECTABLE.'''
    fmt = FORMAT_REGISTRY['sony-playstation-1-cue']
    path = undetectable_archive(tmp_path)

    assert fmt.file_match(path) == FormatMatch.UNDETECTABLE

    single = tmp_path / 'single.zip'

    with ZipFile(single, 'w') as archive:
        archive.writestr('dir/', b'')
        archive.writestr('disc.cue', b'')

    assert fmt.file_match(single) == fmt.file_match(single / 'disc.cue')


def test_compound_format_scans_archive(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Compound ROM formats MUST check and load archives as format detection does.'''
    path = ambiguous_archive(get_test_data, tmp_path)
    fmt = FORMAT_REGISTRY['nintendo-entertainment-system']

    assert fmt.file_match(path) == FormatMatch.FULL_MATCH
    assert fmt(path).path == path / '240pee.nes'


def test_instantiate_unresolved_path(tmp_path: Path) -> None:
    '''ROM types instantiated without a Path MUST receive their arguments unchanged.'''
    class Unregistered(ROM, base=True):
        __slots__ = ()

        @property
        def _hash_data(self: Self) -> ROMPart:
            raise NotImplementedError

    assert Unregistered(cast('Path', 'game.nes')).path == 'game.nes'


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
    assert FORMAT_REGISTRY.match(cast('type[ROM]', ines), archive) == FormatMatch.FULL_MATCH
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
    ('Legend of No-Intro, The (USA) (Rev 1).nes', (
        {'filename_format': 'redump', 'region': ('USA',), 'version': 'Rev 1'},
        {'filename_format': 'no-intro', 'region': ('USA',), 'version': 'Rev 1'},
    )),
    ('Legend of No-Intro, The (USA) (Beta).nes', (
        {'filename_format': 'no-intro', 'region': ('USA',), 'development_status': 'Beta'},
    )),
    ('game.nes', ()),
))
def test_info_filename(
    name: str, expected: tuple[dict[str, object], ...], get_test_data: Callable[[str], Path], tmp_path: Path,
) -> None:
    '''ROM info MUST include the parsed file name information of every matching naming format, ordered by priority.'''
    path = tmp_path / name
    path.write_bytes(get_test_data('240pee.nes').read_bytes())
    filename = cast(tuple[dict[str, object], ...], FORMAT_REGISTRY['nintendo-entertainment-system-ines'](path).info['filename'])

    assert len(filename) == len(expected)
    assert all(subset.items() <= result.items() for result, subset in zip(filename, expected, strict=True))


@pytest.mark.parametrize('name, member, expected', (
    ('game.a26', None, FormatMatch.EXTENSION_MATCH),
    ('game.bin', None, FormatMatch.POSSIBLE_MATCH),
    ('game.sms', None, FormatMatch.NO_MATCH),
    ('game.zip', 'game.a26', FormatMatch.UNDETECTABLE),
    ('game.zip', 'game.sms', FormatMatch.UNDETECTABLE),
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
    ('game.zip', 'game.zzq.zzx', FormatMatch.UNDETECTABLE),
    ('game.zip', 'game.zzx', FormatMatch.UNDETECTABLE),
))
def test_match_multiple_part_extension(
    name: str, member: str | None, expected: FormatMatch, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Extensions of more than one part MUST only match names that end with all of their parts.'''
    monkeypatch.setattr(Atari2600, 'META', replace(Atari2600.META, file_extensions=frozenset({'.zzq.zzx'})))
    # The registry keeps what it derives from the META of its formats, so it has to work it out again for the patched META.
    monkeypatch.setattr(FORMAT_REGISTRY, '_view', None)
    path = tmp_path / name

    if member is None:
        path.write_bytes(b'\0' * 4096)
    else:
        with ZipFile(path, 'w') as archive:
            archive.writestr(member, b'\0' * 4096)

    assert super(flat.FlatROM, Atari2600)._match_format(path) == expected
    extension_match = member == 'game.zzq.zzx' or expected == FormatMatch.EXTENSION_MATCH
    assert FORMAT_REGISTRY.extension_match(name if member is None else member) is extension_match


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

    with open_file(path / 'game.a26') as file:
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


def test_rom_file_holds_stream_lock() -> None:
    '''Views of a shared file MUST position and read it only while holding its stream_lock(), and keep their own positions.'''
    source = LockCheckedStream(b'abcdefgh')
    first = ROMFile(file=source, name='first', start=0, size=4)
    second = ROMFile(file=source, name='second', start=4)

    assert first.read(2) == b'ab'
    assert second.read(2) == b'ef'
    assert first.read() == b'cd'
    assert second.read() == b'gh'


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
    assert info['media'] == (ROMMedia.CARTRIDGE,)
    assert info['multi_file'] is False
    assert info['multi_image'] is False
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
    ('atari-7800-raw', frozenset({'atari-7800-a78', 'atari-7800-cdf'})),
    ('nintendo-entertainment-system-tnes', frozenset({'nintendo-entertainment-system-raw'})),
))
def test_meta_info_convertible_from(fmt: str, expected: frozenset[str]) -> None:
    assert FORMAT_REGISTRY.formats[fmt].META.info['convertible_from'] == expected


def test_rom_media_values_are_unique_strings() -> None:
    assert len({str(media) for media in ROMMedia}) == len(ROMMedia)
    assert str(ROMMedia.UNKNOWN) == 'Unknown'
    assert str(ROMMedia.CARTRIDGE) == 'Cartridge'


_MEDIA_KWARGS: Final = frozendict({
    'name': 'Test Media',
    'id': 'test-media',
    'file_extensions': frozenset({'bin'}),
    'platform': 'Test Platform',
    'ra_hash': RAFullMD5,
    'lr_crc': LibRetroCRC,
})


@pytest.fixture
def no_registration(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Keep test-only formats out of the global format registry.

       The registry loads the built-in format plugins when it is first read, so it is read before registration is
       disabled, so that they are not left unregistered for the tests that run after this one in the same process.'''
    len(FORMAT_REGISTRY)
    monkeypatch.setattr(type(FORMAT_REGISTRY), 'register', lambda self, fmt: None)


def _define_media(media_types: tuple[str, ...], **kwargs: bool) -> type[flat.FlatROM]:
    class Defined(flat.FlatROM, media_types=media_types, **_MEDIA_KWARGS, **kwargs):
        __slots__ = ()

    return Defined


@pytest.mark.usefixtures('no_registration')
def test_derived_libretro_id_metadata(tmp_path: Path) -> None:
    '''The derived libretro ID MUST be the libretro ID unless the format itself has a class for it, and is not tried first.'''
    class Derived(flat.FlatROM, media_types=(ROMMedia.DIGITAL_FILE,), libretro_derived_id=RAFullMD5, **_MEDIA_KWARGS):
        __slots__ = ()

    class Child(Derived, media_types=(ROMMedia.DIGITAL_FILE,), **_MEDIA_KWARGS):
        __slots__ = ()

    path = tmp_path / 'game.bin'
    path.write_bytes(b'data')
    assert Derived.META.libretro_derived_id is RAFullMD5
    assert Child.META.libretro_derived_id is None
    derived, child = Derived(path), Child(path)
    assert derived.hashes['libretro_derived_id'] == derived.hashes['retroachievements_hash']
    assert child.hashes['libretro_derived_id'] == child.hashes['libretro_crc'] == derived.hashes['libretro_crc']
    assert not derived.libretro_derived_id_first


@pytest.mark.usefixtures('no_registration')
def test_media_meta_and_info(tmp_path: Path) -> None:
    '''A single media type MUST be reported by the format metadata, the `media` property, and the ROM info.'''
    fmt = _define_media((ROMMedia.DIGITAL_FILE,))
    path = tmp_path / 'game.bin'
    path.write_bytes(bytes(0x10))
    rom = fmt(path)

    assert fmt.META.media == (ROMMedia.DIGITAL_FILE,)
    assert fmt.META.info['media'] == (ROMMedia.DIGITAL_FILE,)
    assert rom.media == ROMMedia.DIGITAL_FILE
    assert rom.info['media'] == ROMMedia.DIGITAL_FILE


@pytest.mark.usefixtures('no_registration')
@pytest.mark.parametrize('value', (False, True))
def test_multi_image(value: bool) -> None:
    fmt = _define_media((ROMMedia.CARTRIDGE,), multi_image=value)

    assert fmt.META.multi_image is value
    assert fmt.META.info['multi_image'] is value


@pytest.mark.usefixtures('no_registration')
def test_base_subclass_without_media_types() -> None:
    class Intermediate(flat.FlatROM, base=True):
        __slots__ = ()

    assert issubclass(Intermediate, ROM)


@pytest.mark.usefixtures('no_registration')
@pytest.mark.parametrize('media_types, message', (
    ((), 'At least one media type'),
    ((ROMMedia.CARTRIDGE, ROMMedia.DIGITAL_FILE), 'must override the `media` property'),
    ((ROMMedia.UNKNOWN,), 'UNKNOWN should not be specified'),
))
def test_invalid_media_types(media_types: tuple[str, ...], message: str) -> None:
    with pytest.raises(RuntimeError, match=message):
        _define_media(media_types)


@pytest.mark.usefixtures('no_registration')
def test_multiple_media_types_with_inherited_media_override(tmp_path: Path) -> None:
    class Detecting(flat.FlatROM, base=True):
        __slots__ = ()

        @property
        def media(self: Self) -> str:
            return ROMMedia.UNKNOWN

    class Defined(Detecting, media_types=(ROMMedia.CARTRIDGE, ROMMedia.DIGITAL_FILE), **_MEDIA_KWARGS):
        __slots__ = ()

    path = tmp_path / 'game.bin'
    path.write_bytes(bytes(0x10))

    assert Defined.META.media == (ROMMedia.CARTRIDGE, ROMMedia.DIGITAL_FILE)
    assert Defined(path).media == ROMMedia.UNKNOWN


def test_file_size_constraint_equality_and_hash() -> None:
    first = FileSizeConstraint(minimum=1, maximum=10, alignment=2, alignment_offset=1)
    same = FileSizeConstraint(minimum=1, maximum=10, alignment=2, alignment_offset=1)
    assert first == same
    assert hash(first) == hash(same)
    assert len({first, same}) == 1
    for other in (
        FileSizeConstraint(minimum=2, maximum=10, alignment=2, alignment_offset=1),
        FileSizeConstraint(minimum=1, maximum=11, alignment=2, alignment_offset=1),
        FileSizeConstraint(minimum=1, maximum=10, alignment=3, alignment_offset=1),
        FileSizeConstraint(minimum=1, maximum=10, alignment=2, alignment_offset=0),
        object(),
    ):
        assert first != other


@pytest.mark.usefixtures('no_registration')
@pytest.mark.parametrize('extend_views', (False, True))
@pytest.mark.parametrize('source', ('absent', 'same', 'same_object', 'different', 'unknown', 'unknown_raw'))
def test_default_match_views(source: str, extend_views: bool, tmp_path: Path) -> None:
    '''A distinct patched part MUST replace the stored match views while preserving storage components.

       Only views presenting a whole file unchanged have a path, and derived views MUST state their derivations.'''
    class Unregistered(
        ROM, media_types=(ROMMedia.CARTRIDGE,), multi_file=True, supports_softpatching=False, **_MEDIA_KWARGS,
    ):
        __slots__ = ()

        @property
        def _hash_data(self: Self) -> ROMPart:
            raise NotImplementedError

    class Extended(Unregistered, base=True):
        __slots__ = ()

        @property
        def match_views(self: Self) -> tuple[ROMView, ...]:
            part = self['extra']
            return (*super().match_views, ROMView(name=part.name, role=ROMViewRole.STORED, data=part, part='extra'))

    path = tmp_path / 'game.bin'
    path.write_bytes(bytes(0x10))
    info = open_file(path)
    rom = (Extended if extend_views else Unregistered)(path)
    raw_file = BytesIO(bytes(0x10)) if source in ('same_object', 'unknown_raw') else info.unpatched_file
    raw = ROMFile(file=raw_file, name='game.bin')
    first = ROMFile(file=BytesIO(b'first'), name='first.bin')
    second = ROMFile(file=BytesIO(b'second'), name='second.bin')
    derived = ROMFile(file=BytesIO(b'derived'), name='ROM data')
    extra = ROMFile(file=BytesIO(b'extra'), name='extra.bin')
    rom._parts |= {
        'extra': extra,
        'track01': ROMFile(file=BytesIO(b'track'), name='Track 01'),
        'file02': second,
        'raw': raw,
        'file01': first,
        'data': derived,
    }

    if source == 'different':
        other = tmp_path / 'other.bin'
        other.write_bytes(b'other')
        rom._parts['patched'] = ROMFile(file=open_file(other).file, name='game.bin')
    elif source == 'unknown':
        rom._parts['patched'] = ROMFile(file=BytesIO(b'patched'), name='game.bin')
    elif source == 'same_object':
        rom._parts['patched'] = raw
    elif source != 'absent':
        rom._parts['patched'] = ROMFile(file=info.file, name='game.bin')

    stored = (
        ROMView(
            name='game.bin', role=ROMViewRole.STORED, data=raw, part='raw', path=None if source in ('same_object', 'unknown_raw') else path,
        ),
        ROMView(name='first.bin', role=ROMViewRole.STORED, data=first, part='file01'),
        ROMView(name='second.bin', role=ROMViewRole.STORED, data=second, part='file02'),
    )
    views: tuple[ROMView, ...] = stored
    patched: frozenset[ViewDerivation] = frozenset()
    if source in ('different', 'unknown', 'unknown_raw'):
        patched = frozenset({ViewDerivation.PATCHED})
        views = (ROMView(name='game.bin', role=ROMViewRole.DERIVED, data=rom['patched'], part='patched', derivations=patched),)
    data_view = ROMView(
        name='ROM data', role=ROMViewRole.DERIVED, data=derived, part='data', derivations=patched | {ViewDerivation.EXTRACTED},
    )
    optional = (ROMView(name='extra.bin', role=ROMViewRole.STORED, data=extra, part='extra'),) if extend_views else ()
    assert rom.match_views == (*views, data_view, *optional)
    assert rom._hash_components == {view.name: view.data for view in (*stored, *optional)}
    secondary: tuple[Path, ...] = (tmp_path / 'first.bin', tmp_path / 'second.bin')
    if extend_views:
        secondary = (*secondary, tmp_path / 'extra.bin')
    assert rom._storage_hash_paths == (path, *secondary)
    assert rom.secondary_paths == secondary
    assert rom.match_unreproducible == frozenset()

    rom._parts['data'] = first

    expected = ('patched', 'data') if views != stored else ('raw', 'file01', 'file02')
    assert tuple(view.part for view in rom.match_views) == (*expected, *(view.part for view in optional))


def test_stored_path(tmp_path: Path) -> None:
    '''Only streams presenting a whole file unchanged MUST have a path, given as for the secondary paths of the ROM.'''
    class Unregistered(ROM, base=True):
        __slots__ = ()

        @property
        def _hash_data(self: Self) -> None:
            return None

    folder = tmp_path / 'folder'
    folder.mkdir()
    path = folder / 'game.bin'
    sibling = tmp_path / 'sibling.bin'
    compressed = folder / 'game.bin.gz'
    archive = tmp_path / 'games.zip'
    for file in (path, sibling):
        file.write_bytes(b'rom data')
    compressed.write_bytes(gzip.compress(b'rom data'))
    with ZipFile(archive, 'w') as output:
        output.writestr('game.bin', b'rom data')

    rom = Unregistered(path)
    assert rom._stored_path(open_file(path).file) == path
    assert rom._stored_path(open_file(folder / '..' / 'sibling.bin').file) == sibling
    assert rom._stored_path(open_file(archive / 'game.bin').file) == archive / 'game.bin'
    assert rom._stored_path(ROMFile(file=open_file(path).file, name='part', size=3)) is None
    assert rom._stored_path(BytesIO(b'rom data')) is None
    # The compressed file is not presented unchanged unless its container format is excluded.
    assert rom._stored_path(open_file(compressed).file) is None
    assert rom._stored_path(open_file(compressed, skip_container_formats=('gzip',)).file) == compressed
    # Autopatching could have changed the data.
    assert rom._stored_path(open_file(path, autopatch=True).file) is None
    assert rom._stored_path(open_file(path, autopatch=True).unpatched_file) == path

    patch = tmp_path / 'fix.ips'
    patch.write_bytes(IPSPatch.generate(BytesIO(b'rom data'), BytesIO(b'ROM data')))
    patched = open_file(path, patches=(patch,))
    assert patched.file.read() == b'ROM data'
    assert rom._stored_path(patched.file) is None
    assert rom._stored_path(patched.unpatched_file) == path

    member = open_file(archive / 'game.bin').file
    with ZipFile(archive, 'w') as output:
        output.writestr('another.bin', b'other data')
    assert rom._stored_path(member) is None


@pytest.mark.parametrize('data', (b'r', b'rom data', None))
def test_size(data: bytes | None, tmp_path: Path) -> None:
    '''The size MUST be that of the data the standard digests cover, or None if there is no such data.'''
    class Unregistered(ROM, base=True):
        __slots__ = ()

        @property
        def _hash_data(self: Self) -> ROMPart | None:
            return None if data is None else ROMFile(file=BytesIO(data), name='game.bin')

    assert Unregistered(tmp_path / 'game.bin').size == (None if data is None else len(data))


def test_size_of_loaded_rom(get_test_data: Callable[[str], Path]) -> None:
    '''The size of a loaded ROM MUST be the size of its data.'''
    path = get_test_data('240pee.nes')
    rom = FORMAT_REGISTRY['nintendo-entertainment-system-ines'](path, autopatch=False)

    assert rom.size == path.stat().st_size


def test_auxiliary_paths_and_info_paths(
    get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''ROM.auxiliary_paths MUST track autopatches (even when autopatch=False) and exclude explicit patches, and ROM.info MUST expose paths.'''
    data = get_test_data('240pee.nes').read_bytes()
    patched_data = data[:-1] + bytes([data[-1] ^ 0xFF])
    rom_path = tmp_path / 'game.nes'
    rom_path.write_bytes(data)

    auto_patch = tmp_path / 'game.ips'
    auto_patch.write_bytes(IPSPatch.generate(BytesIO(data), BytesIO(patched_data)))

    explicit_patch = tmp_path / 'explicit.ips'
    explicit_patch.write_bytes(IPSPatch.generate(BytesIO(patched_data), BytesIO(data)))

    ines = FORMAT_REGISTRY['nintendo-entertainment-system-ines']

    # With autopatch=True and an explicit patch: only the autopatch is an auxiliary path.
    rom_auto = cast('flat.FlatROM', ines(rom_path, autopatch=True, patches=(explicit_patch,)))
    assert rom_auto.auxiliary_paths == (auto_patch,)
    assert len(rom_auto.patches) == 2
    patches = rom_auto.info['patches']
    assert isinstance(patches, tuple)
    assert len(patches) == 2
    for patch, name in zip(patches, ('game.ips', 'explicit.ips'), strict=True):
        assert isinstance(patch, dict)
        assert patch['path'] == Path(name)
    monkeypatch.setattr(rom_auto.patches[-1], '_name', 'Supplied patch label')
    patches = rom_auto.info['patches']
    assert isinstance(patches, tuple)
    labeled = patches[-1]
    assert isinstance(labeled, dict)
    assert labeled['name'] == 'Supplied patch label'
    assert labeled['path'] == Path('explicit.ips')
    assert rom_auto.info['paths'] == {
        'primary_path': rom_path,
        'secondary_paths': (),
        'auxiliary_paths': (Path(auto_patch.name),),
    }

    # With autopatch=False: sidecar autopatches are still discovered lazily.
    rom_no_auto = cast('flat.FlatROM', ines(rom_path, autopatch=False))
    assert rom_no_auto.patches == ()
    assert rom_no_auto.auxiliary_paths == (auto_patch,)
    assert rom_no_auto.info['paths'] == {
        'primary_path': rom_path,
        'secondary_paths': (),
        'auxiliary_paths': (Path(auto_patch.name),),
    }

    # With skip_patch_formats excluding ips: autopatch is skipped.
    rom_skipped = ines(rom_path, autopatch=False, skip_patch_formats=('ips',))
    assert rom_skipped.auxiliary_paths == ()

    # With no autopatch file present: auxiliary_paths is empty even with explicit patches.
    auto_patch.unlink()
    rom_explicit_only = ines(rom_path, autopatch=False, patches=(explicit_patch,))
    assert rom_explicit_only.auxiliary_paths == ()


def test_report_paths_for_archive_members(
    get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Report member paths from the internal directory and disk paths from the archive's directory."""
    archive = tmp_path / 'roms.zip'
    with ZipFile(archive, 'w') as output:
        output.write(get_test_data('240pee.nes'), 'nested/game.nes')
    rom = FORMAT_REGISTRY['nintendo-entertainment-system-ines'](archive / 'nested' / 'game.nes')
    outside = tmp_path / 'patches' / 'game.ips'
    assert rom._info_path(archive / 'other.nes') == Path('../other.nes')
    assert rom._info_path(outside) == Path('patches/game.ips')

    def different_drive(*_args: object) -> str:
        raise ValueError('path and start are on different drives')

    with monkeypatch.context() as patch:
        patch.setattr('frit.core.rom.base.os.path.relpath', different_drive)
        assert rom._info_path(outside) == outside


@pytest.mark.usefixtures('no_registration')
def test_auxiliary_paths_disabled_when_softpatching_unsupported(tmp_path: Path) -> None:
    '''FlatROM formats with supports_softpatching=False MUST NOT report autopatches as auxiliary_paths.'''
    fmt = _define_media((ROMMedia.CARTRIDGE,), supports_softpatching=False)
    rom_path = tmp_path / 'game.bin'
    rom_path.write_bytes(b'\0' * 16)
    (tmp_path / 'game.ips').write_bytes(IPSPatch.generate(BytesIO(b'\0' * 16), BytesIO(b'\1' * 16)))

    rom = fmt(rom_path, autopatch=False)
    assert rom.auxiliary_paths == ()
    assert rom.info['paths'] == {
        'primary_path': rom_path,
        'secondary_paths': (),
        'auxiliary_paths': (),
    }


def test_auxiliary_types_are_exported() -> None:
    '''The types of auxiliary files MUST be available from frit.core.rom.'''
    for name, value in {'AuxiliaryFile': AuxiliaryFile, 'AuxiliaryRole': AuxiliaryRole}.items():
        assert name in rom_package.__all__
        assert getattr(rom_package, name) is value


@pytest.mark.parametrize('autopatch, role', ((True, AuxiliaryRole.APPLIED_PATCH), (False, AuxiliaryRole.UNAPPLIED_PATCH)))
def test_auxiliary_file_roles_of_softpatches(
    autopatch: bool, role: AuxiliaryRole, get_test_data: Callable[[str], Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Softpatches MUST be reported as applied or not, looking for them once at most.'''
    data = get_test_data('240pee.nes').read_bytes()
    rom_path, patch = tmp_path / 'game.nes', tmp_path / 'game.ips'
    rom_path.write_bytes(data)
    patch.write_bytes(IPSPatch.generate(BytesIO(data), BytesIO(data[:-1] + bytes([data[-1] ^ 0xFF]))))
    calls = []

    def find(*args: Any, **kwargs: Any) -> tuple[Path, ...]:
        calls.append(kwargs)
        return get_autopatches(*args, **kwargs)

    monkeypatch.setattr(flat, 'get_autopatches', find)
    rom = FORMAT_REGISTRY['nintendo-entertainment-system-ines'](rom_path, autopatch=autopatch, skip_patch_formats=('bps',))

    for _ in range(2):
        assert rom.auxiliary_files == (AuxiliaryFile(path=patch, role=role),)
        assert rom.auxiliary_paths == (patch,)

    expected = {'skip_formats': frozenset({'bps'}), 'skip_container_formats': frozenset()}
    assert calls == ([] if autopatch else [expected])


@pytest.mark.usefixtures('no_registration')
def test_auxiliary_files_hook(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Files returned by the hook MUST be reported by both properties, calling it once.'''
    path, overlay, patch = (tmp_path / name for name in ('game.bin', 'game.cfg', 'game.ips'))
    path.write_bytes(bytes(0x10))
    patch.write_bytes(b'')
    fmt = _define_media((ROMMedia.CARTRIDGE,))
    inherited = fmt._auxiliary_files
    calls = []

    def hook(rom: ROM) -> tuple[AuxiliaryFile, ...]:
        calls.append(rom)
        return (AuxiliaryFile(path=overlay, role=AuxiliaryRole.OTHER), *inherited(cast('flat.FlatROM', rom)))

    monkeypatch.setattr(fmt, '_auxiliary_files', hook, raising=False)
    rom = fmt(path)
    expected = (AuxiliaryFile(path=overlay, role=AuxiliaryRole.OTHER), AuxiliaryFile(path=patch, role=AuxiliaryRole.UNAPPLIED_PATCH))
    assert rom.auxiliary_files == expected
    assert len(calls) == 1
    assert rom.auxiliary_paths == (overlay, patch)


@pytest.mark.usefixtures('no_registration')
def test_flat_rom_filters_inherited_auxiliary_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''FlatROM MUST leave out duplicates and the files of the ROM itself, keeping the role given by its base class.'''
    path, patch = tmp_path / 'game.bin', tmp_path / 'game.ips'
    path.write_bytes(bytes(0x10))
    patch.write_bytes(b'')
    inherited = tuple(AuxiliaryFile(path=each, role=AuxiliaryRole.OTHER) for each in (path, patch, patch))
    monkeypatch.setattr(ROM, '_auxiliary_files', lambda _self: inherited)

    assert _define_media((ROMMedia.CARTRIDGE,))(path).auxiliary_files == inherited[1:2]


@pytest.mark.usefixtures('no_registration')
def test_auxiliary_files_of_older_plugins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Paths only returned by an overridden auxiliary_paths MUST be included as other files, ignoring case and normalization.'''
    path, patch, overlay = (tmp_path / f'g\u00e9m{extension}' for extension in ('.bin', '.ips', '.cfg'))
    path.write_bytes(bytes(0x10))
    patch.write_bytes(IPSPatch.generate(BytesIO(bytes(0x10)), BytesIO(b'\1' * 0x10)))
    fmt = _define_media((ROMMedia.CARTRIDGE,))

    def auxiliary_paths(_self: ROM) -> tuple[Path, ...]:
        return patch, tmp_path / 'GE\u0301M.IPS', overlay, tmp_path / 'x' / '..' / overlay.name

    monkeypatch.setattr(fmt, 'auxiliary_paths', property(auxiliary_paths), raising=False)
    assert fmt(path, autopatch=True).auxiliary_files == (
        AuxiliaryFile(path=patch, role=AuxiliaryRole.APPLIED_PATCH), AuxiliaryFile(path=overlay, role=AuxiliaryRole.OTHER),
    )
