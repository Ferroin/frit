# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the generation of DATs, shared by the frontends.'''

from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING
lazy import errno
lazy import gzip
lazy import hashlib
lazy import os
lazy import shutil
lazy import struct
lazy import zlib

lazy from concurrent.futures import BrokenExecutor, ThreadPoolExecutor
lazy from pathlib import Path, PurePath

import pytest

from frit.frontend._common.generate import GenerateFrontend, GenerateObserver
lazy from frit.config.model import CONFIG_VERSION, CacheConfig, Config
lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.dat.match import MatchKind
lazy from frit.core.dat.registry import DATABASE_REGISTRY
lazy from frit.core.dat.types import DatabaseMetadata
lazy from frit.core.dat.write import DATWriteLossError, writable_format
lazy from frit.core.file.container.zip import _ZipReader
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom import CanonicalData, CanonicalFile
lazy from frit.core.rom.optical.chd.codec import CD_FRAME_SIZE
lazy from frit.frontend._common import generate
lazy from frit.frontend._common.dat_filter import build_filter
lazy from frit.frontend._common.generate import ArchiveMode, GenerateOptions, GenerateUsageError, ROMForm, check_options, run_generate
lazy from frit.frontend._common.manage import ManageFrontend, ManageOptions, run_manage
lazy from frit.frontend._common.rom_cache import close_rom_caches
lazy from frit.frontend._common.scan import ScanFailure
lazy from frit.frontend._common.selection import DetectedROMs, SkipReason
lazy from frit.frontend._common.write import Reflink, StopReason
lazy from tests.core.rom.optical.chd.builder import build_legacy, cht2, compressed_hunk
lazy from tests.disc_descriptors import write_companion_cue
lazy from tests.frontend.rom_library import Library
lazy from tests.helpers import (
    require_file_name,
    require_permissions,
    synthetic_gb_rom,
    synthetic_n64_rom,
    synthetic_nds_rom,
    synthetic_sms_rom,
    synthetic_supercard_header,
    wait_for_new_timestamp,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping
    from concurrent.futures import Executor, Future
    from typing import Any, Final, Self

    from frit.core.dat.base import FileDatabase
    from frit.core.rom.base import ROM
    from frit.core.rom.hash import RecordedDigest
    from frit.frontend._common.generate import GenerateSummary
    from frit.frontend._common.scan import ChooseFormat, ScanObserver
    from frit.frontend._common.selection import FoundROM
    from frit.frontend._common.write import ManageSummary

STARTED: Final = datetime(2026, 12, 27, 14, 38, 0, 999999)
STAMP: Final = 'frit-dat-generate-2026-12-27T14-38-00'

#: The start of a raw sector of a data track in mode 1.
SECTOR: Final = b'\0' + b'\xff' * 10 + b'\0' + b'\0\2\0\1'

#: The files of an arcade set.
ARCADE: Final = {'201-p1.p1': b'p1', '201-c1.c1': b'c1', '201-m1.m1': b'm1'}


def _track(fill: int = 0, sectors: int = 20) -> bytes:
    '''Return a raw data track that no format but the raw one recognizes.'''
    return (SECTOR + bytes([fill]) * (2352 - len(SECTOR))) * sectors


def _sheet(*tracks: str) -> bytes:
    '''Return a CUE sheet with a track in mode 1 for each file.'''
    return ''.join(
        f'FILE "{name}" BINARY\n  TRACK {number:02} MODE1/2352\n    INDEX 01 00:00:00\n' for number, name in enumerate(tracks, 1)
    ).encode()


def _ips(offset: int, data: bytes) -> bytes:
    '''Return an IPS patch that replaces the data at an offset.'''
    return b'PATCH' + offset.to_bytes(3, 'big') + len(data).to_bytes(2, 'big') + data + b'EOF'


def _nes(body: bytes, flags: int = 0) -> bytes:
    return b'NES\x1a' + bytes((1, 1, flags)) + bytes(9) + body


#: The contents of a NES cartridge.
NES_BODY: Final = bytes(range(256)) * 0x60


def _md5(data: bytes) -> str:
    return hashlib.md5(data, usedforsecurity=False).hexdigest()


class Frontend(GenerateFrontend, GenerateObserver):
    '''Records everything that a run reports.'''
    __slots__ = ('chosen', 'errors', 'finished', 'totals', 'warnings')

    def __init__(self: Self) -> None:
        self.chosen: list[tuple[str, ...]] = []
        self.errors: list[str] = []
        self.finished = 0
        self.totals: list[int] = []
        self.warnings: list[str] = []

    def advance(self: Self) -> None:
        self.finished += 1

    def error(self: Self, path: Path, error: str, /) -> None:
        self.errors.append(path.name)

    def __choose(self: Self, path: Path, formats: tuple[str, ...], /) -> str:
        self.chosen.append(formats)
        return formats[0]

    def scanning(self: Self) -> nullcontext[tuple[ChooseFormat, ScanObserver | None]]:
        return nullcontext((self.__choose, None))

    def hashing(self: Self, total: int, /) -> nullcontext[GenerateObserver]:
        self.totals.append(total)
        return nullcontext(self)

    def writing(self: Self, total: int, /) -> nullcontext[GenerateObserver]:
        self.totals.append(total)
        return nullcontext(self)

    def warn(self: Self, message: str, /) -> None:
        self.warnings.append(message)


class Run:
    '''Generates DATs from a library, in the file `out.dat` unless `output` is given.'''
    __slots__ = ('config', 'directory', 'frontend', 'library', 'output')

    def __init__(self: Self, directory: Path) -> None:
        self.directory = directory
        self.library = Library(directory)
        self.config = Config(version=CONFIG_VERSION)
        self.frontend = Frontend()
        self.output = directory / 'out.dat'

    def __call__(
        self: Self, *, executor: Executor | None = None, cancelled: Callable[[], bool] | None = None, shared: bool = False, **options: Any,
    ) -> GenerateSummary:
        base = GenerateOptions(source=self.library.roms, output=self.output)
        self.output.unlink(missing_ok=True)
        return run_generate(
            replace(base, **options), config=self.config, frontend=self.frontend, executor=executor, cancelled=cancelled, shared=shared,
        )

    def load(self: Self, path: Path | None = None) -> FileDatabase:
        '''Load a generated DAT.'''
        path = self.output if path is None else path
        (fmt, _), *_ = DATABASE_REGISTRY.detect_format(path)
        return fmt(path)

    def games(self: Self, path: Path | None = None) -> dict[str, dict[str, str | None]]:
        '''Map the names of the games in a DAT to those of their files, with the MD5 of each.'''
        return {entry.name: {item.name: item.hashes.get('md5') for item in entry.items} for entry in self.load(path)}

    def manage(self: Self, **options: Any) -> ManageSummary:
        '''Copy the library to the directory `target` with the generated DAT, without a folder for the DAT.'''
        defaults: dict[str, Any] = {
            'source': self.library.roms, 'target': self.directory / 'target', 'dats': (self.output,), 'reflink': Reflink.NEVER,
            'dir_dat_name': False,
        }
        return run_manage(ManageOptions(**(defaults | options)), config=self.config, frontend=ManageFrontend())

    def copied(self: Self) -> dict[str, bytes]:
        '''Map the paths of the files that manage() wrote to their data.'''
        target = self.directory / 'target'
        return {path.relative_to(target).as_posix(): path.read_bytes() for path in target.rglob('*') if path.is_file()}


@pytest.fixture
def run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Run:
    '''Return a function that generates a DAT from a library that is empty at first.'''
    monkeypatch.setattr(generate, '_start_time', lambda: STARTED)
    result = Run(tmp_path)
    result.library.roms.mkdir(exist_ok=True)
    return result


@pytest.fixture
def game(run: Run) -> bytes:
    '''Add a ROM, `game.gb`, returning its data.'''
    data = synthetic_gb_rom(0)
    run.library.write('game.gb', data)
    return data


@pytest.fixture
def cached_run(run: Run, tmp_path: Path) -> Iterator[Run]:
    '''A run that uses a ROM cache, also for small files.'''
    run.config = run.config.model_copy(update={'cache': CacheConfig.model_validate({'path': tmp_path / 'cache', 'rom': {'min-hash-size': 0}})})
    yield run
    close_rom_caches()


@pytest.mark.parametrize('dat_format', ('fdat', 'logiqx-xml', 'clrmamepro-txt'))
@pytest.mark.parametrize('name', (
    '240pSuite.pce', '240pSuite.sfc', '240pSuite_emu.md', '240pee.nes', '240pee_mb.gba', 'gb240p.gb', '240pTestSuitePS1.chd',
    'GodMode9i.nds', 'chd-dvd-zstd.chd', 'mcd-synthetic.chd', 'dreamcast-synthetic.chd', 'synthetic.sms', 'synthetic-ds.nds',
    'synthetic-ds-supercard.nds',
))
def test_round_trip(name: str, dat_format: str, run: Run, get_test_data: Callable[[str], Path]) -> None:
    '''Every listed ROM MUST match its DAT exactly, and be copied unchanged by `manage` with it.'''
    data = get_test_data(name).read_bytes()
    path = run.library.write(name, data)
    summary = run(dat_format=dat_format)
    assert (summary.incomplete, summary.entries, summary.reports[0].losses) == (False, 1, ())

    (fmt, _), *_ = FORMAT_REGISTRY.detect_format(path)
    matches = DatabaseCollection((run.load(),)).match(fmt(path), minimum=MatchKind.DERIVED)
    assert [match.kind for match in matches] == [MatchKind.EXACT]

    managed = run.manage()
    assert (managed.errors, managed.incomplete, managed.clashes) == ((), (), ())
    assert run.copied() == {name: data}


def test_rom_weaver_footer(run: Run, get_test_data: Callable[[str], Path]) -> None:
    '''A ROM with the footer of Rom Weaver MUST be listed as it is stored, with its footer.'''
    data = get_test_data('trim/rom-weaver-footer-gba-ff.gba').read_bytes()
    run.library.write('game.gba', data)
    run()
    assert run.games() == {'game': {'game.gba': _md5(data)}}


def test_disc(run: Run) -> None:
    '''All files of a disc MUST be listed under their names, and the copy that `manage` makes MUST be complete.'''
    write_companion_cue(run.library.roms)
    files = {path.name: path.read_bytes() for path in run.library.roms.iterdir()}
    assert not run().incomplete
    assert run.games() == {'disc': {name: _md5(data) for name, data in files.items()}}
    run.manage()
    assert run.copied() == {f'disc/{name}': data for name, data in files.items()}


def test_compressed_files(run: Run) -> None:
    '''A compressed ROM MUST be listed as the file in it, but a compressed track MUST keep the name that its sheet gives it.'''
    rom, track, sheet = synthetic_gb_rom(0), _track(), _sheet('disc.bin.gz')
    run.library.write('game.gb.gz', gzip.compress(rom))
    run.library.write('disc.bin.gz', gzip.compress(track))
    run.library.write('disc.cue', sheet)
    summary = run()

    assert run.games() == {'disc': {'disc.cue': _md5(sheet), 'disc.bin.gz': _md5(track)}, 'game': {'game.gb': _md5(rom)}}
    assert {item.name: item.size for entry in run.load() for item in entry.items}['disc.bin.gz'] == len(track)
    assert summary.data['decoded_names'] == [{'game': 'disc', 'file': 'disc.bin.gz'}]
    assert run.manage().games_written == 2


@pytest.mark.parametrize('archive', (False, True))
def test_arcade_set(archive: bool, run: Run) -> None:
    '''A set MUST be a single game named after its folder or archive, and one of the same name with other data MUST be renamed.'''
    other = ARCADE | {'201-p1.p1': b'other'}
    for folder, files in (('mslug', ARCADE), ('old/mslug', other)):
        if archive:
            run.library.zip(f'{folder}.zip', files)
        else:
            for name, data in files.items():
                run.library.write(f'{folder}/{name}', data)

    run()
    assert run.games() == {
        'mslug': {name: _md5(data) for name, data in ARCADE.items()}, 'mslug - old': {name: _md5(data) for name, data in other.items()},
    }
    assert run.manage().games_written == 2


@pytest.mark.parametrize(('root', 'names'), (('set', ['set']), ('pack.zip', ['a', 'b']), ('pack.zip/sub', ['b'])))
def test_source(root: str, names: list[str], run: Run) -> None:
    '''The source MAY be a set, an archive, or a folder in one.'''
    run.library.zip('pack.zip', {'a.gb': synthetic_gb_rom(0), 'sub/b.gb': synthetic_gb_rom(0)})
    for name, data in ARCADE.items():
        run.library.write(f'set/{name}', data)

    run(source=run.library.roms / root)
    assert sorted(run.games()) == names


def test_same_name(run: Run) -> None:
    '''Different ROMs with the same name MUST both be copied by `manage`, and identical ones MUST be listed once.'''
    first, second = synthetic_gb_rom(0), synthetic_gb_rom(0x80)
    run.library.zip('a.zip', {'sub/game.gb': first})
    run.library.write('b/game.gb', second)
    run.library.write('c/game.gb', first)
    summary = run()
    archived = run.library.roms / 'a.zip/sub/game.gb'

    assert run.games() == {'game - sub': {'game - sub.gb': _md5(first)}, 'game - b': {'game - b.gb': _md5(second)}}
    assert summary.data['duplicates'] == [{'path': str(run.library.roms / 'c/game.gb'), 'same_as': str(archived)}]
    assert sorted(summary.renamed) == [(archived, 'game', 'game - sub'), (run.library.roms / 'b/game.gb', 'game', 'game - b')]
    run.manage()
    assert run.copied() == {'game - sub.gb': first, 'game - b.gb': second}


def test_archive_folder_name(run: Run, game: bytes) -> None:
    '''The name of an archive MUST be added without its extension.'''
    run.library.zip('a.v1.zip', {'game.gb': synthetic_gb_rom(0x80)})
    run()
    assert sorted(run.games()) == ['game', 'game - a.v1']


@pytest.mark.parametrize('archived', (False, True))
@pytest.mark.parametrize('autopatch', (True, False))
def test_patched(autopatch: bool, archived: bool, run: Run) -> None:
    '''The patched data MUST be listed if patches are applied, which they never are to a ROM in an archive.'''
    original = synthetic_gb_rom(0)
    patched = autopatch and not archived
    expected = original[:-1] + b'\x55' if patched else original
    files = {'game.gb': original, 'game.ips': _ips(len(original) - 1, b'\x55')}
    if archived:
        run.library.zip('game.zip', files)
    else:
        for name, data in files.items():
            run.library.write(name, data)

    summary = run(autopatch=autopatch)
    assert run.games() == {'game': {'game.gb': _md5(expected)}}
    assert summary.patched == (('game',) if patched else ())
    assert summary.data['match_options'] == ({} if autopatch else {'autopatch': False})
    run.manage(autopatch=autopatch)
    assert run.copied()['game.gb'] == expected


def _failed(summary: GenerateSummary) -> list[str]:
    '''Return the names of the files that could not be scanned or hashed.'''
    return [*(failure.path.name for failure in summary.errors), *(left.path.name for left in summary.left_out)]


@pytest.mark.parametrize('cached', (False, True))
@pytest.mark.parametrize('hashes', (('crc32',), ('sha1',)))
def test_wrong_recorded_checksum(hashes: tuple[str, ...], cached: bool, cached_run: Run, game: bytes) -> None:
    '''A ROM that does not have the checksum its archive records MUST be left out, even if the ROM cache holds the recorded one.'''
    other = synthetic_gb_rom(0x80)
    archive = cached_run.library.zip('pack.zip', {'other.gb': other})
    content = archive.read_bytes()
    recorded = struct.pack('<I', zlib.crc32(other))
    assert content.count(recorded) == 2
    archive.write_bytes(content.replace(recorded, struct.pack('<I', zlib.crc32(other) ^ 1)))

    if cached:
        wait_for_new_timestamp(archive)
        cached_run.library.dat('dat', {'Game': {'other.gb': other}})
        cached_run.manage(dats=(cached_run.library.dats,))

    summary = cached_run(hashes=hashes)
    assert list(cached_run.games()) == ['game']
    # The module for ZIP archives finds the damage itself if all of the data is read, which may already be during the scan.
    assert _failed(summary) == ['other.gb']
    assert _failed(cached_run(hashes=hashes)) == ['other.gb']


@pytest.mark.parametrize('damaged', (False, True))
@pytest.mark.parametrize('kind', ('stored', 'disc', 'header'))
def test_recorded_digests(kind: str, damaged: bool, run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The digests that an archive records MUST be compared with the data of its files, whatever hashes are selected.'''
    files = {
        'stored': {'game.gb': synthetic_gb_rom(0)}, 'disc': {'disc.cue': _sheet('disc.bin'), 'disc.bin': _track()},
        'header': {'game.nes': _nes(NES_BODY)},
    }[kind]
    name = next(reversed(files))
    run.library.zip('pack.zip', files)
    digests = _ZipReader.member_digests

    def wrong(self: _ZipReader, member: str) -> Mapping[str, RecordedDigest]:
        found = digests(self, member)
        return {key: replace(digest, value='0' * 8) if damaged and member == name else digest for key, digest in found.items()}

    monkeypatch.setattr(_ZipReader, 'member_digests', wrong)
    summary = run(hashes=('sha1',), form=ROMForm.CANONICAL if kind == 'header' else ROMForm.STORED)
    assert [left.name for left in summary.left_out] == ([PurePath(name).stem] if damaged else [])
    assert all('is damaged: its crc32 is' in left.reason and left.phase == 'hash' for left in summary.left_out)
    assert run.output.exists() is not damaged


@pytest.mark.parametrize('form', ('stored', 'canonical'))
def test_second_run_uses_cache(form: str, cached_run: Run, game: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A second run MUST NOT hash unchanged files again, including those whose checksum was verified.'''
    archive = cached_run.library.zip('pack.zip', {'other.gb': synthetic_gb_rom(0x80), 'other.nes': _nes(NES_BODY)})
    # Results for files that were just written are not kept.
    wait_for_new_timestamp(archive)
    cached_run(form=ROMForm(form))
    expected = cached_run.games()
    monkeypatch.setattr('frit.core.rom.hash._hash_stream', lambda *_, **__: pytest.fail('Data was hashed again'))
    assert cached_run(form=ROMForm(form)).left_out == ()
    assert cached_run.games() == expected


@pytest.mark.parametrize('raw_fallback', (False, True))
def test_failed_sheet(raw_fallback: bool, run: Run, game: bytes) -> None:
    '''The files of a sheet with a missing track MUST be left out together with it, even if they could be listed by themselves.'''
    run.library.write('disc.cue', _sheet('disc (Track 1).bin', 'gone.bin'))
    run.library.write('disc (Track 1).bin', _track())
    summary = run(raw_fallback=raw_fallback)

    assert list(run.games()) == ['game']
    left_out, = summary.left_out
    assert (left_out.name, left_out.phase, [path.name for path in left_out.files]) == ('disc', 'scan', ['disc (Track 1).bin'])
    assert 'gone.bin' in left_out.reason and 'disc (Track 1).bin' not in left_out.reason
    assert (summary.errors, dict(summary.skipped), summary.incomplete) == ((), {}, True)


def test_failed_sheet_of_playstation_disc(run: Run, get_test_data: Callable[[str], Path]) -> None:
    '''A track that has a format of its own MUST also be left out for its sheet.'''
    shutil.copyfile(get_test_data('240pTestSuitePS1.bin'), run.library.roms / 'game.bin')
    run()
    assert list(run.games()) == ['game']
    run.library.write('game.cue', _sheet('game.bin', 'gone.bin'))
    assert run().left_out[0].files == (run.library.roms / 'game.bin',)
    assert not run.output.exists()


def test_leftover_sheet(run: Run) -> None:
    '''A sheet that fails MUST NOT take files from a disc that another sheet loads.'''
    run.library.write('disc.bin', _track())
    run.library.write('disc.cue', _sheet('disc.bin'))
    run.library.write('old.cue', _sheet('disc.bin', 'gone.bin'))
    summary = run(raw_fallback=True)

    assert list(run.games()) == ['disc']
    assert [(left.name, left.files) for left in summary.left_out] == [('old', ())]


def test_damaged_sheet(run: Run, game: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    '''For a sheet that cannot be read, only raw tracks with its name in its folder MUST be left out.'''
    def fail(_: object) -> None:
        raise OSError('Unreadable')

    monkeypatch.setattr(generate, 'referenced_names', fail)
    run.library.write('game.cue', _sheet('gone.bin'))
    for index, name in enumerate(('game (Track 1).bin', 'GAME (track 02).bin', 'game two.bin', 'sub/game.bin')):
        run.library.write(name, _track(index))
    summary = run(raw_fallback=True)

    assert sorted(run.games()) == ['game', 'game - sub', 'game two']
    assert sorted(path.name for path in summary.left_out[0].files) == ['GAME (track 02).bin', 'game (Track 1).bin']


def test_damaged_sheet_with_other_files(run: Run) -> None:
    '''Files that cannot be tracks MUST be listed although a sheet with their name cannot be read, but those that may be MUST NOT.'''
    run.library.write('info.cue', b'damaged')
    for name in ('info.txt', 'info.jpg', 'info', 'info.bin', 'info (Track 2).WAV', 'info.iso.gz'):
        data = name.encode() * 100
        run.library.write(name, gzip.compress(data) if name.endswith('.gz') else data)
    run(raw_fallback=True)
    assert sorted(name for items in run.games().values() for name in items) == ['info', 'info.jpg', 'info.txt']


def test_excluded_sheet(run: Run, game: bytes) -> None:
    '''A sheet whose format is excluded MUST be skipped, and not fail, while others still do.'''
    sheet = write_companion_cue(run.library.roms)
    (fmt, _), *_ = FORMAT_REGISTRY.detect_format(sheet)
    summary = run(exclude_rom_formats=(fmt.META.id,))
    # The track is still found by itself, as with `manage`.
    assert (summary.left_out, sorted(run.games())) == ((), ['disc', 'game'])
    assert summary.data['match_options'] == {'exclude_rom_formats': [fmt.META.id]}
    run.library.write('other.cue', _sheet('gone.bin'))
    assert [left.name for left in run(exclude_rom_formats=(fmt.META.id,)).left_out] == ['other']


def test_filtered_sheet(run: Run, game: bytes) -> None:
    '''A sheet that fails but is left out by a filter MUST NOT count as a failure, but its files MUST NOT be listed.'''
    run.library.write('disc.cue', _sheet('disc.bin', 'gone.bin'))
    run.library.write('disc.bin', _track())
    summary = run(raw_fallback=True, exclude_extensions=('cue',))
    assert (list(run.games()), summary.incomplete) == (['game'], False)
    assert summary.data['skipped'] == {'filtered': 2}


def test_compressed_failed_sheet(run: Run) -> None:
    '''A compressed sheet MUST be recognized as one by the name of the file in it.'''
    run.library.write('disc.cue.gz', gzip.compress(_sheet('disc.bin', 'gone.bin')))
    run.library.write('disc.bin', _track())
    assert [(left.name, len(left.files)) for left in run(raw_fallback=True).left_out] == [('disc', 1)]


def test_files_outside_of_folder(run: Run, game: bytes) -> None:
    '''A disc with a file at an absolute path MUST be left out, as the entry would hold a path of this system.'''
    outside = run.directory / 'outside.bin'
    outside.write_bytes(_track())
    run.library.write('disc.cue', _sheet(str(outside)))
    left_out, = run().left_out
    assert left_out.name == 'disc'
    assert list(run.games()) == ['game']


def test_file_without_view(run: Run, game: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A ROM with a file whose data the format does not present MUST be left out.'''
    monkeypatch.setattr(generate, 'file_views', lambda _, files: (None,) * len(files))
    summary = run()
    assert 'does not present the data of these files: game.gb' in summary.left_out[0].reason
    assert (summary.reports, run.output.exists()) == ((), False)


def test_entry_that_does_not_match(run: Run, game: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A ROM that does not match its own entry MUST be left out.'''
    monkeypatch.setattr('frit.core.dat.base.MemoryDatabase.match_subject', lambda *_, **__: ())
    assert 'does not match' in run().left_out[0].reason


@pytest.mark.parametrize('stage', ('before', 'views', 'after'))
def test_file_changes(stage: str, run: Run, game: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A ROM that changes after the scan MUST be left out, whenever that is noticed.'''
    if stage == 'views':
        monkeypatch.setattr(generate, 'describe_views', lambda *_: ())
    else:
        calls = 0
        check = generate.check_unchanged

        def changed(source: Any) -> None:
            nonlocal calls
            calls += 1
            if calls == (1 if stage == 'before' else 2):
                (run.library.roms / 'game.gb').write_bytes(game + game)
            check(source)

        monkeypatch.setattr(generate, 'check_unchanged', changed)

    assert [(left.name, left.phase) for left in run().left_out] == [('game', 'hash')]
    assert not run.output.exists()


def test_unreadable_file(run: Run, game: bytes) -> None:
    '''A file that cannot be read MUST be reported without keeping the others from being listed.'''
    require_permissions(run.directory)
    run.library.write('locked.gb', game).chmod(0)
    summary = run()
    assert ([(failure.path.name, failure.phase) for failure in summary.errors], list(run.games())) == ([('locked.gb', 'scan')], ['game'])
    assert summary.incomplete
    assert [failure['path'] for failure in summary.data['errors']] == [str(run.library.roms / 'locked.gb')]  # type: ignore[attr-defined]


@pytest.mark.parametrize(('options', 'expected'), (
    ({}, ['disc', 'game', 'mslug', 'n64', 'sms']),
    ({'include_extensions': ('.GB', 'z64')}, ['game', 'n64']),
    ({'include_extensions': ('zip',)}, ['mslug']),
    ({'exclude_extensions': ('cue', 'Zip')}, ['game', 'n64', 'sms']),
    ({'include_extensions': ('gb', 'cue'), 'exclude_extensions': ('cue',)}, ['game']),
    ({'include_extensions': ('gz', 'bin')}, []),
    ({'include_extensions': ('', '.')}, ['disc', 'game', 'mslug', 'n64', 'sms']),
))
def test_extensions(options: dict[str, Any], expected: list[str], run: Run, game: bytes) -> None:
    '''The extension of the primary file, without that of its compression, MUST decide about all files of a ROM.'''
    write_companion_cue(run.library.roms)
    run.library.zip('mslug.zip', ARCADE)
    run.library.write('n64.z64.gz', gzip.compress(synthetic_n64_rom()))
    run.library.zip('pack.zip', {'sms.sms': synthetic_sms_rom()})
    summary = run(**options)

    assert sorted(run.games() if expected else ()) == expected
    assert run.output.exists() is bool(expected)
    assert bool(summary.skipped) is (len(expected) != 5)
    assert not summary.incomplete


def test_name_filter(run: Run, game: bytes) -> None:
    '''The name filters MUST be applied to names before any renaming.'''
    run.library.write('a/x.gb', synthetic_gb_rom(0x80))
    run.library.write('b/x.gb', synthetic_gb_rom(0xc0))
    summary = run(entry_filter=build_filter(filter_regex=('^x$',)))
    assert sorted(run.games()) == ['x - a', 'x - b']
    assert summary.data['skipped'] == {'filtered': 1}


@pytest.mark.parametrize(('hashes', 'dat_format', 'recorded', 'warnings'), (
    (('sha256', 'crc32'), 'fdat', {'crc32', 'sha256'}, ()),
    (('crc32',), 'fdat', {'crc32'}, ('only hash',)),
    (('crc32', 'sha512'), 'logiqx-xml', {'crc32'}, ('so they are left out: sha512', 'only hash')),
    (('sha512',), 'fdat', {'sha512'}, ('used for matching by default',)),
))
def test_hashes(hashes: tuple[str, ...], dat_format: str, recorded: set[str], warnings: tuple[str, ...], run: Run, game: bytes) -> None:
    '''Only the selected hashes that the format can hold MUST be recorded, with a warning for selections with a drawback.'''
    summary = run(hashes=hashes, dat_format=dat_format)
    entry, = run.load()
    assert set(entry.items[0].hashes) == recorded
    assert run.frontend.warnings == list(summary.warnings)
    assert all(text in message for text, message in zip(warnings, summary.warnings, strict=True))
    assert summary.reports[0].losses == ()
    assert set(summary.settings['hashes']) == recorded  # type: ignore[call-overload]
    assert summary.data['match_options'] == ({'match_hashes': ['sha512']} if recorded == {'sha512'} else {})


def test_header(run: Run, game: bytes) -> None:
    '''Without a name, the start time MUST name the DAT, and only the values that are given MUST be in its header.'''
    run(output=run.directory)
    metadata = run.load(run.directory / f'{STAMP}.fdat').metadata
    assert metadata == DatabaseMetadata(name=STAMP, description=STAMP)

    run(header=DatabaseMetadata(name='Mine', author='Me'))
    assert run.load().metadata == DatabaseMetadata(name='Mine', description='Mine', author='Me')


def test_default_output(run: Run, game: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Without an output, the DAT MUST be written to the current directory.'''
    monkeypatch.chdir(run.directory)
    run(output=None)
    assert (run.directory / f'{STAMP}.fdat').is_file()


@pytest.mark.parametrize('output', ('new/deep', 'existing', None))
def test_split(output: str | None, run: Run, game: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    '''There MUST be one DAT for each platform, in which names only have to be unique by themselves.'''
    monkeypatch.chdir(run.directory)
    (run.directory / 'existing').mkdir()
    run.library.write('game.sms', synthetic_sms_rom())
    run.library.write('game.xyz', b'?')
    folder = run.directory / (output or '')
    options: dict[str, Any] = {
        'split_by_platform': True, 'raw_fallback': True, 'output': None if output is None else folder,
        'header': DatabaseMetadata(name='N', description='D'),
    }
    summary = run(**options)
    dats = {run.load(path).metadata.name: run.load(path).metadata.description for path in folder.glob('N - *.fdat')}

    assert len(dats) == len(summary.reports) == 3
    assert {'N - Nintendo Game Boy': 'D - Nintendo Game Boy', 'N - Unknown': 'D - Unknown'}.items() <= dats.items()
    assert all(list(run.games(path)) == ['game'] for path in folder.glob('N - *.fdat'))
    assert (summary.renamed, summary.entries) == ((), 3)

    with pytest.raises(GenerateUsageError, match='already exists'):
        run(**options)


@pytest.mark.parametrize(('options', 'message'), (
    ({'dat_format': 'gone'}, 'gone'),
    ({'flags': {'gone': True}}, 'gone'),
    ({'dat_only_filters': ('--no-device',)}, '--no-device cannot be used'),
    ({'hashes': ('sha512',), 'dat_format': 'logiqx-xml'}, 'hashes: logiqx-xml DAT files can hold none'),
    ({'output': 'existing'}, 'already exists'),
    ({'output': 'existing', 'split_by_platform': True}, 'is not a directory'),
    ({'output': 'gone/out.dat'}, 'not an existing directory'),
    ({'output': 'existing/out', 'split_by_platform': True}, 'not an existing directory'),
))
def test_usage_errors(options: dict[str, Any], message: str, run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Options that cannot be used MUST be found before anything is scanned.'''
    (run.directory / 'existing').write_bytes(b'')
    monkeypatch.setattr(generate, 'detect_roms', lambda **_: pytest.fail('The source was scanned'))
    if 'output' in options:
        options = options | {'output': run.directory / options['output']}
    with pytest.raises(GenerateUsageError, match=message):
        run(**options)


def test_unwritable_output(run: Run) -> None:
    '''A directory that cannot be written to MUST be found before the scan.'''
    require_permissions(run.directory)
    folder = run.directory / 'locked'
    folder.mkdir(mode=0o500)
    with pytest.raises(GenerateUsageError, match='is not writable'):
        check_options(GenerateOptions(source=run.library.roms, output=folder))


def test_strict(run: Run, game: bytes) -> None:
    '''With `strict`, nothing MUST be written if the format cannot hold everything, and the loss MUST be reported otherwise.'''
    header = DatabaseMetadata(name='Bad \x01')
    with pytest.raises(DATWriteLossError):
        run(strict=True, dat_format='logiqx-xml', header=header)
    assert not run.output.exists()
    assert run(dat_format='logiqx-xml', header=header).reports[0].losses


@pytest.mark.parametrize('split', (False, True))
def test_full_disk(split: bool, run: Run, game: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    '''An error while writing MUST be raised without leaving a DAT behind.'''
    def fail(*_: object, **__: object) -> None:
        raise OSError(errno.ENOSPC, 'No space left on device')

    monkeypatch.setattr(writable_format('fdat'), '_write', fail)
    folder = run.directory / 'new'
    with pytest.raises(OSError, match='No space'):
        run(split_by_platform=split, output=folder if split else run.output)
    assert not run.output.exists()
    assert not folder.exists() or not any(folder.iterdir())


def test_nothing_to_list(run: Run) -> None:
    '''No DAT MUST be written if there is nothing to list.'''
    run.library.write('readme.txt', b'?')
    summary = run()
    assert (summary.entries, summary.reports, summary.incomplete, run.output.exists()) == (0, (), False, False)
    assert summary.data['skipped'] == {'unrecognized': 1}


def test_refused_names(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Games that `manage` may skip because of a name MUST be listed, with a warning.'''
    write_companion_cue(run.library.roms)
    run.library.write('loose.gb', synthetic_gb_rom(0))
    monkeypatch.setattr(generate, 'refused_name', lambda game: 'reason' if game.name == 'disc' else None)
    summary = run()
    assert summary.data['refused_names'] == [{'game': 'disc', 'reason': 'reason'}]
    assert run.frontend.warnings == ['1 games have a file whose name some systems cannot store, so `manage` may skip them there']
    assert (summary.entries, summary.incomplete) == (2, False)


def test_ties(run: Run) -> None:
    '''A format MUST only be asked for if the entry depends on it, as the platform does for split DATs.'''
    run.library.write('tied.bin', bytes(0x4000))
    run()
    assert (run.frontend.chosen, list(run.games())) == ([], ['tied'])
    run(split_by_platform=True, output=run.directory / 'split')
    assert len(run.frontend.chosen) == 1


@pytest.mark.parametrize('threads', (0, 2))
def test_cancel(threads: int, run: Run) -> None:
    '''A run MUST end without a DAT wherever it is cancelled, which is checked between ROMs without an executor.'''
    _library(run, 10)
    limit = 0

    while True:
        calls = 0

        def cancelled() -> bool:
            nonlocal calls
            calls += 1
            return calls > limit

        with ThreadPoolExecutor(threads) if threads else nullcontext() as executor:
            summary = run(executor=executor, cancelled=cancelled)

        if summary.stopped is None:
            break

        assert summary.stopped is StopReason.CANCELLED
        assert not run.output.exists()
        limit += 1

    assert summary.entries == 10
    assert limit > (4 if threads else 10)


def _library(run: Run, count: int) -> None:
    '''Add different ROMs with a number as their name.'''
    for index in range(count):
        run.library.write(f'{index:02}.gb', synthetic_gb_rom(0) + bytes([index]))


@pytest.mark.parametrize('broken_task', ('scan', 'hash'))
def test_lost_worker(broken_task: str, run: Run, game: bytes) -> None:
    '''A worker process that is lost in any phase MUST stop the run with a warning.'''
    class Breaking(ThreadPoolExecutor):
        __slots__ = ()

        def submit(self: Self, fn: Any, /, *args: Any, **kwargs: Any) -> Future[Any]:
            if (getattr(fn, 'func', None) is generate._hash_batch) is (broken_task == 'hash'):
                raise BrokenExecutor
            return super().submit(fn, *args, **kwargs)

    with Breaking(1) as executor:
        summary = run(executor=executor)

    assert (summary.data['stopped'], run.output.exists()) == ('worker-lost', False)
    assert 'worker process' in summary.warnings[-1]


@pytest.mark.parametrize('shared', (False, True))
def test_executor(shared: bool, run: Run) -> None:
    '''The DAT MUST be the same with an executor, which gets no more tasks at once than there are workers if it is shared.'''
    run.config = run.config.model_copy(update={'concurrency': run.config.concurrency.model_copy(update={'workers': 2})})
    _library(run, 40)
    run.library.write('disc.cue', _sheet('gone.bin'))
    run()
    expected = run.games()
    pending: list[int] = []
    futures: list[Future[Any]] = []

    class Counting(ThreadPoolExecutor):
        __slots__ = ()

        def submit(self: Self, fn: Any, /, *args: Any, **kwargs: Any) -> Future[Any]:
            pending.append(sum(not future.done() for future in futures) + 1)
            futures.append(future := super().submit(fn, *args, **kwargs))
            return future

    with Counting(2) as executor:
        summary = run(executor=executor, shared=shared)

    assert (run.games(), summary.entries, len(summary.left_out)) == (expected, 40, 1)
    assert (run.frontend.totals, run.frontend.finished) == ([40, 1, 40, 1], 82)
    assert max(pending) <= (2 if shared else 8)


def test_batches(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Large ROMs MUST be hashed by tasks of their own, so that a run can be cancelled between them.'''
    _library(run, 3)
    sizes: list[int] = []
    hash_batch = generate._hash_batch

    def record(roms: tuple[Any, ...], /, **options: Any) -> Any:
        sizes.append(len(roms))
        return hash_batch(roms, **options)

    monkeypatch.setattr(generate, '_hash_batch', record)
    run()
    monkeypatch.setattr(generate, '_BATCH_BYTES', 1000)
    run()
    assert sizes == [3, 1, 1, 1]


def test_default_frontend(run: Run, game: bytes, caplog: pytest.LogCaptureFixture) -> None:
    '''The defaults of a frontend MUST work, and log warnings.'''
    options = GenerateOptions(source=run.library.roms, output=run.output, hashes=('crc32',))
    assert run_generate(options, config=run.config).entries == 1
    assert 'only hash' in caplog.text


def test_entries_are_sorted(run: Run) -> None:
    '''The entries of a DAT MUST be sorted by their names.'''
    for index, name in enumerate(('b/a.gb', 'a/C.gb', 'c/b.gb')):
        run.library.write(name, synthetic_gb_rom(0) + bytes([index]))
    run()
    assert list(run.games()) == ['a', 'b', 'C']


def test_descriptions(run: Run, game: bytes) -> None:
    '''Logiqx DATs MUST have a description for each game, which the DTD requires, and without which oxyromon rejects them.'''
    run(dat_format='logiqx-xml')
    assert b'<description>game</description>' in run.output.read_bytes()


def test_name_of_device(run: Run) -> None:
    '''A track with a name that Windows cannot store MUST be listed with a warning, and be skipped by `manage` with portable names.'''
    require_file_name(run.directory, 'NUL.bin')
    run.library.write('disc.cue', _sheet('NUL.bin'))
    run.library.write('NUL.bin', _track())
    run.library.write('game/NUL.gb', synthetic_gb_rom(0))
    summary = run()
    assert [name for name, _ in summary.refused_names] == ['disc']
    assert len(run.frontend.warnings) == 1
    assert run.manage(portable_names=True).games_written == 1


def test_current_time(tmp_path: Path) -> None:
    '''Without a time, the DAT MUST be named after the current one.'''
    header = check_options(GenerateOptions(source=tmp_path, output=tmp_path)).header
    assert header.name is not None
    named = datetime.strptime(header.name.removeprefix('frit-dat-generate-'), '%Y-%m-%dT%H-%M-%S')
    assert abs((datetime.now() - named).total_seconds()) < 60


def test_paths_of_system(run: Run) -> None:
    '''The DAT MUST NOT hold the path of the source.'''
    run.library.write('sub/game.gb', synthetic_gb_rom(0))
    run()
    assert os.fsencode(run.directory.name) not in run.output.read_bytes()


class ArchiveRun:
    '''Generates DATs that list archives as files, and uses them with the options that the summary gives.'''
    __slots__ = ('run', 'summary')

    def __init__(self: Self, run: Run, **options: Any) -> None:
        self.run = run
        self.summary = run(archives=ArchiveMode.FILES, **options)

    @property
    def left_out(self: Self) -> dict[str, str]:
        return {game.path.relative_to(self.run.library.roms).as_posix(): game.reason for game in self.summary.left_out}

    def check(self: Self) -> None:
        '''Check that every listed game matches as the scan of a report would, and that `manage` copies its files unchanged.'''
        options = dict(self.summary.match_options)
        summary = self.run.manage(**{name: tuple(value) if isinstance(value, list) else value for name, value in options.items()})
        assert (summary.errors, summary.clashes, summary.incomplete) == ((), (), ())
        assert summary.games_written == self.summary.entries
        copied = {_md5(data) for data in self.run.copied().values()}
        assert copied == {md5 for items in self.run.games().values() for md5 in items.values()}


def test_archives_as_files(run: Run, game: bytes) -> None:
    '''CUJ 4: archives with ROMs MUST be listed as the files that they are, beside loose ROMs, and MUST match.'''
    pack = run.library.zip('pack.zip', {'a.gb': synthetic_gb_rom(1), 'b.gb': synthetic_gb_rom(2), 'readme.txt': b'text'})
    mixed = run.library.zip('sub/mixed.zip', {'a.gb': synthetic_gb_rom(1), 'c.sms': synthetic_sms_rom()})
    run.library.zip('empty.zip', {'readme.txt': b'text'})
    inner = run.library.zip('inner.zip', {'d.gb': synthetic_gb_rom(3)})
    run.library.zip('nested.zip', {'inner.zip': inner.read_bytes()})
    compressed = run.library.write('packed.sms.gz', gzip.compress(synthetic_sms_rom(), mtime=0))
    result = ArchiveRun(run)

    assert run.games() == {
        'game': {'game.gb': _md5(game)}, 'pack': {'pack.zip': _md5(pack.read_bytes())}, 'mixed': {'mixed.zip': _md5(mixed.read_bytes())},
        'inner': {'inner.zip': _md5(inner.read_bytes())}, 'packed': {'packed.sms.gz': _md5(compressed.read_bytes())},
    }
    assert (result.summary.incomplete, result.summary.decoded_names) == (False, ())
    assert result.summary.match_options == {'exclude_container_formats': ['gzip', 'zip'], 'raw_fallback': True}
    # What is in a listed archive is not counted as skipped.
    assert {path.relative_to(run.library.roms).as_posix() for path in result.summary.skipped[SkipReason.UNRECOGNIZED]} == {
        'empty.zip/readme.txt', 'nested.zip/inner.zip',
    }
    result.check()


def test_archives_by_platform(run: Run) -> None:
    '''An archive MUST be listed under the platform of its ROMs, or as unknown if they differ.'''
    run.library.zip('one.zip', {'a.gb': synthetic_gb_rom(1)})
    run.library.zip('two.zip', {'a.gb': synthetic_gb_rom(1), 'c.sms': synthetic_sms_rom()})
    run.output = run.directory / 'dats'
    summary = run_generate(
        GenerateOptions(source=run.library.roms, output=run.output, archives=ArchiveMode.FILES, split_by_platform=True), config=run.config,
    )
    assert [(report.name or '').rpartition(' - ')[2] for report in summary.reports] == ['Nintendo Game Boy', 'Unknown']


def test_platform_of_filtered_archive(run: Run) -> None:
    '''The filters MUST decide whether an archive is listed, but not which platform it is for.'''
    run.library.zip('one.zip', {'a.gb': synthetic_gb_rom(1), 'readme.txt': b'text'})
    run.library.zip('two.zip', {'a.gb': synthetic_gb_rom(1), 'c.sms': synthetic_sms_rom()})
    for index, raw_fallback in enumerate((False, True)):
        summary = run(
            output=run.directory / f'dats{index}', archives=ArchiveMode.FILES, split_by_platform=True, include_extensions=('gb',),
            raw_fallback=raw_fallback,
        )
        # Files that no format recognizes have no platform, and do not matter if there are others.
        assert [(report.name or '').rpartition(' - ')[2] for report in summary.reports] == ['Nintendo Game Boy', 'Unknown']


def test_archives_with_filters(run: Run) -> None:
    '''An archive MUST be listed if any ROM in it passes the filters, which are applied to these ROMs.'''
    run.library.zip('one.zip', {'a.gb': synthetic_gb_rom(1), 'c.sms': synthetic_sms_rom()})
    run.library.zip('two.zip', {'c.sms': synthetic_sms_rom()})
    ArchiveRun(run, include_extensions=('gb',)).check()
    assert list(run.games()) == ['one']


def test_archives_without_containers(run: Run, game: bytes) -> None:
    '''Without archives, nothing MUST change, and no other options MUST be needed.'''
    result = ArchiveRun(run)
    assert (run.games(), result.summary.match_options) == ({'game': {'game.gb': _md5(game)}}, {})


def test_archive_as_source(run: Run) -> None:
    '''The source MAY be an archive, but MUST NOT be a directory in one.'''
    source = run.library.zip('pack.zip', {'x/a.gb': synthetic_gb_rom(1)})
    ArchiveRun(run, source=source)
    assert run.games() == {'pack': {'pack.zip': _md5(source.read_bytes())}}

    with pytest.raises(GenerateUsageError, match='not in an archive'):
        run(archives=ArchiveMode.FILES, source=source / 'x')


def test_set_in_archive(run: Run) -> None:
    '''An archive that is an arcade set MUST be listed as one file, and a set in a directory with its files.'''
    archive = run.library.zip('mslug.zip', ARCADE)
    for name, data in ARCADE.items():
        run.library.write(f'other/{name}', data)
    result = ArchiveRun(run)
    assert run.games()['mslug'] == {'mslug.zip': _md5(archive.read_bytes())}
    assert run.games()['other'] == {name: _md5(data) for name, data in ARCADE.items()}
    result.check()


def test_loose_sheet_of_compressed_track(run: Run) -> None:
    '''A loose ROM that needs a compressed file MUST be left out, as it does not match if these are not opened.'''
    run.library.write('disc.cue', _sheet('track.bin.gz'))
    run.library.write('track.bin.gz', gzip.compress(_track(), mtime=0))
    result = ArchiveRun(run)
    assert 'recognized differently' in result.left_out['disc.cue']
    assert (result.summary.entries, result.summary.reports) == (0, ())


def test_patched_archive(run: Run) -> None:
    '''An archive that a patch beside it would be applied to MUST be left out, unless patches are not applied.'''
    run.library.zip('pack.zip', {'a.gb': synthetic_gb_rom(1)})
    run.library.write('pack.ips', _ips(0, b'x'))
    assert 'pack.ips' in ArchiveRun(run).left_out['pack.zip']
    result = ArchiveRun(run, autopatch=False)
    assert (result.summary.entries, result.summary.match_options['autopatch']) == (1, False)
    result.check()


def test_split_archive(run: Run) -> None:
    '''An archive in several files MUST be left out once, with all of its files, whose own errors do not matter.'''
    rars = pytest.importorskip('rars')
    builder = rars.RarBuilder(level=0, volume_size=16_384)
    builder.add_bytes(synthetic_gb_rom(1), 'a.gb')
    first, *others = builder.write(run.library.roms / 'set.rar')
    assert others
    result = ArchiveRun(run)
    (left_out,) = result.summary.left_out
    assert (left_out.name, left_out.path, sorted(left_out.files)) == (first.name.removesuffix('.rar'), first, sorted(others))
    assert 'split' in left_out.reason
    assert (result.summary.errors, result.summary.skipped, result.summary.entries) == ((), {}, 0)


def test_formats_with_two_readers(run: Run) -> None:
    '''Every container format that accepts an archive MUST be excluded, as FRIT has two readers for RAR archives.'''
    rars = pytest.importorskip('rars')
    builder = rars.RarBuilder(level=0)
    builder.add_bytes(synthetic_gb_rom(1), 'a.gb')
    builder.write(run.library.roms / 'set.rar')
    result = ArchiveRun(run)
    assert result.summary.match_options['exclude_container_formats'] == ['rar', 'rar-rars']
    result.check()


def test_archive_taken_for_other_rom(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''An archive that the second scan does not find as a file of its own MUST be left out with the reason.'''
    path = run.library.zip('pack.zip', {'a.gb': synthetic_gb_rom(1)})
    detect = generate.detect_roms
    failure = ScanFailure(path=path, error='broken')

    def change(roms: Callable[[FoundROM], tuple[FoundROM, ...]], errors: tuple[ScanFailure, ...] = ()) -> None:
        def second(*, containers: bool, **options: Any) -> DetectedROMs:
            found = detect(containers=containers, **options)
            return found if containers else DetectedROMs(roms=roms(found.roms[0]), skipped=frozendict(), errors=errors)

        monkeypatch.setattr(generate, 'detect_roms', second)

    for roms, errors, reason in (
        (lambda _: (), (), 'not recognized'),
        (lambda _: (), (failure,), 'broken'),
        (lambda rom: (replace(rom, files=rom.files * 2),), (), 'with other files'),
        (lambda rom: (replace(rom, views=()),), (), 'does not present'),
    ):
        change(roms, errors)
        assert reason in ArchiveRun(run).left_out['pack.zip']


def _between_scans(monkeypatch: pytest.MonkeyPatch, change: Callable[[], object]) -> None:
    '''Call a function after the first scan of a run that lists archives as files.'''
    detect = generate.detect_roms

    def scan(*, containers: bool, **options: Any) -> DetectedROMs:
        if not containers:
            change()

        return detect(containers=containers, **options)

    monkeypatch.setattr(generate, 'detect_roms', scan)


def test_archive_replaced_between_scans(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''An archive that changes after the scan that found ROMs in it MUST be left out, as it may not hold any now.'''
    run.library.zip('kept.zip', {'a.gb': synthetic_gb_rom(1)})
    path = run.library.zip('pack.zip', {'b.gb': synthetic_gb_rom(2)})
    run.library.write('single.gb.gz', gzip.compress(synthetic_gb_rom(3)))

    def change() -> None:
        run.library.zip('pack.zip', {'readme.txt': b'text'})
        run.library.write('single.gb.gz', gzip.compress(b'text'))

    _between_scans(monkeypatch, change)
    result = ArchiveRun(run)
    assert list(run.games()) == ['kept']
    assert all('changed' in result.left_out[name] for name in ('pack.zip', 'single.gb.gz')) and result.summary.incomplete
    _between_scans(monkeypatch, lambda: path.unlink(missing_ok=True))
    run.library.zip('pack.zip', {'b.gb': synthetic_gb_rom(2)})
    assert 'pack.zip' in ArchiveRun(run).left_out


def test_loose_rom_replaced_between_scans(run: Run, game: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A loose ROM that changes between the scans MUST be left out, even if its format and size stay the same.'''
    run.library.zip('pack.zip', {'a.gb': synthetic_gb_rom(1)})
    _between_scans(monkeypatch, lambda: run.library.write('game.gb', game[:-1] + bytes([game[-1] ^ 1])))
    assert 'changed' in ArchiveRun(run).left_out['game.gb']
    assert list(run.games()) == ['pack']


def test_format_is_chosen_once(run: Run) -> None:
    '''A format MUST only be asked for once although there are two scans, and not at all if it does not matter.'''
    run.library.write('loose.bin', bytes(0x4000))
    run.library.zip('pack.zip', {'member.bin': bytes(0x4000)})
    assert ArchiveRun(run).summary.entries == 2
    assert run.frontend.chosen == []
    ArchiveRun(run, split_by_platform=True, output=run.directory / 'split')
    assert len(run.frontend.chosen) == 2


def _canonical(run: Run, **options: Any) -> GenerateSummary:
    return run(form=ROMForm.CANONICAL, **options)


@pytest.mark.parametrize('kind', ('plain', 'zip', 'gzip'))
def test_canonical_header(kind: str, run: Run) -> None:
    '''CUJ 3: a ROM with a header MUST be listed without it, which MUST match and be kept headered by default in `manage`.'''
    data = _nes(NES_BODY)
    match kind:
        case 'plain':
            path = run.library.write('game.nes', data)
        case 'zip':
            path = run.library.zip('pack.zip', {'game.nes': data}) / 'game.nes'
        case _:
            path = run.library.write('game.nes.gz', gzip.compress(data))
    summary = _canonical(run)
    assert (summary.incomplete, summary.stored_instead, summary.decoded_names) == (False, (), ())
    assert run.games() == {'game': {'game.nes': _md5(NES_BODY)}}
    assert [item.size for entry in run.load() for item in entry.items] == [len(NES_BODY)]
    assert (summary.settings['form'], summary.match_options) == ('canonical', {})

    (fmt, _), *_ = FORMAT_REGISTRY.detect_format(path)
    matches = DatabaseCollection((run.load(),)).match(fmt(path), minimum=MatchKind.DERIVED)
    assert [match.kind for match in matches] == [MatchKind.DERIVED]
    assert run.manage().files_header_kept == 1


def test_canonical_form_with_same_file_name(run: Run) -> None:
    '''Different ROMs whose files get the same name without their headers MUST be listed so that `manage` can copy both.'''
    first, second = synthetic_nds_rom(0, b'AAAE'), synthetic_nds_rom(0, b'BBBE')
    run.library.write('game.nds', first)
    run.library.write('game.srl', synthetic_supercard_header() + second)
    _canonical(run)
    assert run.games() == {'game.nds': {'game.nds': _md5(first)}, 'game.srl - 2': {'game - 2.nds': _md5(second)}}

    shutil.rmtree(run.library.roms)
    run.library.write('x.nds', first)
    run.library.write('y.nds', second)
    summary = run.manage()
    assert (summary.games_written, summary.clashes) == (2, ())
    assert run.copied() == {'game.nds': first, 'game - 2.nds': second}


def test_canonical_form_merges_dumps(run: Run) -> None:
    '''Dumps that only differ in their headers MUST be listed once in canonical form, and others MUST be renamed like any ROM.'''
    run.library.write('a/game.nes', _nes(NES_BODY))
    run.library.write('b/game.nes', _nes(NES_BODY, 1))
    summary = _canonical(run)
    assert (list(run.games()), len(summary.duplicates)) == (['game'], 1)

    run.library.write('b/game.nes', _nes(NES_BODY[::-1]))
    _canonical(run)
    assert run.games() == {
        'game - a': {'game - a.nes': _md5(NES_BODY)}, 'game - b': {'game - b.nes': _md5(NES_BODY[::-1])},
    }


def _dropped_pregap() -> bytes:
    '''Return a CHD file of a CD with a pregap that its files cannot hold.'''
    data = bytes(CD_FRAME_SIZE * 8)
    return build_legacy(4, hunk_bytes=len(data), hunks=(compressed_hunk(data),), metadata=(
        cht2(1, 'AUDIO', 4), cht2(2, 'AUDIO', 4, pregap=2, pgtype='VMODE1'),
    ))


def test_canonical_form_falls_back_to_stored(run: Run, game: bytes, get_test_data: Callable[[str], Path]) -> None:
    '''ROMs without exact canonical data MUST be listed as stored, and MUST be named if they are not in canonical form already.'''
    trainer = _nes(bytes(0x200) + NES_BODY, 4)
    image = get_test_data('chd-hard-disk.chd').read_bytes()
    disc = _dropped_pregap()
    run.library.write('gap.chd', disc)
    run.library.write('trainer.nes', trainer)
    run.library.write('image.chd', image)
    write_companion_cue(run.library.roms)
    run.library.write('track.bin.gz', gzip.compress(_track()))
    run.library.write('packed.cue', _sheet('track.bin.gz'))
    summary = _canonical(run)

    assert not summary.incomplete
    assert summary.data['stored_instead'] == ['gap', 'image', 'trainer']
    assert summary.without_data == ()
    games = run.games()
    assert games['trainer'] == {'trainer.nes': _md5(trainer)}
    assert games['image'] == {'image.chd': _md5(image)}
    assert games['gap'] == {'gap.chd': _md5(disc)}
    assert games['game'] == {'game.gb': _md5(game)}
    assert games['packed'] == {'packed.cue': _md5(_sheet('track.bin.gz')), 'track.bin.gz': _md5(_track())}
    assert run().stored_instead == ()


def test_canonical_disc(run: Run, get_test_data: Callable[[str], Path]) -> None:
    '''CUJ 3: an image MUST give the same tracks as its original, and either MUST match a DAT made from the other.'''
    track = get_test_data('240pTestSuitePS1.bin').read_bytes()
    chd = run.library.write('image.chd', get_test_data('240pTestSuitePS1.chd').read_bytes())
    summary = _canonical(run)
    assert (summary.incomplete, summary.stored_instead, summary.data['without_data']) == (False, (), ['image'])
    entry, = run.load()
    assert [(item.name, item.size) for item in entry.items] == [('image.cue', None), ('image.bin', len(track))]
    assert (entry.items[0].hashes, entry.items[1].hashes['md5']) == ({}, _md5(track))

    cue = run.directory / 'original' / 'original.cue'
    cue.parent.mkdir()
    cue.write_text('FILE "original.bin" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n', encoding='ascii')
    (cue.parent / 'original.bin').write_bytes(track)

    def kinds(path: Path) -> list[MatchKind]:
        (fmt, _), *_ = FORMAT_REGISTRY.detect_format(path)
        return [match.kind for match in DatabaseCollection((run.load(),)).match(fmt(path), minimum=MatchKind.PARTIAL)]

    assert kinds(cue) == kinds(chd) == [MatchKind.DERIVED]

    run(source=cue.parent)
    assert (kinds(cue), kinds(chd)) == ([MatchKind.EXACT], [MatchKind.DERIVED])


@pytest.mark.parametrize('name', ('logiqx-xml', 'clrmamepro-txt', 'fdat'))
def test_canonical_disc_formats(name: str, run: Run, get_test_data: Callable[[str], Path]) -> None:
    '''A sheet that is not known MUST be read back as such from every format.'''
    run.library.write('image.chd', get_test_data('dreamcast-synthetic.chd').read_bytes())
    summary = _canonical(run, dat_format=name, output=run.directory / 'out.dat')
    assert summary.without_data == ('image',)
    (fmt, _), *_ = DATABASE_REGISTRY.detect_format(run.directory / 'out.dat')
    entry, = fmt(run.directory / 'out.dat')
    assert [item.name for item in entry.items] == ['image.gdi', *(f'image (Track {number}).bin' for number in range(1, 6))]
    assert [item.size is None and not item.hashes for item in entry.items] == [True, *[False] * 5]


def test_canonical_form_needs_opened_archives(run: Run) -> None:
    '''Archives MUST NOT be listed as files in canonical form.'''
    with pytest.raises(GenerateUsageError, match='archives and form: '):
        _canonical(run, archives=ArchiveMode.FILES)


def test_undeclared_canonical_view(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A format whose canonical data is not among its views MUST be reported, and MUST NOT end the run.'''
    run.library.write('game.nes', _nes(NES_BODY))
    fmt = FORMAT_REGISTRY['nintendo-entertainment-system-ines']

    def broken(self: ROM) -> CanonicalData:
        view = replace(self.match_views[0], name='other')
        return CanonicalData(files=(CanonicalFile(view=view, ending='.nes'),))

    monkeypatch.setattr(fmt, 'canonical_data', property(broken))
    summary = _canonical(run)
    assert (summary.entries, [failure.path.name for failure in summary.errors]) == (0, ['game.nes'])

