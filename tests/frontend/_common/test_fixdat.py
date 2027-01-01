# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the generation of fixdats, shared by the frontends.'''

from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING, cast
lazy import gzip
lazy import hashlib
lazy import os
lazy import zlib

lazy from concurrent.futures import BrokenExecutor, ProcessPoolExecutor, ThreadPoolExecutor
lazy from io import BytesIO
lazy from pathlib import Path
lazy from xml.sax.saxutils import quoteattr

import pytest

lazy from py7zr import FILTER_COPY, SevenZipFile

from frit.frontend._common.dat_source import DatabaseID, DatSelection
from frit.frontend._common.fixdat import DatStatus, FixdatFrontend
from frit.frontend._common.scan import ScanObserver
lazy from frit.config.model import CONFIG_VERSION, CacheConfig, Config
lazy from frit.core.dat.base import MemoryDatabase, SourceChanged
lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.dat.formats.fdat import FDATFile
lazy from frit.core.dat.match import MatchKind
lazy from frit.core.dat.types import DatabaseEntry, DatabaseMetadata, EntryItem
lazy from frit.core.dat.write import convert_database
lazy from frit.core.file.patch.ips import IPSPatch
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.types.exceptions import FRITException
lazy from frit.frontend._common import fixdat, selection
lazy from frit.frontend._common.dat_filter import build_filter
lazy from frit.frontend._common.fixdat import FixdatDatError, FixdatOptions, FixdatUsageError, check_options, run_fixdat
lazy from frit.frontend._common.manage import ManageFrontend, ManageOptions, run_manage
lazy from frit.frontend._common.rom_cache import close_rom_caches
lazy from tests.disc_descriptors import write_companion_cue
lazy from tests.frontend.rom_library import Library, never_choose
lazy from tests.helpers import require_permissions, require_symlinks, synthetic_gb_rom, synthetic_gba_rom, wait_for_new_timestamp

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping
    from concurrent.futures import Executor, Future
    from typing import Any, Final, Self

    from frit.core.dat.base import FileDatabase
    from frit.core.rom.base import ROM
    from frit.frontend._common.dat_source import DatSource
    from frit.frontend._common.fixdat import FixdatSummary
    from frit.frontend._common.scan import ChooseFormat

STARTED: Final = datetime(2026, 12, 28, 9, 15, 0, 999999)
SUFFIX: Final = ' (fixdat 2026-12-28 091500)'
TIED: Final = bytes(0x4000)
'''Data that several formats match equally well in a file with the extension `.bin`.'''


class Observer(ScanObserver):
    '''Records the names of the paths that errors are reported for.'''
    __slots__ = ('errors',)

    def __init__(self: Self) -> None:
        self.errors: list[str] = []

    def error(self: Self, path: Path, error: str, /) -> None:
        self.errors.append(path.name)


class Frontend(FixdatFrontend):
    '''Records what a run reports, and uses the DATs of a library as the managed database `test`.'''
    __slots__ = ('__library', 'observer', 'totals', 'warnings', 'written')

    def __init__(self: Self, library: Library) -> None:
        self.__library = library
        self.observer = Observer()
        self.totals: list[int] = []
        self.warnings: list[str] = []
        self.written = 0

    def load_database(self: Self, db_id: str, /) -> DatabaseCollection:
        if db_id != 'test':
            raise FRITException('Unknown database')
        return DatabaseCollection.scan(self.__library.dats)

    def scanning(self: Self) -> nullcontext[tuple[ChooseFormat, ScanObserver | None]]:
        return nullcontext((never_choose, self.observer))

    def writing(self: Self, total: int, /) -> nullcontext[Callable[[], None] | None]:
        self.totals.append(total)

        def advance() -> None:
            self.written += 1

        return nullcontext(advance)

    def warn(self: Self, message: str, /) -> None:
        self.warnings.append(message)


class Run:
    '''Makes fixdats for a library, in the directory `output`, matching files that no format recognizes unless told otherwise.'''
    __slots__ = ('config', 'directory', 'frontend', 'library', 'output')

    def __init__(self: Self, directory: Path) -> None:
        self.directory = directory
        self.library = Library(directory)
        self.output = directory / 'output'
        self.config = Config(version=CONFIG_VERSION)
        self.frontend = Frontend(self.library)

    def options(self: Self, *dats: DatSource, **options: Any) -> FixdatOptions:
        return replace(
            FixdatOptions(source=self.library.roms, output=self.output, dats=dats or (self.library.dats,), raw_fallback=True), **options,
        )

    def __call__(
        self: Self, *dats: DatSource, executor: Executor | None = None, cancelled: Callable[[], bool] | None = None, shared: bool = False,
        **options: Any,
    ) -> FixdatSummary:
        '''Run after removing the fixdats of the last run.'''
        for path in self.files():
            path.unlink()
        return run_fixdat(
            self.options(*dats, **options), config=self.config, frontend=self.frontend, executor=executor, cancelled=cancelled, shared=shared,
        )

    def files(self: Self) -> list[Path]:
        return sorted(self.output.iterdir()) if self.output.exists() else []

    def missing(self: Self, *dats: DatSource, **options: Any) -> dict[str, list[str]]:
        '''Run, and return the names of the files in the fixdats by game.'''
        summary = self(*dats, **options)
        found = {entry.name: [item.name for item in entry.items] for path in self.files() for entry in load(path)}
        assert sum(dat.files_missing for dat in summary.dats) == sum(map(len, found.values()))
        assert sum(dat.games_missing for dat in summary.dats) == len(found)
        return found


def load(path: Path) -> FileDatabase:
    '''Load the only DAT at a path.'''
    collection = DatabaseCollection.scan(path)
    assert not collection.errors
    database, = collection
    return cast('FileDatabase', database)


@pytest.fixture
def run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Run:
    '''Return a function that makes fixdats for a library that is empty at first.'''
    monkeypatch.setattr(fixdat, '_start_time', lambda: STARTED)
    return Run(tmp_path)


