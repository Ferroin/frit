# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for loading ROMs through the shared disk cache.'''

import logging
import os
import sqlite3

from contextlib import closing, contextmanager
from dataclasses import replace
from typing import TYPE_CHECKING, Any
lazy import errno

lazy from functools import partial
lazy from io import BytesIO
lazy from pathlib import Path
lazy from types import SimpleNamespace
lazy from zipfile import ZipFile

import pytest

from frit.config.model import CacheConfig
from frit.frontend._common import rom_cache as module, rom_environment
from frit.frontend._common.rom_cache import LoadSettings, cached_rom, cached_roms, close_rom_caches, open_rom_cache
lazy from frit.core.file.patch import PatchLimits
lazy from frit.core.file.patch.ips import IPSPatch
lazy from frit.core.filelock import FileLock
lazy from frit.core.plugin import ROMInfoCacheAction
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.cache import HashValue, Selection
lazy from frit.core.rom.hash import select_hashes
lazy from frit.core.util import note_read_errors, record_path_dependency, track_read_errors
lazy from frit.frontend._common.scan import raw_fallback_exclusions
lazy from tests.helpers import require_symlinks, wait_for_new_timestamp

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Self

    from frit.core.rom.base import ROM
    from frit.frontend._common.rom_cache import CachedROM
    from frit.frontend._common.rom_environment import Environment

INES = 'nintendo-entertainment-system-ines'
#: An iNES image that is larger than the cutoff for storing hashes.
ROM_DATA = b'NES\x1a\x08\x01' + bytes(10) + bytes(0x22000)


class Loader:
    '''Loads ROMs through the cache as a frontend does, recording the format that each load was asked for.'''
    __slots__ = ('ambiguous', 'config', 'formats')

    def __init__(self: Self, directory: Path) -> None:
        self.config = CacheConfig(path=directory)
        self.formats: list[str | None] = []
        # Whether the format is one that the user had to choose.
        self.ambiguous = False

    def load(self: Self, settings: LoadSettings, fmt: str | None) -> ROM:
        self.formats.append(fmt)
        chosen = settings.format if fmt is None else fmt
        options: dict[str, Any] = {
            'patches': settings.patches, 'autopatch': settings.autopatch, 'skip_patch_formats': settings.skip_patch_formats,
            'skip_container_formats': settings.skip_container_formats, 'patch_limits': settings.patch_limits,
        }
        if chosen is None:
            detected = FORMAT_REGISTRY.detect_format(
                settings.path, skip_formats=raw_fallback_exclusions(tuple(settings.skip_formats), settings.raw_fallback),
                last_resort=settings.raw_fallback is True, **options,
            )
            if not detected:
                raise LookupError(settings.path)
            return detected[0][0](settings.path, **options)
        return FORMAT_REGISTRY[chosen](settings.path, **options)

    @contextmanager
    def open(self: Self, settings: LoadSettings, *, report: bool = False) -> Iterator[CachedROM]:
        @contextmanager
        def load(fmt: str | None) -> Iterator[ROM]:
            if self.ambiguous:
                cached.indefinite()
            yield self.load(settings, fmt)

        cache = open_rom_cache(self.config)
        with cached_rom(cache, settings, load, report=report) as cached:
            yield cached
        if cache is not None:
            cache.flush()

    def hash(self: Self, settings: LoadSettings) -> tuple[str | None, bool]:
        '''Return the CRC32 of a ROM, and whether it was in the cache.'''
        with self.open(settings) as cached, select_hashes(('crc32',)):
            rom = cached.rom()
            known = any(digest.view == 'rom' and digest.algorithm == 'crc32' for digest in cached.hashes)
            return rom.hashes['crc32'], known

    def counts(self: Self) -> tuple[int, int, int]:
        '''Return the number of stored selections, content records, and metadata entries.'''
        cache = open_rom_cache(self.config)
        assert cache is not None
        cache.flush()
        stats = cache.stat()
        return stats.selection, stats.content, stats.metadata


@pytest.fixture
def loader(tmp_path: Path) -> Iterator[Loader]:
    rom_environment._clear()
    yield Loader(tmp_path / 'cache')
    close_rom_caches()
    rom_environment._clear()


