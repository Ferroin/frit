# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the format registries, including archive scanning by the ROM format registry.'''

from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, cast

lazy from pathlib import Path
lazy from zipfile import ZipFile

import pytest

lazy import frit.core.registry as export_module

lazy from frit.core.file import open_file
lazy from frit.core.file.node import Archive, get_node
lazy from frit.core.registry import ROMAutodetectionRegistry, _suffixes
lazy from frit.core.types.format import FormatMatch
lazy from frit.core.util import has_extension

if TYPE_CHECKING:
    from typing import Any

    from frit.core.file import FileObjectInfo
    from frit.core.rom.base import ROM


@dataclass(kw_only=True, frozen=True, slots=True)
class _Meta:
    id: str
    aliases: frozenset[str] = frozenset()
    file_extensions: frozenset[str]
    priority: int = 100
    multi_file: bool = False


class _Fake:
    '''Stand-in for a ROM format, reporting predefined matches for archive members by name.'''
    __slots__ = ()
    META: ClassVar[_Meta]
    MATCHES: ClassVar[dict[str, FormatMatch]] = {}
    CHECKED: ClassVar[list[Path | FileObjectInfo]] = []

    @classmethod
    def file_match(cls: type[_Fake], file: Path | FileObjectInfo, *args: Any, **kwargs: Any) -> FormatMatch:
        cls.CHECKED.append(file)
        return cls.MATCHES.get(file.name, FormatMatch.NO_MATCH) if isinstance(file, Path) else FormatMatch.POSSIBLE_MATCH


def _fake(fmt_id: str, extensions: frozenset[str], /, *, priority: int = 100, multi_file: bool = False,
          matches: dict[str, FormatMatch] | None = None) -> type[ROM]:
    '''Create a fake ROM format with its own record of checked files.'''
    namespace = {
        '__slots__': (),
        'META': _Meta(id=fmt_id, file_extensions=extensions, priority=priority, multi_file=multi_file),
        'MATCHES': {} if matches is None else matches,
        'CHECKED': [],
    }

    return cast('type[ROM]', type(fmt_id, (_Fake,), namespace))


def _checked(fmt: type[ROM]) -> list[Path | FileObjectInfo]:
    return cast('type[_Fake]', fmt).CHECKED


def _archive(path: Path, members: tuple[str, ...]) -> Archive:
    with ZipFile(path, 'w') as archive:
        for member in members:
            archive.writestr(member, b'')

    return cast(Archive, get_node(path))


def test_declared_exports() -> None:
    '''Every declared public export MUST be available at runtime.'''
    for name in export_module.__all__:
        assert hasattr(export_module, name), name


def test_detection_order() -> None:
    '''Multi-file formats MUST be checked first, and formats MUST otherwise be checked by priority and then registration order.'''
    registry = ROMAutodetectionRegistry()
    formats = (
        _fake('single-late', frozenset({'.a'}), priority=200),
        _fake('single', frozenset({'.a'})),
        _fake('multi-late', frozenset({'.a'}), priority=200, multi_file=True),
        _fake('single-early', frozenset({'.a'}), priority=50),
        _fake('multi', frozenset({'.a'}), multi_file=True),
    )

    for fmt in formats:
        registry.register(fmt)

    assert [fmt.META.id for fmt in registry._detection_order()] == ['multi', 'multi-late', 'single-early', 'single', 'single-late']


def test_detection_order_registered_priority() -> None:
    '''Formats MUST be checked by the priority they were registered under, not the priority they define.'''
    registry = ROMAutodetectionRegistry()
    late = _fake('late', frozenset({'.a'}), priority=50)
    early = _fake('early', frozenset({'.a'}), priority=200)
    multi = _fake('multi', frozenset({'.a'}), priority=10, multi_file=True)
    registry.register(late, priority=300)
    registry.register(early, priority=1)
    registry.register(multi, priority=500)

    assert [fmt.META.id for fmt in registry._detection_order()] == ['multi', 'early', 'late']