@pytest.fixture
def cached_run(run: Run, tmp_path: Path) -> Iterator[Run]:
    '''A run that uses a ROM cache, also for small files.'''
    run.config = run.config.model_copy(update={'cache': CacheConfig.model_validate({'path': tmp_path / 'cache', 'rom': {'min-hash-size': 0}})})
    yield run
    close_rom_caches()


def _image(run: Run, get_test_data: Callable[[str], Path]) -> dict[str, bytes]:
    '''Write a Dreamcast image, and return the data of its tracks by name.'''
    chd = run.library.write('image.chd', get_test_data('dreamcast-synthetic.chd').read_bytes())
    rom = cast('Callable[[Path], ROM]', FORMAT_REGISTRY['sega-dreamcast-chd'])(chd)
    return {f'track{index}.bin': view.data.read() for index, view in enumerate((view for view in rom.match_views if view.derivations), 1)}


def _rom(name: str, data: bytes, extra: str = '') -> str:
    '''Return the XML element of a file, with its SHA-1.'''
    digest = hashlib.sha1(data, usedforsecurity=False).hexdigest()
    return f'<rom name={quoteattr(name)} size="{len(data)}" sha1="{digest}" {extra}/>'


def _write_dat(run: Run, name: str, body: str, header: str = '', *, title: str | None = None) -> Path:
    '''Write a DAT with the given XML elements, whose name is `title` if it is not that of the file.'''
    path = run.library.dats / f'{name}.dat'
    path.write_text(
        f'<?xml version="1.0"?><datafile><header><name>{name if title is None else title}</name>{header}</header>{body}</datafile>',
        encoding='utf-8',
    )
    return path


def _write_fdat(run: Run, items: Mapping[str, Mapping[str, str]]) -> None:
    '''Write a DAT of a game in FDAT, which can hold every hash, from the hashes of its files by name.'''
    entry = DatabaseEntry(name='Game', items=tuple(EntryItem(name=name, size=1, hashes=frozendict(found)) for name, found in items.items()))
    convert_database(MemoryDatabase((entry,), DatabaseMetadata(name='dat')), FDATFile, run.library.dats / 'dat.fdat')


def _tied_formats(run: Run) -> tuple[str, ...]:
    '''Write the file `tied.bin`, and return the IDs of the formats that match it equally well.'''
    formats: list[tuple[str, ...]] = []

    def choose(path: Path, tied: tuple[str, ...], /) -> str:
        formats.append(tied)
        return tied[0]

    run.library.write('tied.bin', TIED)
    run.library.detect(choose_format=choose)
    assert len(formats) == 1
    return formats[0]


def _statuses(summary: FixdatSummary) -> dict[str, str]:
    return {dat.name: dat.status.value for dat in summary.dats}


@pytest.mark.parametrize('dat_format', ('fdat', 'logiqx-xml', 'clrmamepro-txt'))
def test_round_trip(dat_format: str, run: Run, get_test_data: Callable[[str], Path]) -> None:
    '''Exactly the files that were removed MUST be listed, and match on their own. Nothing MUST be written once they are back.'''
    games = {
        'Set': {f'{name}.bin': name.encode() * 50 for name in 'abcd'},
        'ROM': {'game.gb': synthetic_gb_rom(0)},
        'Kept': {'other.gb': synthetic_gb_rom(0x80)},
        'Disc': _image(run, get_test_data) | {'Disc.gdi': b'sheet'},
    }
    run.library.dat('dat', games)
    removed = {'Set': ('b.bin', 'd.bin'), 'ROM': ('game.gb',)}
    kept = tuple(
        run.library.write(f'kept/{game} {name}.xyz', data)
        for game, files in games.items() if game != 'Disc'
        for name, data in files.items() if name not in removed.get(game, ())
    )
    assert run.missing(dat_format=dat_format) == {game: list(names) for game, names in removed.items()}

    raw = cast('Callable[[Path], ROM]', FORMAT_REGISTRY['unknown-raw'])
    collection = DatabaseCollection.scan(run.output)
    for path in kept:
        assert collection.match(raw(path), minimum=MatchKind.PARTIAL) == ()

    for game, names in removed.items():
        for name in names:
            path = run.library.write(f'found/{name}.xyz', games[game][name])
            match, = collection.match(raw(path), minimum=MatchKind.PARTIAL)
            assert (match.entry.name, [item.item.name for item in match.items]) == (game, [name])
            assert match.kind is (MatchKind.PARTIAL if len(names) > 1 else MatchKind.EXACT)

    assert _statuses(run(dat_format=dat_format)) == {'dat': 'complete'}
    assert run.files() == []


@pytest.mark.parametrize('cached', (False, True))
@pytest.mark.parametrize('listed', ('original', 'patched', 'patch', 'other'))
def test_patched(listed: str, cached: bool, cached_run: Run) -> None:
    '''A ROM MUST count with and without its patches, and a patch as a file, also if the ROM cache knows the ROM.'''
    original = synthetic_gb_rom(0)
    patched = original[:-1] + b'\x55'
    patch = IPSPatch.generate(BytesIO(original), BytesIO(patched))
    library = cached_run.library
    library.dat('dat', {'Game': {'file': {'original': original, 'patched': patched, 'patch': patch, 'other': b'other'}[listed]}})
    library.write('game.gb', original)
    wait_for_new_timestamp(library.write('game.ips', patch))

    if cached:
        run_manage(
            ManageOptions(source=library.roms, target=cached_run.directory / 'target', dats=(library.dats,)), config=cached_run.config,
            frontend=ManageFrontend(),
        )

    expected = {'Game': ['file']} if listed == 'other' else {}
    assert cached_run.missing() == expected
    assert cached_run.missing() == expected
    assert cached_run.missing(autopatch=False) == ({} if listed in {'original', 'patch'} else {'Game': ['file']})


@pytest.mark.parametrize('listed', (True, False))
def test_broken_patch(listed: bool, run: Run) -> None:
    '''A patch that cannot be applied MUST NOT hide the ROM beside it.'''
    data = synthetic_gb_rom(0)
    run.library.write('game.gb', data)
    run.library.write('game.bps', b'BPS1' + bytes(20))
    run.library.dat('dat', {'Game': {'game.gb': data if listed else b'other'}})

    assert run.missing() == ({} if listed else {'Game': ['game.gb']})