@pytest.fixture
def game(tmp_path: Path) -> Path:
    path = tmp_path / 'game.nes'
    path.write_bytes(ROM_DATA)
    return path


def make_patch(path: Path) -> None:
    changed = bytearray(ROM_DATA)
    changed[-1] ^= 0xff
    path.write_bytes(IPSPatch.generate(BytesIO(ROM_DATA), BytesIO(changed)))


def fail_read() -> None:
    '''Note a read error as reading a damaged file does.'''
    with pytest.raises(OSError, match='failed'), note_read_errors():
        raise OSError(errno.EIO, 'failed')


def test_second_command_does_not_load(loader: Loader, game: Path) -> None:
    '''The format, hashes, and metadata of a ROM MUST be known without loading it again.'''
    settings = LoadSettings(path=game, autopatch=True)
    with loader.open(settings, report=True) as cached, select_hashes(('crc32',)):
        assert (cached.selection, cached.hashes, cached.report, cached.match_level) == (None, (), None, None)
        rom = cached.rom()
        assert cached.rom() is rom
        value = rom.hashes['crc32']
        cached.report = {'name': 'Game'}
    assert loader.formats == [None]
    assert loader.counts() == (1, 1, 1)

    close_rom_caches()
    with loader.open(settings, report=True) as cached:
        assert cached.selection == Selection(format_id=INES, member=None, match_level=None, patches=())
        assert [digest.value for digest in cached.hashes if (digest.view, digest.algorithm) == ('rom', 'crc32')] == [value]
        assert cached.report == {'name': 'Game'}
    assert loader.formats == [None]


@pytest.mark.parametrize('changes', (
    {},
    {'format': INES},
    {'autopatch': True},
    {'skip_formats': frozenset({'sony-playstation-1-cue'})},
    {'skip_patch_formats': frozenset({'bps'})},
    {'raw_fallback': True},
    {'patch_limits': None},
    {'follow_playlists': False},
))
def test_settings_that_share_hashes(changes: dict[str, Any], loader: Loader, game: Path) -> None:
    '''Commands MUST share the hashes of the same data, however the format was found.'''
    if 'patch_limits' in changes:
        changes = {'patch_limits': PatchLimits(max_records=1 << 30)}
    first = loader.hash(LoadSettings(path=game))
    assert not first[1]
    assert loader.hash(LoadSettings(path=game, **changes)) == (first[0], True)
    assert loader.counts()[1] == 1


@pytest.mark.parametrize('changes', (
    {'skip_container_formats': frozenset({'zip'})},
    {'verify_recorded': True},
))
def test_settings_that_do_not_share_hashes(changes: dict[str, Any], loader: Loader, game: Path) -> None:
    '''Settings that can change the data or its hashes MUST lead to other records.'''
    loader.hash(LoadSettings(path=game, verify_recorded=False))
    settings: dict[str, Any] = {'verify_recorded': False} | changes
    assert not loader.hash(LoadSettings(path=game, **settings))[1]
    assert loader.counts()[1] == 2


@pytest.mark.parametrize('format_id', ('m3u', 'bizhawk-multidisk'))
def test_playlists_that_are_not_followed(format_id: str, game: Path) -> None:
    '''The identifiers of a playlist depend on whether it is followed, so this MUST lead to other records.'''
    selection = Selection(format_id=format_id, member=None, match_level=None, patches=())
    keys = {LoadSettings(path=game, follow_playlists=follow).content_key(selection) for follow in (True, False)}
    assert len(keys) == 2


def test_selection_keys(game: Path) -> None:
    '''Each setting that can change what is found MUST change the key of the selection, and aliases MUST NOT.'''
    base = LoadSettings(path=game, verify_recorded=False)
    changes: tuple[dict[str, Any], ...] = (
        {'path': game.with_name('other')}, {'format': INES}, {'skip_formats': frozenset({'a'})}, {'skip_patch_formats': frozenset({'a'})},
        {'skip_container_formats': frozenset({'a'})}, {'patches': (Path('a'),)}, {'patch_format': 'ips'}, {'autopatch': True},
        {'patch_limits': PatchLimits(max_records=1)}, {'follow_playlists': False}, {'raw_fallback': True}, {'raw_fallback': False},
        {'verify_recorded': True}, {'format': 'unknown'}, {'scanned': True}, {'all_formats': True},
    )
    keys = {replace(base, **change).selection_key for change in changes} | {base.selection_key}
    assert len(keys) == len(changes) + 1
    for alias in FORMAT_REGISTRY[INES].META.aliases:
        assert replace(base, format=alias).selection_key == replace(base, format=INES).selection_key


