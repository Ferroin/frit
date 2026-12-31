# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for transferring and filling the cache for published ROMs.'''

from concurrent.futures import BrokenExecutor, CancelledError
from dataclasses import replace
from typing import TYPE_CHECKING, Final
lazy from concurrent.futures import ThreadPoolExecutor
lazy from contextlib import nullcontext
lazy from pathlib import PurePosixPath
lazy from zipfile import ZipFile

import pytest

from frit.core.rom.cache import HashValue
from frit.frontend._common.manage import ManageFrontend
lazy from frit.config import CacheConfig
lazy from frit.core.file.patch import DEFAULT_LIMITS
lazy from frit.core.rom.cache import LookupRequest, ROMDiskCache
lazy from frit.core.types.format import FormatMatch
lazy from frit.core.util import path_fingerprint
lazy from frit.frontend._common import manage_cache as module
lazy from frit.frontend._common.manage_cache import CachePreload, PreloadResult, preload_written_roms
lazy from frit.frontend._common.plan import PlannedArchive, PlannedConversion, PlannedOutput
lazy from frit.frontend._common.rom_cache import close_rom_caches, open_rom_cache
lazy from frit.frontend._common.scan import ScanOptions, ScanResult
lazy from frit.frontend._common.selection import SourceRef, TrimResult
lazy from frit.frontend._common.write import StopReason, WrittenOutput
lazy from tests.helpers import synthetic_gb_rom

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from contextlib import AbstractContextManager
    from pathlib import Path
    from typing import Self

GB: Final = 'nintendo-gameboy-cgb-unsupported'
ROM_HASH: Final = HashValue(view='rom', algorithm='crc32', value='01234567', size=32768)
MATCH_HASH: Final = replace(ROM_HASH, view='match/data/padded/32768/game.gb')
CONTAINER_HASH: Final = replace(ROM_HASH, view='container/crc32')


@pytest.fixture
def options(tmp_path: Path) -> Iterator[ScanOptions]:
    cache = CacheConfig.model_validate({'path': tmp_path / 'cache', 'rom': {'min-hash-size': 0}})
    yield ScanOptions(
        root=tmp_path, autopatch=False, skip_formats=(), skip_patch_formats=(), skip_container_formats=(),
        patch_limits=DEFAULT_LIMITS, cache=cache,
    )
    close_rom_caches()


@pytest.fixture
def unit(tmp_path: Path) -> WrittenOutput:
    path = tmp_path / 'game.gb'
    path.write_bytes(synthetic_gb_rom(0))
    source = SourceRef(
        path=path, rom_path=path, rom_paths=(path,), format=GB, match_level=FormatMatch.FULL_MATCH,
        fingerprints=((path, path_fingerprint(path)),),
    )
    output = PlannedOutput(path=PurePosixPath(path.name), size=32768, source=source)
    return WrittenOutput((0,), (path,), (output,), source.fingerprints)


def destination(unit: WrittenOutput, path: Path, index: int = 1) -> WrittenOutput:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(unit.paths[0].read_bytes())
    return replace(unit, paths=(path,), output_indices=(index,), fingerprints=((path, path_fingerprint(path)),))


def transfer(unit: WrittenOutput, options: ScanOptions) -> module.ROMResult:
    output = unit.output
    assert isinstance(output, tuple)
    result = module._transfer(unit.paths[0], unit.paths, output[0], False, (ROM_HASH,), options)
    assert result is not None
    return result


class Frontend(ManageFrontend):
    '''Observe cache progress and warnings.'''

    __slots__ = ('progress', 'total', 'warnings')

    def __init__(self: Self) -> None:
        self.total = self.progress = 0
        self.warnings: list[str] = []

    def preloading(self: Self, total: int, /) -> AbstractContextManager[Callable[[], None] | None]:
        self.total = total

        def advance() -> None:
            self.progress += 1

        return nullcontext(advance)

    def warn(self: Self, message: str, /) -> None:
        self.warnings.append(message)