def test_archive_candidates(tmp_path: Path) -> None:
    '''Members MUST be filtered and ordered as described for archive_candidates(), skipping extensions no format claims.'''
    registry = ROMAutodetectionRegistry()
    first = _fake('first', frozenset({'.aa', '.txt'}))
    registry.register(first)
    registry.register(_fake('second', frozenset({'.aa', '.bb'})))
    archive = _archive(tmp_path / 'set.zip', (
        'deep/a/game.aa', 'dir/', 'game.zz', 'readme.txt', 'info.NFO', 'noext', 'patch.IPS', 'inner.zip', 'deep/game.bb',
        'game.aa', 'game.bb',
    ))

    assert registry.archive_candidates(first, archive) == (
        'readme.txt', 'game.bb', 'deep/game.bb', 'game.aa', 'deep/a/game.aa',
    )


def test_scan_archive_without_candidates(tmp_path: Path) -> None:
    '''Archives without members to check MUST be reported as NO_MATCH without a member.'''
    registry = ROMAutodetectionRegistry()
    fmt = _fake('fmt', frozenset({'.aa'}))
    registry.register(fmt)
    archive = _archive(tmp_path / 'set.zip', ('readme.txt', 'dir/'))

    assert registry.scan_archive(fmt, archive) == (None, FormatMatch.NO_MATCH)
    assert registry.scan_archive(fmt, archive, first_listed=True) == (None, FormatMatch.NO_MATCH)
    assert not _checked(fmt)


def test_scan_archive_weak_match(tmp_path: Path) -> None:
    '''The strongest match MUST be reported even if it is weaker than NO_MATCH.'''
    registry = ROMAutodetectionRegistry()
    fmt = _fake('fmt', frozenset({'.aa'}), matches={'a.aa': FormatMatch.BAD_STRUCTURE, 'b.aa': FormatMatch.INVALID})
    registry.register(fmt)
    archive = _archive(tmp_path / 'set.zip', ('a.aa', 'b.aa'))

    assert registry.scan_archive(fmt, archive) == ('b.aa', FormatMatch.INVALID)


def test_scan_archive_stops_at_full_match(tmp_path: Path) -> None:
    '''Detection scans MUST stop at the first full match, and resolve ties in favor of the member checked first.'''
    registry = ROMAutodetectionRegistry()
    matches = {'a.aa': FormatMatch.EXTENSION_MATCH, 'b.aa': FormatMatch.FULL_MATCH, 'c.aa': FormatMatch.FULL_MATCH}
    fmt = _fake('fmt', frozenset({'.aa'}), matches=matches)
    registry.register(fmt)
    archive = _archive(tmp_path / 'set.zip', ('deep/a.aa', 'deep/b.aa', 'c.aa'))

    assert registry.scan_archive(fmt, archive) == ('c.aa', FormatMatch.FULL_MATCH)
    assert _checked(fmt) == [archive.path / 'c.aa']


def test_scan_archive_first_listed(tmp_path: Path) -> None:
    '''Scans for instantiation MUST check every member, and resolve ties in favor of the member listed first.'''
    registry = ROMAutodetectionRegistry()
    matches = {'a.aa': FormatMatch.EXTENSION_MATCH, 'b.aa': FormatMatch.FULL_MATCH, 'c.aa': FormatMatch.FULL_MATCH}
    fmt = _fake('fmt', frozenset({'.aa'}), matches=matches)
    registry.register(fmt)
    archive = _archive(tmp_path / 'set.zip', ('deep/a.aa', 'deep/b.aa', 'c.aa'))

    assert registry.scan_archive(fmt, archive, first_listed=True) == ('deep/b.aa', FormatMatch.FULL_MATCH)
    assert len(_checked(fmt)) == 3


@pytest.mark.parametrize('multi_file', (False, True))
def test_match(multi_file: bool, tmp_path: Path) -> None:
    '''Archives MUST be scanned for single-file formats only, and other files MUST be checked directly.'''
    registry = ROMAutodetectionRegistry()
    fmt = _fake('fmt', frozenset({'.aa'}), multi_file=multi_file, matches={'a.aa': FormatMatch.FULL_MATCH})
    registry.register(fmt)
    archive = _archive(tmp_path / 'set.zip', ('a.aa',))
    plain = tmp_path / 'a.aa'
    plain.write_bytes(b'')

    assert registry.match(fmt, plain) == FormatMatch.FULL_MATCH
    assert registry.match(fmt, archive.path) == (FormatMatch.NO_MATCH if multi_file else FormatMatch.FULL_MATCH)

    with open_file(plain) as opened:
        assert registry.match(fmt, opened) == FormatMatch.POSSIBLE_MATCH

    assert _checked(fmt)[:2] == [plain, archive.path if multi_file else archive.path / 'a.aa']