def test_variant(game: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''What changes a report but not the data MUST change the variant, including the order of the filename parsers.'''
    monkeypatch.chdir(game.parent)
    base = LoadSettings(path=game)
    changes: tuple[dict[str, Any], ...] = (
        {'patches': (Path('a'),)}, {'autopatch': True},
        {'skip_patch_formats': frozenset({'a'})}, {'patch_limits': PatchLimits(max_records=1)},
    )
    assert len({replace(base, **change).variant for change in changes} | {base.variant}) == len(changes) + 1

    for path in (Path(game.name), Path('sub') / '..' / game.name):
        assert replace(base, path=path).variant == base.variant
    assert replace(base, patches=(Path('a'),)).variant == replace(base, patches=(Path('a').absolute(),)).variant

    before = base.variant
    environment = rom_environment.current_environment()
    assert len(environment.name_parsers) > 1
    changed = replace(environment, name_parsers=environment.name_parsers[::-1])
    monkeypatch.setattr(module, 'current_environment', lambda: changed)
    assert base.variant != before


def test_archive_paths_share_hashes(loader: Loader, tmp_path: Path) -> None:
    '''A path into an archive and the path of the archive MUST share hashes, also if the format is named.'''
    archive = tmp_path / 'game.zip'
    with ZipFile(archive, 'w') as target:
        target.writestr('sub/game.nes', ROM_DATA)

    first = loader.hash(LoadSettings(path=archive))
    assert not first[1]
    for settings in (LoadSettings(path=archive / 'sub' / 'game.nes'), LoadSettings(path=archive, format=INES)):
        assert loader.hash(settings) == (first[0], True)
    with loader.open(LoadSettings(path=archive)) as cached:
        assert cached.selection is not None
        assert cached.selection.member == 'sub/game.nes'


def test_relative_path_shares_hashes(loader: Loader, game: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A relative path and the absolute path MUST share selection and metadata.'''
    monkeypatch.chdir(game.parent)
    with loader.open(LoadSettings(path=game), report=True) as cached:
        cached.rom()
        cached.report = {'path': str(game)}
    with loader.open(LoadSettings(path=Path(game.name)), report=True) as cached:
        assert cached.selection is not None
        assert cached.report == {'path': str(game)}


def test_link_does_not_share(loader: Loader, game: Path, tmp_path: Path) -> None:
    '''A link in another directory MUST NOT use the records of its target, as other patches can be beside it.'''
    require_symlinks(tmp_path)
    directory = tmp_path / 'links'
    directory.mkdir()
    link = directory / game.name
    link.symlink_to(game)
    make_patch(link.with_suffix('.ips'))

    first = loader.hash(LoadSettings(path=game, autopatch=True))
    second = loader.hash(LoadSettings(path=link, autopatch=True))
    assert second[0] != first[0]
    assert not second[1]


def test_patches(loader: Loader, game: Path) -> None:
    '''A patch that is found and one that is given MUST share hashes, but not with a ROM without patches or another format.'''
    path = game.with_suffix('.ips')
    make_patch(path)
    plain = loader.hash(LoadSettings(path=game))
    found = loader.hash(LoadSettings(path=game, autopatch=True))
    assert found[0] != plain[0]
    assert not found[1]
    assert loader.hash(LoadSettings(path=game, patches=(path,))) == (found[0], True)

    settings = LoadSettings(path=game)
    keys = {
        settings.content_key(Selection(format_id=INES, member=None, match_level=None, patches=((path, name),))) for name in ('ips', 'ups')
    }
    assert len(keys) == 2


def test_new_patch_is_found(loader: Loader, game: Path) -> None:
    '''A new patch MUST only make records out of date if patches are looked for.'''
    plain = loader.hash(LoadSettings(path=game, autopatch=True))
    make_patch(game.with_suffix('.ips'))
    assert loader.hash(LoadSettings(path=game)) == (plain[0], True)
    patched = loader.hash(LoadSettings(path=game, autopatch=True))
    assert patched[0] != plain[0]
    assert loader.formats == [None, None, None]


@pytest.mark.parametrize('case', ('ambiguous', 'error', 'fallback'))
def test_indefinite_selections(case: str, loader: Loader, game: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A selection MUST only be stored if the next detection gives the same result, but the hashes MUST be stored.'''
    settings = LoadSettings(path=game)
    match case:
        case 'ambiguous':
            loader.ambiguous = True
        case 'error':
            load = Loader.load

            def fail(self: Loader, settings: LoadSettings, fmt: str | None) -> ROM:
                fail_read()
                return load(self, settings, fmt)

            monkeypatch.setattr(Loader, 'load', fail)
        case _:
            game.write_bytes(b'unknown' * 0x4000)
            settings = replace(settings, path=game.rename(game.with_name('unknown')), raw_fallback=True)

    with track_read_errors() as errors:
        value, _ = loader.hash(settings)
    assert errors.found is (case == 'error')
    assert loader.counts() == (0, 1, 0)
    assert loader.hash(settings) == (value, True)
    assert loader.formats == [None, None]


def test_failed_detection_stores_nothing(loader: Loader, tmp_path: Path) -> None:
    '''A file without a known format MUST be looked at again by the next command.'''
    path = tmp_path / 'unknown'
    path.write_bytes(b'unknown' * 0x4000)
    with pytest.raises(LookupError):
        loader.hash(LoadSettings(path=path, raw_fallback=False))
    assert loader.counts() == (0, 0, 0)


def test_named_fallback_format(loader: Loader, game: Path) -> None:
    '''The final fallback format MUST be stored as the selection if the user named it.'''
    loader.hash(LoadSettings(path=game, format='unknown-raw'))
    assert loader.counts() == (1, 1, 0)


@pytest.mark.parametrize('loading', (False, True))
def test_read_errors(loading: bool, loader: Loader, game: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''After a read error, metadata MUST NOT be stored, and neither MUST hashes unless the error came before them.'''
    load = Loader.load

    def fail(self: Loader, settings: LoadSettings, fmt: str | None) -> ROM:
        fail_read()
        return load(self, settings, fmt)

    if loading:
        monkeypatch.setattr(Loader, 'load', fail)
    with track_read_errors() as errors, loader.open(LoadSettings(path=game), report=True) as cached, select_hashes(('crc32',)):
        assert cached.rom().hashes['crc32']
        if not loading:
            fail_read()
        cached.report = {}
    assert errors.found
    assert loader.counts() == ((0, 1, 0) if loading else (1, 0, 0))


def test_exception_stores_nothing(loader: Loader, game: Path) -> None:
    with pytest.raises(RuntimeError), loader.open(LoadSettings(path=game)) as cached:
        assert cached.rom()
        raise RuntimeError
    assert loader.counts() == (0, 0, 0)


def test_changed_file(loader: Loader, game: Path) -> None:
    '''Records of a file that has changed MUST NOT be used.'''
    first = loader.hash(LoadSettings(path=game))
    game.write_bytes(ROM_DATA + b'\1' * 0x2000)
    second = loader.hash(LoadSettings(path=game))
    assert second[0] != first[0]
    assert not second[1]
    assert loader.formats == [None, None]


def test_file_changes_after_lookup(loader: Loader, game: Path) -> None:
    '''If the selection does not fit any more when the ROM is loaded, the hashes of other data MUST NOT be used.'''
    settings = LoadSettings(path=game, autopatch=True)
    plain = loader.hash(settings)
    with loader.open(settings) as cached, select_hashes(('crc32',)):
        assert cached.selection is not None
        assert cached.hashes
        make_patch(game.with_suffix('.ips'))
        assert cached.rom().hashes['crc32'] != plain[0]
        assert cached.hashes == ()
    assert loader.formats == [None, INES]
    # The format was not detected again, so the selection is not replaced.
    assert loader.counts() == (1, 2, 0)


def test_match_level(loader: Loader, game: Path) -> None:
    '''A match level that a command finds MUST be added to the selection.'''
    settings = LoadSettings(path=game)
    loader.hash(settings)
    with loader.open(settings) as cached:
        assert cached.match_level is None
        cached.rom()
        cached.match_level = 7
    with loader.open(settings) as cached:
        assert cached.match_level == 7
        assert cached.selection is not None
        assert cached.selection.match_level == 7


def test_additional_hashes(loader: Loader, game: Path) -> None:
    '''Hashes that only the report has MUST be stored.'''
    extra = HashValue(view='files/a/rom', algorithm='md5', value='00' * 16, size=0x10000)
    with loader.open(LoadSettings(path=game)) as cached:
        cached.rom()
        cached.add_hashes((extra,))
    with loader.open(LoadSettings(path=game)) as cached:
        assert 'files/a/rom' in [digest.view for digest in cached.hashes]


def test_loader_that_uses_hashes(loader: Loader, game: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A loader MAY use the hashes of a ROM before those from the cache can be added.'''
    settings = LoadSettings(path=game)
    value, _ = loader.hash(settings)
    load = Loader.load

    def use(self: Loader, settings: LoadSettings, fmt: str | None) -> ROM:
        rom = load(self, settings, fmt)
        assert rom.hashes['crc32'] == value
        return rom

    monkeypatch.setattr(Loader, 'load', use)
    assert loader.hash(settings) == (value, True)


def test_unlisted_hashes(loader: Loader, game: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''If the hashes of a damaged ROM cannot be listed at the end, this MUST NOT make the command fail.'''
    def fail(_hashes: object) -> None:
        raise ValueError('damaged')

    with loader.open(LoadSettings(path=game)) as cached:
        monkeypatch.setattr(type(cached.rom().hashes), 'known', fail)
    assert loader.counts() == (1, 0, 0)


def test_unknown_patch_names(loader: Loader, game: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Results MUST be stored if it cannot be told which files are looked at for patches.'''
    def fail(*_args: object, **_kwargs: object) -> None:
        raise OSError('failed')

    monkeypatch.setattr(module, 'autopatch_names', fail)
    value, _ = loader.hash(LoadSettings(path=game))
    assert loader.counts() == (1, 1, 0)
    assert loader.hash(LoadSettings(path=game)) == (value, True)


def test_batch(loader: Loader, tmp_path: Path) -> None:
    '''ROMs that are used together MUST be looked up and stored together, and only depend on their own files and errors.'''
    paths = [tmp_path / name for name in ('a.nes', 'b.nes', 'c.nes')]
    for index, path in enumerate(paths):
        path.write_bytes(ROM_DATA + bytes((index,)) * 0x2000)
    settings = [LoadSettings(path=path) for path in paths]

    def run() -> list[tuple[bool, bool]]:
        '''Hash the ROMs after loading them all, with a read error for the second one, and return what was known about each.'''
        with cached_roms(cache := open_rom_cache(loader.config)) as batch, select_hashes(('crc32',)):
            found = batch.look_up(settings)
            roms = [
                cached.load(partial(loader.load, item, None if cached.selection is None else cached.selection.format_id))
                for item, cached in zip(settings, found, strict=True)
            ]
            known = [(cached.selection is not None, bool(cached.hashes)) for cached in found]
            for index, rom in enumerate(roms):
                assert rom.hashes['crc32']
                if index == 1:
                    with found[1].track():
                        fail_read()
        assert cache is not None
        cache.flush()
        return known

    assert run() == [(False, False)] * 3
    assert loader.counts() == (3, 2, 0)

    changed = paths[2]
    wait_for_new_timestamp(changed)
    changed.write_bytes(changed.read_bytes())
    assert run() == [(True, True), (True, False), (False, False)]


def test_batch_with_chosen_format(loader: Loader, game: Path) -> None:
    '''A format that was chosen MUST NOT be stored, but the hashes MUST be shared.'''
    settings = LoadSettings(path=game)
    value, _ = loader.hash(settings)
    with cached_roms(open_rom_cache(loader.config)) as batch, select_hashes(('crc32',)):
        cached = batch.chosen(replace(settings, scanned=True))
        assert cached.selection is None
        assert cached.load(lambda: loader.load(settings, INES)).hashes['crc32'] == value
        assert cached.hashes
        with pytest.raises(RuntimeError, match='not loaded'):
            batch.chosen(settings).rom()
    assert loader.counts() == (1, 1, 0)


def test_batch_without_cache(loader: Loader, game: Path) -> None:
    '''Without a cache, the ROMs MUST be loaded as they are.'''
    settings = LoadSettings(path=game)
    with cached_roms(None) as batch:
        cached, = batch.look_up((settings,))
        assert cached.load(lambda: loader.load(settings, None)).hashes['crc32']


def test_failed_batch_stores_nothing(loader: Loader, game: Path) -> None:
    settings = LoadSettings(path=game)
    with pytest.raises(RuntimeError, match='failed'), cached_roms(open_rom_cache(loader.config)) as batch:
        batch.look_up((settings,))[0].load(lambda: loader.load(settings, None))
        raise RuntimeError('failed')
    assert loader.counts() == (0, 0, 0)


def test_only_new_results_are_stored(loader: Loader, game: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Nothing MUST be written if everything was in the cache already.'''
    settings = LoadSettings(path=game)
    loader.hash(settings)

    def fail(*_args: object) -> None:
        pytest.fail('Something was stored')

    monkeypatch.setattr(module.ROMDiskCache, 'store', fail)
    assert loader.hash(settings)[1]


def test_other_files_are_not_dependencies(loader: Loader, game: Path, tmp_path: Path) -> None:
    '''Without metadata, files that the block uses for something else MUST NOT make the records out of date.'''
    other = tmp_path / 'other'
    with loader.open(LoadSettings(path=game)) as cached, select_hashes(('crc32',)):
        assert cached.rom().hashes['crc32']
        record_path_dependency(other)
    other.touch()
    assert loader.hash(LoadSettings(path=game))[1]


def test_without_cache(loader: Loader, game: Path) -> None:
    '''Without a cache, the ROM MUST be loaded each time, and the results MUST be the same.'''
    expected = loader.hash(LoadSettings(path=game))[0]
    loader.config = CacheConfig.model_validate({'path': loader.config.path, 'rom': {'max-size': 0}})
    assert open_rom_cache(loader.config) is None
    for _ in range(2):
        assert loader.hash(LoadSettings(path=game)) == (expected, False)
    assert loader.formats == [None] * 3


@pytest.mark.parametrize(('change', 'expected'), (
    ('selection', (False, True)),
    ('content', (False, False)),
    ('version', (True, True)),
))
def test_environment_changes(
    change: str, expected: tuple[bool, bool], loader: Loader, game: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''A changed priority MUST only be a miss for the selection, and a new version is what the plugins decide.'''
    settings = LoadSettings(path=game, format=INES)
    loader.hash(settings)
    environment = rom_environment.current_environment()
    changed: Environment
    match change:
        case 'selection':
            changed = replace(environment, selection_signature='changed')
        case 'content':
            changed = replace(environment, selection_signature='changed', content_signature='changed')
        case _:
            changed = replace(environment, versions=frozendict(dict.fromkeys(environment.versions, '1000.0.0')))
            for plugin, _ in environment.plugins.values():
                monkeypatch.setattr(type(plugin), 'rom_info_cache_action', lambda *_args: ROMInfoCacheAction.REFRESH_METADATA)
    close_rom_caches()
    monkeypatch.setattr(rom_environment, 'current_environment', lambda: changed)
    monkeypatch.setattr(module, 'current_environment', lambda: changed)
    with loader.open(settings) as cached:
        selected = cached.selection is not None
    assert (selected, loader.hash(settings)[1]) == expected


def test_open_rom_cache(loader: Loader, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The same cache MUST be returned until its settings change, and ignored settings MUST be logged once.'''
    monkeypatch.setattr(module, '_WARNED', set())
    path = loader.config.path
    first = open_rom_cache(loader.config)
    assert first is open_rom_cache(loader.config)
    other = CacheConfig.model_validate({'path': path, 'rom': {'min-hash-size': 0}, 'rom-info': {'disk-entries': 5}})
    second = open_rom_cache(other)
    assert second is not None
    assert second is not first
    assert open_rom_cache(other) is second
    assert [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING] == [
        'Ignoring settings that were replaced by those of cache.rom: cache.rom-info.disk-entries',
    ]
    assert open_rom_cache(CacheConfig.model_validate({'path': path, 'rom-info': {'disk-entries': 0}})) is None
    assert open_rom_cache(loader.config) is not second


def test_unknown_filesystem_size(loader: Loader, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The smallest default size MUST be used if the size of the filesystem is not known.'''
    def fail(_path: Path) -> None:
        raise OSError('unknown')

    monkeypatch.setattr(module, 'shutil', SimpleNamespace(disk_usage=fail))
    assert module.rom_cache_stats(loader.config)['max-size'] == 256 << 20


def test_cleanup_is_logged(loader: Loader, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    '''The user MUST be told when the cache is cleaned up, which setting the limit has, and how to free the space.'''
    for number in range(40):
        path = tmp_path / f'{number}.nes'
        path.write_bytes(ROM_DATA)
        with loader.open(LoadSettings(path=path, format=INES), report=True) as cached:
            cached.rom()
            cached.report = {'data': os.urandom(0x800).hex()}
    close_rom_caches()
    loader.config = CacheConfig.model_validate({'path': loader.config.path, 'rom': {'max-size': 0x18000}})
    caplog.clear()
    loader.hash(LoadSettings(path=tmp_path / '0.nes', skip_formats=frozenset({'a'})))
    close_rom_caches()
    warnings = [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
    assert len(warnings) == 1
    for part in ('96.000 KiB', 'cache.rom.max-size', 'frit cache prune'):
        assert part in warnings[0]


@pytest.fixture
def old_database(loader: Loader) -> Path:
    '''The database of an older version, with a journal.'''
    path = loader.config.rom_info_path
    path.parent.mkdir(parents=True)
    with closing(sqlite3.connect(path)) as db:
        db.execute('CREATE TABLE report (key TEXT)')
    path.with_name(path.name + '-journal').write_bytes(bytes(10))
    path.with_suffix('.lock').touch()
    return path


def test_delete_old_rom_cache(loader: Loader, old_database: Path) -> None:
    '''The old database MUST be deleted with its journal unless it is in use, and its lock file MUST stay.'''
    size = old_database.stat().st_size + 10
    with FileLock(old_database.with_suffix('.lock')):
        assert module.delete_old_rom_cache(loader.config) == (False, 0)
    assert old_database.exists()
    assert module.delete_old_rom_cache(loader.config) == (True, size)
    assert [path.name for path in old_database.parent.iterdir()] == ['cache.lock']
    assert module.delete_old_rom_cache(loader.config) == (None, 0)


@pytest.mark.parametrize('windows', (False, True))
def test_old_rom_cache_open_elsewhere(windows: bool, loader: Loader, old_database: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''On Windows, a file that something has open MUST count as in use. Elsewhere, the error MUST be raised.'''
    def fail(_path: Path) -> None:
        raise PermissionError('denied')

    monkeypatch.setattr(type(old_database), 'unlink', fail)
    monkeypatch.setattr(module, 'os', SimpleNamespace(name='nt' if windows else 'posix'))
    if windows:
        assert module.delete_old_rom_cache(loader.config) == (False, 0)
    else:
        with pytest.raises(PermissionError):
            module.delete_old_rom_cache(loader.config)


def test_prune_and_stats(loader: Loader, game: Path, tmp_path: Path, old_database: Path) -> None:
    '''The reports about the cache MUST count each kind of entry, and the old database.'''
    loader.hash(LoadSettings(path=game))
    (tmp_path / 'other').touch()
    assert loader.counts() == (1, 1, 0)
    stats = module.rom_cache_stats(loader.config)
    assert stats == {
        'path': str(loader.config.path / 'rom'), 'entries': 2, 'selection': 1, 'content': 1, 'metadata': 0, 'size': stats['size'],
        'file-size': stats['file-size'], 'max-size': stats['max-size'],
    }
    assert 0 < stats['size'] <= stats['file-size']
    close_rom_caches()

    game.unlink()
    result = module.prune_rom_cache(loader.config, check=True)
    assert result == {
        'removed': 2, 'freed': result['freed'], 'selection': 1, 'content': 1, 'metadata': 0, 'compacted': True, 'old-database': True,
    }
    assert result['freed'] > 0
    assert not old_database.exists()


def test_nearest_existing(tmp_path: Path) -> None:
    assert module.nearest_existing(tmp_path) == tmp_path
    assert module.nearest_existing(tmp_path / 'a' / 'b') == tmp_path