def test_full_reuses_first_conversion(unit: WrittenOutput, options: ScanOptions) -> None:
    '''Workers scan the first conversion and the writer publishes the copy from its cache record.'''
    assert isinstance(unit.output, tuple)
    output = unit.output[0]
    first = replace(unit, output=PlannedConversion(path=output.path, source=output.source, format=GB, originals=(output,)))
    second = destination(first, options.root / 'copy' / 'game.gb')
    frontend = Frontend()

    with ThreadPoolExecutor(1) as executor:
        result = preload_written_roms(
            CachePreload.FULL, (first, second), {1: (0,)}, options, ('crc32',), (), None, frontend, executor, 1, None,
        )

    assert result == PreloadResult(2, 1)
    assert (frontend.total, frontend.progress, frontend.warnings) == (2, 2, [])
    assert options.cache is not None
    cache = open_rom_cache(options.cache)
    assert cache is not None
    first_record, second_record = (
        cache.lookup(LookupRequest(path=path, selection_key=settings.selection_key, content_key=settings.content_key))
        for path in (first.paths[0], second.paths[0]) for settings in (module._settings(path, options),)
    )
    assert first_record.hashes and second_record.hashes == first_record.hashes


def test_full_skips_complete_transfer(unit: WrittenOutput, options: ScanOptions, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A transferred record with all requested hashes does not need a scan.'''
    assert options.cache is not None
    cache = open_rom_cache(options.cache)
    assert cache is not None
    assert cache.commit((transfer(unit, options),)) == (1, True)
    target = destination(unit, options.root / 'copy' / 'game.gb')
    frontend = Frontend()
    monkeypatch.setattr(module, '_scan_output', lambda *_args: pytest.fail('complete record was rescanned'))
    assert preload_written_roms(CachePreload.FULL, (target,), {}, options, ('crc32',), (), None, frontend, None, 1, None) == PreloadResult(1, 1)
    assert frontend.total == 0


@pytest.mark.parametrize('kind', ('patched', 'trimmed', 'renamed', 'archive', 'other', 'unrecognized'))
def test_transfer_uses_only_valid_views(kind: str, unit: WrittenOutput, options: ScanOptions) -> None:
    '''Hash views and detection records only transfer when valid for the output.'''
    assert isinstance(unit.output, tuple)
    output = unit.output[0]
    path = unit.paths[0]
    hashes: tuple[HashValue, ...] = (ROM_HASH, MATCH_HASH, CONTAINER_HASH)
    if kind == 'patched':
        output = replace(output, source=replace(output.source, part='patched'))
    elif kind == 'trimmed':
        output = replace(
            output, trim_result=TrimResult.UNVERIFIED,
            source=replace(output.source, part='data', format=f'{GB}-rom-weaver-trimmed'),
        )
        hashes = (*hashes, replace(MATCH_HASH, view='match/data/padded/123/game.gb'))
    elif kind == 'renamed':
        path = path.with_suffix('.bin')
        path.touch()
    elif kind == 'other':
        output = replace(output, source=replace(output.source, part='raw'))
    elif kind == 'unrecognized':
        output = replace(output, source=replace(output.source, match_level=None))
        hashes = ()
    result = module._transfer(path, (path,), output, kind == 'archive', hashes, options)

    if kind in ('other', 'unrecognized'):
        assert result is None
    else:
        assert result is not None
        assert result.format_id == GB
        assert result.hashes == (hashes if kind == 'archive' else (ROM_HASH,))
        assert (result.selection is not None) == (kind == 'archive')


@pytest.mark.parametrize('problem', ('patch', 'unreadable', 'missing'))
def test_transfer_rejects_unsafe_target(
    problem: str, unit: WrittenOutput, options: ScanOptions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Existing patches and unavailable outputs invalidate source records.'''
    path = unit.paths[0]
    assert isinstance(unit.output, tuple)
    if problem == 'patch':
        path.with_suffix('.ips').touch()
        options = replace(options, autopatch=True)
    elif problem == 'unreadable':
        def denied(_path: Path) -> None:
            raise PermissionError('test: cannot read the target')

        monkeypatch.setattr(module, 'path_fingerprint', denied)
    else:
        path.unlink()
    assert module._transfer(path, (path,), unit.output[0], False, (ROM_HASH,), options) is None


@pytest.mark.parametrize('problem', ('absent', 'changed', 'partial', 'undetected', 'patched', 'renamed', 'target-patch', 'denied', 'missing'))
def test_dependent_copy_rejects_unsafe_records(
    problem: str, unit: WrittenOutput, options: ScanOptions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''A dependent copy must be scanned when the first result cannot describe its bytes.'''
    record = transfer(unit, options)
    path = options.root / 'copy' / ('game.bin' if problem == 'renamed' else 'game.gb')
    copy = destination(unit, path)
    records: tuple[module.ROMResult, ...] = (record,)
    if problem == 'absent':
        records = ()
    elif problem == 'changed':
        path.write_bytes(b'new bytes')
    elif problem == 'partial':
        assert isinstance(copy.output, tuple)
        output = copy.output[0]
        copy = replace(copy, output=(replace(output, source=replace(output.source, rom_paths=(*output.source.rom_paths, path))),))
    elif problem == 'undetected':
        records = (replace(record, selection=None),)
    elif problem == 'patched':
        assert record.selection is not None
        records = (replace(record, selection=replace(record.selection, patches=((path.with_suffix('.ips'), 'ips'),))),)
    elif problem == 'target-patch':
        path.with_suffix('.ips').touch()
        options = replace(options, autopatch=True)
    elif problem in ('denied', 'missing'):
        def fingerprint(_path: Path) -> None:
            if problem == 'denied':
                raise PermissionError('test: cannot read the target')

        monkeypatch.setattr(module, 'path_fingerprint', fingerprint)

    assert module._copy_records(records, copy, options) == ()


def test_copy_archive_member(unit: WrittenOutput, options: ScanOptions) -> None:
    '''The cache key for a copied member uses the new archive and the same member name.'''
    assert isinstance(unit.output, tuple)
    output = unit.output[0]
    packed = options.root / 'packed.zip'
    with ZipFile(packed, 'w') as archive:
        archive.write(unit.paths[0], 'game.gb')
    record = module._transfer(packed / 'game.gb', (packed,), output, True, (ROM_HASH, MATCH_HASH), options)
    assert record is not None and record.selection is not None
    archive_output = PlannedArchive(path=PurePosixPath(packed.name), members=(output,), copy=output)
    first = WrittenOutput((0,), (packed,), archive_output, ((packed, path_fingerprint(packed)),))
    second = destination(first, options.root / 'copy.zip')
    assert tuple(module._candidates(first)) == ((packed / 'game.gb', (packed,), output, True),)
    copied, = module._copy_records((record,), second, replace(options, autopatch=True))
    assert copied.selection == record.selection
    assert copied.path == second.paths[0]
    assert copied.hashes == (ROM_HASH,)
    assert copied.content_key != record.content_key
    assert copied.selection_key != record.selection_key


def test_scan_resolves_ties_and_skips_claimed_paths(
    unit: WrittenOutput, options: ScanOptions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''A tied archive member is retried with a stable choice and claimed children are skipped.'''
    parent = options.root / 'archive.zip'
    primary = unit.paths[0]
    claimed = options.root / 'track.bin'
    recorded: list[tuple[Path, str | None]] = []

    def scan(path: Path, *_args: object, chosen: str | None = None, **_kwargs: object) -> ScanResult[object]:
        recorded.append((path, chosen))
        if path == parent:
            return ScanResult(children=(primary, claimed))
        assert path == primary
        if chosen is None:
            return ScanResult(tied=('second', 'first'))
        return ScanResult(items=(object(),), claims=(claimed,))

    monkeypatch.setattr(module, 'scan_path', scan)
    assert module._scan_output(parent, replace(options, cache=None), (), ()) == ()
    assert recorded == [(parent, None), (primary, None), (primary, 'first')]


@pytest.mark.parametrize('failure', (CancelledError, BrokenExecutor))
def test_worker_failure_preserves_preloaded_records(
    failure: type[Exception], unit: WrittenOutput, options: ScanOptions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''A worker failure retains records committed in an earlier batch.'''
    frontend = Frontend()
    other = destination(unit, options.root / 'copy' / 'game.gb')
    record = transfer(unit, options)

    def scan(path: Path, *_args: object) -> tuple[module.ROMResult, ...]:
        if path == other.paths[0]:
            raise failure()
        return (record,)

    monkeypatch.setattr(module, '_scan_output', scan)
    with ThreadPoolExecutor(1) as executor:
        result = preload_written_roms(
            CachePreload.FULL, (replace(unit, fingerprints=()), replace(other, fingerprints=())), {},
            options, ('sha1',), (), None, frontend, executor, 1, None,
        )
    assert result == PreloadResult(1, 0, StopReason.CANCELLED if failure is CancelledError else StopReason.WORKER_LOST)
    assert frontend.progress == 1
    assert len(frontend.warnings) == (failure is BrokenExecutor)


def test_failed_cache_write_warns_for_batch(
    unit: WrittenOutput, options: ScanOptions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''A failed cache write contributes no records to the counters and emits one warning.'''
    record = transfer(unit, options)
    monkeypatch.setattr(module, '_scan_output', lambda *_args: (record, record))
    monkeypatch.setattr(ROMDiskCache, 'commit', lambda *_args, **_kwargs: (0, False))
    frontend = Frontend()
    result = preload_written_roms(CachePreload.FULL, (unit,), {}, options, (), (), None, frontend, None, 1, None)
    assert result == PreloadResult()
    assert frontend.progress == 1
    assert len(frontend.warnings) == 1


def test_cancel_before_committing_scan(unit: WrittenOutput, options: ScanOptions, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Cancellation after a scan discards its uncommitted results.'''
    record = transfer(unit, options)
    cancelled = False

    def scan(*_args: object) -> tuple[module.ROMResult, ...]:
        nonlocal cancelled
        cancelled = True
        return (record,)

    monkeypatch.setattr(module, '_scan_output', scan)
    incomplete = replace(unit, fingerprints=())
    result = preload_written_roms(
        CachePreload.FULL, (incomplete,), {}, options, (), (), None, Frontend(), None, 1, lambda: cancelled,
    )
    assert result == PreloadResult(stopped=StopReason.CANCELLED)


@pytest.mark.parametrize('reason', ('cancel', 'uncached', 'disabled', 'changed', 'stopped'))
def test_preload_restrictions(reason: str, unit: WrittenOutput, options: ScanOptions) -> None:
    '''Preloading respects stop reasons and will not transfer stale source data.'''
    stopped = None
    if reason in ('cancel', 'stopped'):
        stopped = StopReason.CANCELLED if reason == 'cancel' else StopReason.DISK_FULL
    elif reason == 'uncached':
        options = replace(options, cache=None)
    elif reason == 'disabled':
        options = replace(options, cache=CacheConfig.model_validate({'rom': {'max-size': 0}}))
    else:
        other = destination(unit, options.root / 'copy' / 'game.gb')
        unit.paths[0].write_bytes(b'different source bytes')
        unit = other
    frontend = Frontend()
    mode = CachePreload.REUSE if reason == 'changed' else CachePreload.FULL
    result = preload_written_roms(mode, (unit,), {}, options, (), (), stopped, frontend, None, 1, None)
    assert result == (PreloadResult(1, 1) if reason == 'stopped' else PreloadResult())
    assert frontend.total == 0


def test_incomplete_packed_rom_has_no_candidate(unit: WrittenOutput) -> None:
    '''Packing only the primary file cannot carry over a multi-file ROM's record.'''
    assert isinstance(unit.output, tuple)
    output = unit.output[0]
    source = replace(output.source, rom_paths=(*output.source.rom_paths, unit.paths[0].with_suffix('.bin')))
    packed = PlannedArchive(path=PurePosixPath('game.zip'), members=(replace(output, source=source),))
    assert tuple(module._candidates(replace(unit, output=packed))) == ()


def test_reuse_skips_target_with_an_autopatch(unit: WrittenOutput, options: ScanOptions) -> None:
    '''A target sidecar prevents committing the source selection even if the source is unpatched.'''
    target = destination(unit, options.root / 'copy' / 'game.gb')
    target.paths[0].with_suffix('.ips').touch()
    result = preload_written_roms(
        CachePreload.REUSE, (target,), {}, replace(options, autopatch=True), (), (), None, Frontend(), None, 1, None,
    )
    assert result == PreloadResult()


def test_full_rescans_copy_if_first_scan_cannot_be_transferred(
    unit: WrittenOutput, options: ScanOptions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''A missing first-wave record does not prevent subsequent copies from being scanned.'''
    first = replace(unit, fingerprints=())
    second = destination(first, options.root / 'copy' / 'game.gb')
    record = transfer(second, options)
    scanned = []

    def scan(path: Path, *_args: object) -> tuple[module.ROMResult, ...]:
        scanned.append(path)
        return (record,) if path == second.paths[0] else ()

    monkeypatch.setattr(module, '_scan_output', scan)
    result = preload_written_roms(CachePreload.FULL, (first, second), {1: (0,)}, options, ('sha1',), (), None, Frontend(), None, 1, None)
    assert result == PreloadResult(1, 1)
    assert scanned == [first.paths[0], second.paths[0]]