@pytest.mark.parametrize('name', ('240pee.nes', 'synthetic-ds-supercard.nds'))
def test_header(name: str, run: Run, get_test_data: Callable[[str], Path]) -> None:
    '''A ROM MUST count without the header that the DAT leaves out, and as it is.'''
    data = get_test_data(name).read_bytes()
    path = run.library.write(name, data)
    (fmt, _), *_ = FORMAT_REGISTRY.detect_format(path)
    forms = {str(index): view.data.read() for index, view in enumerate(fmt(path).match_views)}
    run.library.dat('dat', {'Forms': forms, 'Gone': {'gone': b'gone'}})

    assert len(set(forms.values())) > 1 and data in forms.values()
    headerless = [key for key, contents in forms.items() if contents != data]
    assert run.missing() == {'Forms': headerless, 'Gone': ['gone']}


@pytest.mark.parametrize('cached', (False, True))
@pytest.mark.parametrize('position', (0, 1))
def test_tied(position: int, cached: bool, cached_run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''If formats match a file equally well, each of them MUST count, without asking for one.'''
    library = cached_run.library
    extra = library.write('extra.dat', b'extra')
    formats = _tied_formats(cached_run)
    wait_for_new_timestamp(library.roms / 'tied.bin')

    if cached:
        library.dat('dat', {'Other': {'other': b'other'}})
        cached_run()

    # The other formats see nothing, and claim another file.
    for name in formats[:position] + formats[position + 1:]:
        monkeypatch.setattr(FORMAT_REGISTRY[name], 'match_views', property(lambda self: ()))
        monkeypatch.setattr(FORMAT_REGISTRY[name], 'secondary_paths', property(lambda self: (extra,)))

    library.dat('dat', {'Game': {'tied': TIED}, 'Extra': {'extra': b'extra'}})
    assert cached_run.missing() == {}


def test_tied_unusable(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''If a file cannot be loaded in one of the tied formats, the others MUST count.'''
    def fail(self: ROM) -> tuple[Path, ...]:
        raise FRITException('broken')

    monkeypatch.setattr(FORMAT_REGISTRY[_tied_formats(run)[0]], 'secondary_paths', property(fail))
    run.library.dat('dat', {'Game': {'tied': TIED}})
    assert _statuses(run()) == {'dat': 'complete'}


@pytest.mark.parametrize('raw_fallback', (True, False))
def test_incomplete_disc(raw_fallback: bool, run: Run) -> None:
    '''The tracks of a sheet that names a missing one MUST count as plain data, and a warning MUST say if that is off.'''
    sheet = ''.join(f'FILE "{number}.trk" BINARY\n  TRACK 0{number} MODE1/2352\n    INDEX 01 00:00:00\n' for number in (1, 2)).encode()
    run.library.write('disc.cue', sheet)
    run.library.write('1.trk', b'\1' * 2352)
    run.library.dat('dat', {'Disc': {'disc.cue': sheet, '1.trk': b'\1' * 2352, '2.trk': b'\2' * 2352}})

    assert run.missing(raw_fallback=raw_fallback) == {'Disc': ['2.trk'] if raw_fallback else ['disc.cue', '1.trk', '2.trk']}
    assert any('raw_fallback' in message for message in run.frontend.warnings) is not raw_fallback


@pytest.mark.parametrize('configured', (True, False))
def test_raw_fallback(configured: bool, run: Run) -> None:
    '''Without the option, the configuration MUST decide whether files that no format recognizes are matched.'''
    run.config = run.config.model_copy(update={'raw_fallback': configured})
    run.library.write('plain.xyz', b'plain')
    run.library.dat('dat', {'Game': {'plain': b'plain'}})
    summary = run(raw_fallback=None)

    assert summary.settings['raw_fallback'] is configured
    assert _statuses(summary) == {'dat': 'complete' if configured else 'written'}


@pytest.mark.parametrize('lacking', (True, False))
def test_partial_image(lacking: bool, run: Run, get_test_data: Callable[[str], Path]) -> None:
    '''The tracks in an image that lacks one MUST count, but not its sheet.'''
    tracks = _image(run, get_test_data)
    more = {'more.bin': b'more'} if lacking else {}
    run.library.dat('dat', {'Disc': {'Disc.gdi': b'sheet', **tracks, **more}})
    assert run.missing() == ({'Disc': ['Disc.gdi', 'more.bin']} if lacking else {})

    if lacking:
        run.library.write('more.xyz', b'more')
        assert run.missing() == {'Disc': ['Disc.gdi']}


def test_other_sheet(run: Run) -> None:
    '''A loose sheet that differs from the one in the DAT MUST be missing.'''
    write_companion_cue(run.library.roms)
    names = ('disc.bin', 'disc.cdt', 'disc.sbi')
    run.library.dat('dat', {'Disc': {'Disc.cue': b'other', **{name: (run.library.roms / name).read_bytes() for name in names}}})
    assert run.missing() == {'Disc': ['Disc.cue']}


def test_unreadable_files(run: Run) -> None:
    '''If a folder or a file cannot be read, only what is in it MUST be missing, and it MUST be reported.'''
    require_permissions(run.directory)
    files = {name: name.encode() for name in ('201-p1.p1', '201-c1.c1', '201-m1.m1')}

    for name, data in files.items():
        run.library.write(f'set/{name}', data)
    run.library.write('locked/rom', b'rom')
    run.library.dat('dat', {'Set': files, 'Game': {'rom': b'rom'}})
    assert run.missing() == {}

    (run.library.roms / 'set' / '201-c1.c1').chmod(0)
    (run.library.roms / 'locked').chmod(0)

    try:
        assert run.missing() == {'Set': ['201-c1.c1'], 'Game': ['rom']}
        summary = run()
    finally:
        (run.library.roms / 'locked').chmod(0o755)

    assert {'locked', '201-c1.c1'} <= {failure.path.name for failure in summary.errors}
    assert summary.incomplete


@pytest.mark.parametrize('hashes', (('crc32',), ('crc32', 'md5', 'sha1')))
@pytest.mark.parametrize('container', ('zip', '7z', 'gzip'))
def test_damaged_archive(container: str, hashes: tuple[str, ...], run: Run) -> None:
    '''A file in an archive that does not have its recorded checksum MUST NOT count, while the others in it MUST.'''
    good, bad = b'good' * 50, b'bad!' * 50
    files = {'good.xyz': good, 'bad.xyz': bad}

    if container == 'gzip':
        run.library.write('good.xyz', good)
        path = run.library.write('bad.xyz.gz', gzip.compress(bad, 0))
    elif container == 'zip':
        path = run.library.zip('pack.zip', files)
    else:
        path = run.library.roms / 'pack.7z'
        with SevenZipFile(path, 'w', filters=[{'id': FILTER_COPY}]) as archive:
            for name, data in files.items():
                archive.writestr(data, name)

    # The data is not compressed, so only its checksum becomes wrong, and the recorded one is still that in the DAT.
    content = path.read_bytes()
    assert content.count(bad) == 1
    path.write_bytes(content.replace(bad, b'BAD!' + bad[4:]))

    def element(name: str, data: bytes) -> str:
        digests = {'crc32': f'crc="{zlib.crc32(data):08x}"'} | {
            digest: f'{digest}="{hashlib.new(digest, data, usedforsecurity=False).hexdigest()}"' for digest in ('md5', 'sha1')
        }
        return f'<rom name="{name}" size="{len(data)}" {" ".join(digests[digest] for digest in hashes)}/>'

    _write_dat(run, 'dat', f'<game name="Game">{element("good", good)}{element("bad", bad)}</game>')
    assert run.missing() == {'Game': ['bad']}
    assert [failure.path.name for failure in run().errors] == ['bad.xyz.gz' if container == 'gzip' else 'bad.xyz']


def test_set_with_damaged_member(run: Run) -> None:
    '''If one file of a set in an archive is damaged, the others MUST count, and only the damaged one MUST be reported.'''
    files = {name: name.encode() * 9 for name in ('201-p1.p1', '201-c1.c1', '201-m1.m1')}
    path = run.library.zip('set.zip', files)
    content = bytearray(path.read_bytes())
    content[content.index(files['201-c1.c1'])] ^= 0xff
    path.write_bytes(content)
    run.library.dat('dat', {'Set': files})

    assert run.missing() == {'Set': ['201-c1.c1']}
    assert [failure.path.name for failure in run().errors] == ['201-c1.c1']


def test_failed_identifiers(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''If only the identifiers of a ROM fail, its data MUST count without an error, unlike if nothing can be matched.'''
    match = DatabaseCollection.match_subject_filtered

    def fail(*_: object, **__: object) -> None:
        raise ValueError('no match')

    def without_identifiers(self: DatabaseCollection, subject: Any, /, **kwargs: Any) -> Any:
        return fail() if subject.identifier('libretro_crc') is not None else match(self, subject, **kwargs)

    data = synthetic_gb_rom(0)
    run.library.write('game.gb', data)
    run.library.dat('dat', {'Game': {'game.gb': data}})
    monkeypatch.setattr(DatabaseCollection, 'match_subjects_filtered', fail)
    monkeypatch.setattr(DatabaseCollection, 'match_subject_filtered', without_identifiers)
    summary = run()
    assert (summary.errors, _statuses(summary)) == ((), {'dat': 'complete'})

    monkeypatch.setattr(DatabaseCollection, 'match_subject_filtered', fail)
    summary = run()
    assert ([failure.error for failure in summary.errors], _statuses(summary)) == (['no match'], {'dat': 'written'})


def test_container_in_one_form(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''If a path cannot be loaded in one form, and is a container in another, the files in it MUST count, and the error MUST be kept.'''
    archive = run.library.zip('pack.zip', {'a.xyz': b'a'})
    run.library.dat('dat', {'Game': {'a': b'a', 'other': b'other'}})
    scan = selection._scan_forms

    def scan_forms(paths: tuple[Path, ...], options: Any, *args: Any) -> Any:
        broken = selection._Form(result=selection.ScanResult(error='bad patch'))
        return tuple(
            (broken,) if options.autopatch and path == archive else forms
            for path, forms in zip(paths, scan(paths, options, *args), strict=True)
        )

    monkeypatch.setattr(selection, '_scan_forms', scan_forms)
    assert run.missing() == {'Game': ['other']}
    assert run.frontend.observer.errors == ['pack.zip']


def test_statuses(run: Run) -> None:
    '''Each DAT MUST get its own status, in the order of the DATs, and only those that lack files a fixdat.'''
    run.library.write('a', b'a')
    run.library.dat('1 complete', {'Game': {'a': b'a'}})
    _write_dat(run, '2 sizes', '<game name="Game"><rom name="a" size="1"/></game>')
    run.library.dat('3 lacking', {'Game': {'a': b'a', 'b': b'b'}, 'Other': {'c': b'c'}})
    _write_dat(run, '4 empty', '')
    run.library.dat('5 absent', {'Game': {'d': b'd'}})
    summary = run()
    _, sizes, lacking, _, absent = summary.dats

    assert _statuses(summary) == {
        '1 complete': 'complete', '2 sizes': 'unchecked', '3 lacking': 'written', '4 empty': 'unchecked', '5 absent': 'written',
    }
    assert [path.name for path in run.files()] == [f'{name}{SUFFIX}.fdat' for name in ('3 lacking', '5 absent')]
    assert [lacking.path, absent.path] == run.files()
    assert (lacking.games_missing, lacking.files_missing, lacking.absent, absent.absent, summary.matched) == (2, 2, False, True, 1)
    assert (sizes.files_uncheckable, sizes.games_uncheckable, lacking.reason) == (1, ('Game',), None)
    assert (run.frontend.totals, run.frontend.written) == ([2], 2)
    assert not summary.incomplete and not summary.unchecked

    skipped = run(skip_absent_dats=True).dats[4]
    assert (skipped.status, skipped.files_missing, skipped.absent) == (DatStatus.SKIPPED, 1, True)
    assert [path.name for path in run.files()] == [f'3 lacking{SUFFIX}.fdat']


@pytest.mark.parametrize(('body', 'hashes', 'reason'), (
    ('<game name="Game"><rom name="a" size="1"/></game>', None, 'None of its files has any of the hashes'),
    ('<game name="Game"><rom name="a" size="1" crc="00000000"/></game>', ('sha1',), 'matched by (sha1)'),
    ('<game name="Game"><rom name="a" size="1" crc="00000000" status="nodump"/></game>', None, 'None of its files'),
    ('<game name="Game"/>', None, 'None of its files'),
    ('', None, 'It has no entries'),
    ('<game name="Left out"><rom name="a" size="1" crc="00000000"/></game>', None, 'The filters leave out all'),
))
def test_unchecked(body: str, hashes: tuple[str, ...] | None, reason: str, run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''If no DAT has a file that can be checked, the collection MUST NOT be read, and the reason MUST be given.'''
    monkeypatch.setattr(fixdat, 'collect_records', lambda *_, **__: pytest.fail('The collection was read'))
    _write_dat(run, 'dat', body)
    options: dict[str, Any] = {} if hashes is None else {'match_hashes': hashes}
    summary = run(entry_filter=build_filter(filter_regex_exclude=['Left out']), **options)

    assert summary.unchecked and not summary.incomplete
    assert reason in str(summary.dats[0].reason)
    assert len(run.frontend.warnings) == 1 and reason in run.frontend.warnings[0]
    assert not run.output.exists()


def test_uncheckable(run: Run) -> None:
    '''Files that cannot be checked MUST NOT be listed, also beside missing ones, but the summary MUST name their games, unless no dump exists.'''
    sizes = '<rom name="sheet" size="1"/><rom name="dump" size="1" status="nodump"/>'
    _write_dat(run, 'dat', f'<game name="Lacking">{_rom("a", b"a")}{sizes}</game><game name="Complete">{_rom("b", b"b")}{sizes}</game>')
    run.library.write('b', b'b')
    dat, = run().dats

    assert (dat.status, dat.files_missing, dat.files_uncheckable) == (DatStatus.WRITTEN, 1, 2)
    assert dat.games_uncheckable == ('Lacking', 'Complete')
    assert run.missing() == {'Lacking': ['a']}


def test_filter(run: Run) -> None:
    '''Entries that the filter leaves out MUST neither be missing nor count as present.'''
    run.library.write('a', b'a')
    run.library.dat('dat', {'Game (USA)': {'a': b'a'}, 'Game (Japan)': {'b': b'b'}, 'Other (Japan)': {'c': b'c'}})
    usa, japan = (build_filter(filter_regex=[region]) for region in ('USA', 'Japan'))
    complete, lacking = run(entry_filter=usa).dats[0], run(entry_filter=japan)

    assert (complete.status, complete.filtered) == (DatStatus.COMPLETE, 2)
    dat = lacking.dats[0]
    assert (dat.files_missing, dat.filtered, dat.absent, lacking.matched) == (2, 1, True, 1)
    assert 'Filters were used' in str(load(run.files()[0]).metadata.comment)
    assert _statuses(run(entry_filter=japan, skip_absent_dats=True)) == {'dat': 'skipped'}


def test_executor(run: Run) -> None:
    '''An unchecked DAT between others MUST NOT shift the results, with and without an executor.'''
    for index in range(9):
        run.library.write(str(index), str(index).encode())
    run.library.dat('a', {'Game': {'1': b'1', 'x': b'x'}})
    _write_dat(run, 'b', '')
    run.library.dat('c', {'Game': {'2': b'2', 'y': b'y'}})
    alone = run()

    assert _statuses(alone) == {'a': 'written', 'b': 'unchecked', 'c': 'written'}
    assert [[item.name for item in load(path)[0].items] for path in run.files()] == [['x'], ['y']]
    with ThreadPoolExecutor(2) as executor:
        assert replace(run(executor=executor), warnings=()) == replace(alone, warnings=())


@pytest.mark.sandbox_unsafe
def test_workers(run: Run) -> None:
    '''The result MUST be the same with worker processes.'''
    original = synthetic_gb_rom(0)
    run.library.write('game.gb', original)
    run.library.write('game.ips', IPSPatch.generate(BytesIO(original), BytesIO(original[:-1] + b'\x55')))
    run.library.write('tied.bin', TIED)
    run.library.write('damaged.xyz.gz', gzip.compress(b'damaged')[:-6])
    run.library.dat('a', {'Game': {'game.gb': original, 'patched': original[:-1] + b'\x55', 'tied': TIED, 'x': b'x'}})
    _write_dat(run, 'b', '')
    run.library.dat('c', {'Game': {'y': b'y'}})
    alone = run()

    with ProcessPoolExecutor(2) as executor:
        assert run(executor=executor) == alone
    assert [dat.files_missing for dat in alone.dats] == [1, 0, 1]
    assert [failure.path.name for failure in alone.errors] == ['damaged.xyz.gz']


def test_sources(run: Run, tmp_path: Path) -> None:
    '''A DAT MUST be used once, where it was found first, and DATs MUST be found in the configuration and in databases.'''
    require_symlinks(tmp_path)
    first, second = (run.library.dat(name, {name: {name: name.encode()}}) for name in ('a', 'b'))
    link = tmp_path / 'link.dat'
    link.symlink_to(second)

    assert list(_statuses(run(link, run.library.dats, first, run.library.dats / '..' / 'dats' / 'a.dat'))) == ['b', 'a']
    assert list(_statuses(run(DatabaseID(id='test')))) == ['a', 'b']
    with pytest.raises(FixdatDatError, match='Unknown database'):
        run(DatabaseID(id='other'))

    with pytest.raises(FixdatUsageError, match='no source DATs'):
        run(dats=())
    run.config = run.config.model_copy(update={'dats': run.library.dats})
    assert list(_statuses(run(dats=()))) == ['a', 'b']


@pytest.mark.parametrize('kind', ('same', 'parent', 'dats', 'file', 'below-file'))
@pytest.mark.parametrize('linked', (False, True))
def test_refused_output(kind: str, linked: bool, run: Run, tmp_path: Path) -> None:
    '''An output that would be mixed with the collection or the source DATs, or that is no directory, MUST be refused, also as a link.'''
    run.library.dat('dat', {'Game': {'a': b'a'}})
    file = tmp_path / 'file'
    file.touch()
    output = {'same': run.library.roms, 'parent': tmp_path, 'dats': run.library.dats, 'file': file, 'below-file': file / 'output'}[kind]

    if linked and kind != 'below-file':
        require_symlinks(tmp_path)
        (tmp_path / 'link').symlink_to(output)
        output = tmp_path / 'link'

    with pytest.raises(FixdatUsageError, match='output: '):
        run_fixdat(run.options(output=output), config=run.config, frontend=run.frontend)
    assert not any(SUFFIX in path.name for path in tmp_path.rglob('*'))


def test_unwritable_output(run: Run, tmp_path: Path) -> None:
    '''An output in a directory that cannot be written to MUST be refused.'''
    require_permissions(tmp_path)
    run.library.dat('dat', {'Game': {'a': b'a'}})
    folder = tmp_path / 'folder'
    folder.mkdir()
    folder.chmod(0o500)
    with pytest.raises(FixdatUsageError, match='not writable'):
        run_fixdat(run.options(output=folder / 'output'), config=run.config, frontend=run.frontend)


def test_output_in_source(run: Run) -> None:
    '''ROMs in an output inside the collection MUST count, and earlier fixdats MUST NOT be replaced.'''
    output = run.library.roms / 'fixdats'
    run.library.write('fixdats/rom', b'rom')
    run.library.dat('dat', {'Game': {'rom': b'rom', 'b': b'b'}})
    options = run.options(output=output)

    assert [dat.files_missing for dat in run_fixdat(options, config=run.config, frontend=run.frontend).dats] == [1]
    with pytest.raises(FixdatUsageError, match='already exists'):
        run_fixdat(options, config=run.config, frontend=run.frontend)


def test_existing_output(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A file that exists MUST stop the run before the scan, also for a complete DAT, and MUST be kept if it is created later.'''
    run.library.write('a', b'a')
    run.library.dat('dat', {'Game': {'a': b'a'}})
    run.output.mkdir()
    existing = run.output / f'dat{SUFFIX}.fdat'
    existing.write_bytes(b'kept')

    with monkeypatch.context() as patch:
        patch.setattr(fixdat, 'collect_records', lambda *_, **__: pytest.fail('The collection was read'))
        with pytest.raises(FixdatUsageError, match='already exists'):
            run_fixdat(run.options(), config=run.config, frontend=run.frontend)

    existing.unlink()
    run.library.dat('dat', {'Game': {'b': b'b'}})
    monkeypatch.setattr(fixdat, 'check_dats', lambda _: existing.write_bytes(b'kept'))
    with pytest.raises(FileExistsError):
        run_fixdat(run.options(), config=run.config, frontend=run.frontend)
    assert existing.read_bytes() == b'kept'
    assert run.files() == [existing]


def test_file_names(run: Run) -> None:
    '''The names of the files MUST be usable, different, and independent of which DATs are complete, and the headers MUST be whole.'''
    run.library.write('a', b'a')
    long = '\u540d' * 100
    titles = ('Same', 'same', 'Same', f'{long}/x', f'{long}/y', 'a:b')
    for number, title in enumerate(titles, 1):
        _write_dat(run, str(number), f'<game name="Game">{_rom("x", b"a" if number == 2 else b"x")}</game>', title=title)
    summary = run()
    names = [None if dat.path is None else dat.path.name for dat in summary.dats]

    assert names[:3] == [f'Same{SUFFIX}.fdat', None, f'Same{SUFFIX}-2.fdat']
    assert names[5] == f'a_b{SUFFIX}.fdat'
    assert names[3] != names[4] and str(names[3]).startswith('\u540d' * 60)
    assert all(name is None or len(name.encode()) <= 255 for name in names)
    assert [load(dat.path).metadata.name for dat in summary.dats if dat.path is not None] == [
        f'{title}{SUFFIX}' for number, title in enumerate(titles, 1) if number != 2
    ]


def test_header_data(run: Run) -> None:
    '''The header MUST say what the fixdat is, without the authors of the source DAT, and without a local path.'''
    require_permissions(run.directory)
    fields = {
        'version': '1.2', 'date': '2020', 'author': 'Somebody', 'email': 'nobody@example.com', 'homepage': 'Home', 'url': 'https://example.com',
        'comment': 'Remark', 'category': 'Kind',
    }
    header = ''.join(f'<{key}>{value}</{key}>' for key, value in fields.items())
    _write_dat(run, 'dat', f'<game name="Game">{_rom("x", b"x")}</game>', f'{header}<clrmamepro header="nes.xml"/>')
    run.library.write('locked', b'x').chmod(0)
    run()
    path, = run.files()
    metadata = load(path).metadata

    assert (metadata.name, metadata.description, metadata.date) == (f'dat{SUFFIX}', f'dat{SUFFIX}', '2026-12-28')
    assert (metadata.version, metadata.category) == ('1.2', 'Kind')
    assert (metadata.author, metadata.homepage, metadata.url) == (None, None, None)
    assert 'dat, version 1.2.' in str(metadata.comment) and '1 paths' in str(metadata.comment) and 'Filters' not in str(metadata.comment)
    text = path.read_text(encoding='utf-8')
    assert 'nes.xml' in text
    assert not any(value in text for value in (str(run.directory), 'nobody', 'Somebody', 'Remark'))


def test_references(run: Run) -> None:
    '''What a game says about games and files that are not listed MUST be removed, and the rest MUST be kept.'''
    run.library.write('a', b'a')
    shared, present = _rom('shared', b'shared', 'merge="shared"'), _rom('own', b'own', 'merge="present"')
    _write_dat(run, 'dat', ''.join((
        f'<game name="Complete" id="1">{_rom("a", b"a")}</game>',
        f'<game name="Clone of complete" cloneof="Complete" romof="Complete" sampleof="Complete" cloneofid="1">{shared}</game>',
        f'<game name="Lacking" id="2">{_rom("shared", b"shared")}{_rom("present", b"a")}</game>',
        f'<game name="Clone of lacking" cloneof="Lacking" romof="Lacking" sampleof="Lacking" cloneofid="2">{shared}{present}</game>',
        f'<game name="Only romof" romof="Lacking">{shared}</game>',
        f'<game name="Twice">{_rom("same", b"1")}{_rom("same", b"2")}</game>',
    )))
    run()
    entries = {entry.name: entry for path in run.files() for entry in load(path)}

    def references(name: str) -> dict[str, object]:
        entry = entries[name]
        found = {'parent': entry.parent} | {key: entry.extra.get(key) for key in ('romof', 'sampleof', 'cloneofid')}
        return {key: value for key, value in found.items() if value is not None}

    assert references('Clone of complete') == {}
    assert references('Clone of lacking') == {'parent': 'Lacking', 'romof': 'Lacking', 'sampleof': 'Lacking', 'cloneofid': '2'}
    assert references('Only romof') == {'romof': 'Lacking'}
    assert {name: [item.extra.get('merge') for item in entry.items] for name, entry in entries.items()} == {
        'Clone of complete': [None], 'Lacking': [None], 'Clone of lacking': ['shared', None], 'Only romof': ['shared'], 'Twice': [None, None],
    }


@pytest.mark.parametrize('alone', (True, False))
def test_unrecordable(alone: bool, run: Run) -> None:
    '''A missing file of which the format can hold no hash MUST be named in the summary, and never be listed or forgotten.'''
    _write_fdat(run, {'weak': {'xxh3_64': '0' * 16}} | ({} if alone else {'good': {'sha1': '0' * 40}}))
    summary = run(dat_format='logiqx-xml', match_hashes=('sha1', 'xxh3_64'))
    dat, = summary.dats

    assert (dat.status, dat.files_missing) == ((DatStatus.UNWRITABLE, 1) if alone else (DatStatus.WRITTEN, 2))
    assert dat.unrecordable == {'Game': ('weak',)}
    assert summary.incomplete
    assert [[item.name for item in load(path)[0].items] for path in run.files()] == ([] if alone else [['good']])


def test_omitted_entry(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The files of a game that the format leaves out as a whole MUST be named in the summary.'''
    run.library.dat('dat', {'Game': {'a': b'a', 'b': b'b'}, 'Other': {'c': b'c'}})
    monkeypatch.setattr(FDATFile, '_writable_entry', classmethod(lambda cls, entry: entry.name != 'Game'))
    summary = run()
    assert summary.dats[0].unrecordable == {'Game': ('a', 'b')}
    assert summary.dats[0].losses == {}
    assert summary.incomplete


def test_losses(run: Run) -> None:
    '''Other data that the format cannot hold MUST be counted by field, and MUST NOT make the run incomplete.'''
    _write_fdat(run, {name: {'sha1': digit * 40, 'xxh3_64': '0' * 16} for name, digit in (('a', '0'), ('b', '1'))})
    summary = run(dat_format='logiqx-xml')
    assert list(summary.dats[0].losses.values()) == [2]
    assert not summary.incomplete


def test_hashes(run: Run) -> None:
    '''Hashes that the format cannot hold MUST be refused, and those that are not matched by default MUST cause a warning.'''
    _write_fdat(run, {'a': {'xxh3_64': '0' * 16}})
    with pytest.raises(FixdatUsageError, match='match_hashes: logiqx-xml DAT files can hold none'):
        run(dat_format='logiqx-xml', match_hashes=('xxh3_64',))
    assert run.missing(match_hashes=('xxh3_64',)) == {'Game': ['a']}
    assert 'match_hashes is needed' in run.frontend.warnings[0]


@pytest.mark.parametrize(('options', 'message'), (
    ({'dat_format': 'openmsx-xml'}, 'cannot be written'),
    ({'flags': {'nothing': True}}, 'nothing'),
    ({'dats': (DatSelection.DEFAULT,)}, 'No default DAT path'),
    ({'dats': (DatSelection.NONE,)}, 'a source DAT is needed'),
    ({'source': 'missing'}, 'not an existing directory'),
))
def test_usage_errors(options: dict[str, Any], message: str, run: Run, tmp_path: Path) -> None:
    '''Options that cannot be used MUST be found without loading a DAT.'''
    if 'source' in options:
        options = {'source': tmp_path / options['source']}
    with pytest.raises(FixdatUsageError, match=message):
        check_options(run.options(**options), config=run.config)


def test_no_databases(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''If all databases are selected and there are none, this MUST be an error with the DATs.'''
    monkeypatch.setattr('frit.frontend._common.dat_source.database_plugins', dict)
    with pytest.raises(FixdatDatError, match='No databases'):
        run(DatSelection.ALL)


def test_wrong_directory(run: Run) -> None:
    '''If nothing matched, a warning MUST say that the directory may be the wrong one.'''
    run.library.write('a', b'a')
    run.library.dat('dat', {'Game': {'b': b'b'}})
    assert run().matched == 0
    assert 'wrong directory' in run.frontend.warnings[-1]


def test_unreadable_source(run: Run) -> None:
    '''A collection that cannot be read at all MUST be an error, and MUST NOT be listed as missing.'''
    require_permissions(run.directory)
    run.library.dat('dat', {'Game': {'b': b'b'}})
    run.library.roms.chmod(0)

    try:
        with pytest.raises(OSError, match='Cannot read'):
            run()
    finally:
        run.library.roms.chmod(0o755)
    assert run.files() == []


@pytest.mark.parametrize('step', ('load', 'scan', 'find', 'write'))
def test_changed_dat(step: str, run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A DAT that is damaged, or changes in any step, MUST be an error with the DAT, and nothing MUST be written.'''
    path = run.library.dat('dat', {'Game': {'a': b'a'}})
    run.library.write('b', b'b')

    def after_change(function: Callable[..., Any]) -> Callable[..., Any]:
        def call(*args: Any) -> Any:
            wait_for_new_timestamp(path)
            os.utime(path)
            return function(*args)
        return call

    def fail(*_: object) -> None:
        raise SourceChanged('dat.dat changed')

    match step:
        case 'load':
            path.write_text('<?xml version="1.0"?><datafile><game name="cut">', encoding='utf-8')
        case 'scan':
            monkeypatch.setattr(selection, '_scan_forms', after_change(selection._scan_forms))
        case 'find':
            monkeypatch.setattr(fixdat, '_reduce', fail)
        case 'write':
            monkeypatch.setattr(fixdat, '_reduce', after_change(fixdat._reduce))

    with pytest.raises(FixdatDatError, match=r'dat\.dat'):
        run()
    assert not run.output.exists()


def test_unloadable_dats_in_worker(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''If a worker process cannot load the DATs, the run MUST stop, as everything would be missing.'''
    def fail(*_: object) -> None:
        raise OSError('gone')

    run.library.write('a', b'a')
    run.library.dat('dat', {'Game': {'a': b'a'}})
    monkeypatch.setattr(selection, 'worker_collection', fail)
    with ThreadPoolExecutor(1) as executor, pytest.raises(FixdatDatError, match='gone'):
        run(executor=executor)


@pytest.mark.parametrize('threads', (0, 1))
def test_cancel(threads: int, run: Run) -> None:
    '''A run that is cancelled at any check MUST write nothing, and say so.'''
    for index in range(3):
        run.library.write(f'{index}/rom', str(index).encode())
    run.library.dat('dat', {'Game': {'a': b'a'}})
    checks = 0

    def cancelled() -> bool:
        nonlocal checks
        checks += 1
        return checks > limit

    with ThreadPoolExecutor(threads) if threads else nullcontext() as executor:
        for limit in range(100):
            checks = 0
            summary = run(cancelled=cancelled, executor=executor)

            if summary.stopped is None:
                break

            assert (summary.data['stopped'], summary.dats) == ('cancelled', ())
            assert run.files() == []

    assert len(run.files()) == 1
    # Before the DATs, before and during the scan, after it, and before writing.
    assert limit > 4


def test_lost_worker(run: Run) -> None:
    '''A worker process that is lost MUST stop the run with a warning, and nothing MUST be written.'''
    class Breaking(ThreadPoolExecutor):
        __slots__ = ()

        def submit(self: Self, fn: Any, /, *args: Any, **kwargs: Any) -> Future[Any]:
            raise BrokenExecutor

    dat = run.library.dat('dat', {'Game': {'a': b'a'}})
    with Breaking(1) as executor:
        summary = run(dat, executor=executor, shared=True)
    assert summary.data['stopped'] == 'worker-lost'
    assert 'worker process' in run.frontend.warnings[-1]
    assert run.files() == []


def test_failed_write(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''If a fixdat cannot be written, none MUST be left, nor a directory made for them.'''
    write = FDATFile._write

    def fail(cls: Any, metadata: DatabaseMetadata, *args: Any) -> None:
        if str(metadata.name).startswith('b'):
            raise OSError('No space')
        write(metadata, *args)

    for name in ('a', 'b'):
        run.library.dat(name, {'Game': {'x': b'x'}})
    monkeypatch.setattr(FDATFile, '_write', classmethod(fail))
    with pytest.raises(OSError, match='No space'):
        run()
    assert not run.output.exists()


def test_default_frontend(run: Run, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Without a frontend, warnings MUST be logged, and managed databases MUST be loaded.'''
    run.library.dat('dat', {'Game': {'x': b'x'}})
    assert _statuses(run_fixdat(run.options(), config=run.config)) == {'dat': 'written'}
    assert 'wrong directory' in caplog.text

    def collection(plugin: str, *, outdated: Callable[[str], None], incomplete: Callable[[int], None]) -> DatabaseCollection:
        outdated('old')
        incomplete(3)
        return DatabaseCollection.scan(run.library.dats)

    monkeypatch.setattr(fixdat, 'database_plugin', str)
    monkeypatch.setattr(fixdat, 'database_collection', collection)
    run_fixdat(run.options(DatabaseID(id='test'), output=run.directory / 'other'), config=run.config)
    assert 'test database is used: old' in caplog.text and '3 files of the test database' in caplog.text


def test_trimmed(run: Run) -> None:
    '''A file that only a trimmed ROM supplies MUST NOT be missing, and MUST be counted.'''
    first, second = synthetic_gba_rom(1024), synthetic_gba_rom(2048)
    full = {name: data.ljust(0x20000, b'\xff') for name, data in (('first', first), ('second', second))}
    run.library.write('first.gba', first)
    run.library.write('second.gba', second)
    run.library.write('full.gba', full['second'])
    run.library.dat('dat', {'Game': {f'{name}.gba': data for name, data in full.items()}})
    dat, = run().dats
    assert (dat.status, dat.files_missing, dat.files_trimmed) == (DatStatus.COMPLETE, 0, 1)


def test_start_time() -> None:
    '''The time MUST be the local time.'''
    before = datetime.now()
    assert before <= fixdat._start_time() <= datetime.now()


def test_data(run: Run) -> None:
    '''The plain data MUST hold the fields in the documented order.'''
    run.library.dat('dat', {'Game': {'x': b'x'}})
    data = cast('Any', run().data)
    assert list(data) == ['errors', 'dats', 'matched', 'warnings', 'settings', 'stopped']
    assert list(data['dats'][0]) == [
        'name', 'version', 'status', 'reason', 'path', 'absent', 'games_missing', 'files_missing', 'files_uncheckable', 'games_uncheckable',
        'files_trimmed', 'files_headered', 'filtered', 'unrecordable', 'losses',
    ]
    assert data['dats'][0]['path'] == str(run.files()[0])


@pytest.mark.parametrize('match_headered', (True, False))
def test_headered_count(match_headered: bool, run: Run, get_test_data: Callable[[str], Path]) -> None:
    '''A file that is present only through header stripping MUST be counted when that fallback is enabled.'''
    stored = get_test_data('240pee.nes').read_bytes()
    run.library.write('source.nes', stored)
    dat = run.library.dat('headerless', {'Game': {'bare.bin': stored[16:]}})
    result, = run(dat, match_headered=match_headered).dats
    assert (result.files_missing, result.files_headered) == (int(not match_headered), int(match_headered))