def test_match_skip_container_formats(tmp_path: Path) -> None:
    '''Files in excluded container formats MUST be checked directly instead of being scanned as archives.'''
    registry = ROMAutodetectionRegistry()
    fmt = _fake('fmt', frozenset({'.aa'}), matches={'a.aa': FormatMatch.FULL_MATCH})
    registry.register(fmt)
    archive = _archive(tmp_path / 'set.zip', ('a.aa',))

    assert registry.match(fmt, archive.path, skip_container_formats=('zip',)) == FormatMatch.NO_MATCH
    assert _checked(fmt) == [archive.path]


def test_archive_candidates_ignore_extensions(tmp_path: Path) -> None:
    '''When ignore_extensions is True, archive_candidates() MUST include all non-directory members breadth-first.'''
    registry = ROMAutodetectionRegistry()
    fmt = _fake('first', frozenset({'.aa'}))
    registry.register(fmt)
    archive = _archive(tmp_path / 'set.zip', (
        'deep/a/game.aa', 'dir/', 'game.zz', 'readme.txt', 'noext', 'patch.IPS', 'deep/game.bb', 'game.aa',
    ))

    assert registry.archive_candidates(fmt, archive, ignore_extensions=True) == (
        'game.zz', 'readme.txt', 'noext', 'patch.IPS', 'game.aa', 'deep/game.bb', 'deep/a/game.aa',
    )


def test_scan_archive_ignore_extensions_stops_at_structure_match(tmp_path: Path) -> None:
    '''When ignore_extensions is True, scan_archive() MUST stop at the first STRUCTURE_MATCH unless first_listed is True.'''
    registry = ROMAutodetectionRegistry()
    matches = {'a.bin': FormatMatch.HEURISTIC_MATCH, 'b.bin': FormatMatch.STRUCTURE_MATCH, 'c.bin': FormatMatch.STRUCTURE_MATCH}
    fmt = _fake('fmt', frozenset({'.aa'}), matches=matches)
    registry.register(fmt)
    archive = _archive(tmp_path / 'set.zip', ('deep/a.bin', 'deep/b.bin', 'c.bin'))

    assert registry.scan_archive(fmt, archive, ignore_extensions=True) == ('c.bin', FormatMatch.STRUCTURE_MATCH)
    assert _checked(fmt) == [archive.path / 'c.bin']


def test_match_ignore_extensions(tmp_path: Path) -> None:
    '''ROMAutodetectionRegistry.match() MUST forward ignore_extensions=True for both archives and plain files.'''
    registry = ROMAutodetectionRegistry()
    seen: list[bool] = []

    class _Recording(_Fake):
        @classmethod
        def file_match(cls: type[_Recording], file: Path | FileObjectInfo, *args: Any, **kwargs: Any) -> FormatMatch:
            seen.append(bool(kwargs.get('ignore_extensions', False)))
            return super().file_match(file, *args, **kwargs)

    fmt = cast('type[ROM]', type('rec', (_Recording,), {
        '__slots__': (),
        'META': _Meta(id='rec', file_extensions=frozenset({'.aa'})),
        'MATCHES': {'noext': FormatMatch.STRUCTURE_MATCH},
        'CHECKED': [],
    }))
    registry.register(fmt)
    archive = _archive(tmp_path / 'set.zip', ('noext',))
    plain = tmp_path / 'noext'
    plain.write_bytes(b'')

    assert registry.match(fmt, plain, ignore_extensions=True) == FormatMatch.STRUCTURE_MATCH
    assert registry.match(fmt, archive.path, ignore_extensions=True) == FormatMatch.STRUCTURE_MATCH
    assert seen == [True, True]


@pytest.mark.parametrize('name', ('game.nes', 'Game.P8.PNG', '.nes', 'noext', 'a..b', 'set.zip.', 'x.tar.gz'))
def test_suffixes_match_has_extension(name: str) -> None:
    '''_suffixes() MUST give exactly the extensions has_extension() reports a name as having.'''
    suffixes = _suffixes(name)
    candidates = {name.lower()[i:] for i in range(len(name))} | {'.nes', '.png', '.p8.png', '.gz', '.tar.gz', '.'}

    for ext in candidates:
        if ext.startswith('.'):
            assert (ext in suffixes) is has_extension(name, (ext,)), ext
