# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Populate the ROM cache for outputs published by manage.'''

from dataclasses import dataclass, replace
from enum import StrEnum
from typing import TYPE_CHECKING
lazy from concurrent.futures import BrokenExecutor, CancelledError
lazy from contextlib import ExitStack

lazy from frit.core.dat.match import MatchSubject
lazy from frit.core.file.patch import get_autopatches
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.cache import HashValue, LookupRequest, ROMResult, Selection
lazy from frit.core.rom.cartridge.rom_weaver import untrimmed_format
lazy from frit.core.rom.hash import HASH_SELECTORS, select_hashes
lazy from frit.core.types.exceptions import FRITException
lazy from frit.core.types.format import FormatMatch
lazy from frit.core.util import path_dependencies_unchanged, path_fingerprint

lazy from .plan import PlannedArchive, PlannedConversion, PlannedOutput
lazy from .rom_cache import CachedROMs, LoadSettings, _split_member, open_rom_cache, selection_allowed, selection_patch_names
lazy from .rom_environment import current_environment, record_environment
lazy from .scan import RunCancelled, ScanCache, ScanOptions, load_rom, scan_path, scan_root
lazy from .selection import TrimResult
lazy from .write import StopReason

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping
    from concurrent.futures import Executor
    from pathlib import Path
    from typing import Final

    from frit.core.rom.base import ROM

    from .manage import ManageFrontend
    from .write import WrittenOutput


class CachePreload(StrEnum):
    '''How much work to do to cache new outputs.'''
    NONE = 'none'
    REUSE = 'reuse'
    FULL = 'full'


@dataclass(frozen=True, slots=True, kw_only=True)
class PreloadResult:
    '''Committed ROM counts and any interruption during preloading.'''
    preloaded: int = 0
    reused: int = 0
    stopped: StopReason | None = None


def _settings(path: Path, options: ScanOptions) -> LoadSettings:
    return LoadSettings(
        path=path, autopatch=options.autopatch, skip_formats=frozenset(options.skip_formats),
        skip_patch_formats=frozenset(options.skip_patch_formats),
        skip_container_formats=frozenset(options.skip_container_formats),
        patch_limits=options.patch_limits, raw_fallback=options.last_resort, scanned=True,
    )


def _candidates(unit: WrittenOutput) -> Iterator[tuple[Path, tuple[Path, ...], PlannedOutput, bool]]:
    output = unit.output
    if isinstance(output, PlannedArchive):
        members = tuple(member for member in output.members if isinstance(member, PlannedOutput))
        sources = {member.source.path for member in members if member.source.part is None}
        for member in members:
            source = member.source
            if source.path == source.rom_path and (
                output.copy is not None or set(source.rom_paths).difference(sources) <= {source.path}
            ):
                yield unit.paths[0] / member.path, unit.paths, member, output.copy is not None
    elif isinstance(output, tuple):
        primary = output[0]
        source = primary.source
        sources = {item.source.path for item in output if item.source.part is None}
        if source.path == source.rom_path and set(source.rom_paths).difference(sources) <= {source.path}:
            yield unit.paths[0], unit.paths, primary, False


def _source_request(output: PlannedOutput, options: ScanOptions) -> LookupRequest:
    source = output.source
    settings = _settings(source.rom_path or source.path, options)
    selection = Selection(
        format_id=source.format, member=_split_member(settings.path)[1], match_level=source.match_level,
        patches=tuple(zip(source.patches, source.patch_formats, strict=True)),
    )
    return LookupRequest(path=settings.source, selection_key=None, content_key=settings.content_key(selection))


def _transfer(
    path: Path, paths: tuple[Path, ...], output: PlannedOutput, copied_archive: bool,
    hashes: tuple[HashValue, ...], options: ScanOptions,
) -> ROMResult | None:
    source = output.source
    settings = _settings(path, options)
    try:
        if options.autopatch and get_autopatches(
            path, options.skip_patch_formats, skip_container_formats=options.skip_container_formats,
        ):
            return None
        dependencies = tuple((item, path_fingerprint(item)) for item in paths)
        patches = (
            tuple((name, path_fingerprint(name)) for name in selection_patch_names(settings, path))
            if options.autopatch else ()
        )
    except (FRITException, OSError):
        return None
    if any(fingerprint is None or fingerprint[0] != item for item, fingerprint in dependencies):
        return None
    format_id = source.format
    untrimmed = output.trim_result in (TrimResult.UNTRIMMED, TrimResult.UNVERIFIED)
    if untrimmed:
        format_id = untrimmed_format(format_id)
        hashes = tuple(
            replace(value, view='rom') for value in hashes
            if value.view.startswith(f'match/{source.part}/') and value.view.split('/', 4)[3:4] == [str(output.size)]
        )
    elif source.part == 'patched':
        hashes = tuple(value for value in hashes if value.view == 'rom')
    elif source.part is not None:
        return None
    else:
        hashes = tuple(
            value for value in hashes
            if (copied_archive or 'container/' not in value.view)
            and (path.name == source.path.name or not value.view.startswith('match/'))
        )
    if len(paths) == 1 and len(source.rom_paths) <= 1:
        existing = {(value.view, value.algorithm) for value in hashes}
        hashes += tuple(
            HashValue(view='rom', algorithm=name, value=value, size=output.size)
            for name, value in output.digests.items() if ('rom', name) not in existing
        )
    fmt = FORMAT_REGISTRY.formats.get(format_id)
    definite = (
        not untrimmed and source.part is None and not source.patches
        and source.match_level is not None and path.suffix.lower() == source.path.suffix.lower()
        and fmt is not None and format_id not in options.skip_formats and selection_allowed(settings, fmt)
    )
    if not hashes and not definite:
        return None
    selection = Selection(format_id=format_id, member=_split_member(path)[1], match_level=source.match_level, patches=())
    return ROMResult(
        path=settings.source, environment=record_environment(current_environment()), format_id=format_id,
        content_key=settings.content_key(selection), dependencies=dependencies, hashes=hashes,
        selection_key=settings.selection_key if definite else None, selection=selection if definite else None,
        selection_dependencies=(*dependencies, *patches),
    )


def _scan_output(
    path: Path, options: ScanOptions, hashes: tuple[str, ...], match_hashes: tuple[str, ...],
) -> tuple[tuple[Path, ROMResult], ...]:
    cache = open_rom_cache(options.cache) if options.cache is not None else None
    with ExitStack() as stack:
        roms = CachedROMs(cache, stack, readonly=True)
        scan_cache = ScanCache(options, roms)
        pending = [path]
        claimed: set[Path] = set()
        loaded = []
        while pending:
            current = pending.pop(0)
            if current in claimed:
                continue
            cached, = scan_cache.look_up(((current, None),))

            def describe(path: Path, _level: FormatMatch, formats: tuple[type[ROM], ...], /, *, chosen: str | None) -> tuple[Path, ...]:
                rom = load_rom(path, formats, options, chosen=chosen)
                with cached.track():
                    with select_hashes(hashes):
                        _ = rom.hashes.info
                    MatchSubject(rom, match_hashes).readable()
                return (rom.primary_path,)

            result = scan_path(current, options, FormatMatch.POSSIBLE_MATCH, describe, cached=cached)
            if result.tied:
                result = scan_path(current, options, FormatMatch.POSSIBLE_MATCH, describe, chosen=min(result.tied), cached=cached)
            if result.items:
                loaded.append((current, result.items[0], cached))
            claimed.update(result.claims)
            pending.extend(result.children)
        return tuple(
            (primary, record) for current, primary, cached in loaded
            if current not in claimed and (record := cached._result()) is not None
        )


def _copy_records(
    records: tuple[ROMResult, ...], unit: WrittenOutput, options: ScanOptions,
) -> tuple[tuple[Path, ROMResult], ...]:
    '''Reuse the cache results of an earlier published copy of the same output.'''
    if not records or not unit.verified or len(unit.fingerprints) != len(unit.paths) or not path_dependencies_unchanged(unit.fingerprints):
        return ()
    if isinstance(unit.output, tuple) and not any(_candidates(unit)):
        return ()
    primary = unit.paths[-1] if isinstance(unit.output, PlannedConversion) else unit.paths[0]
    copied = []
    for record in records:
        selection = record.selection
        if selection is None or selection.patches:
            return ()
        if not isinstance(unit.output, PlannedArchive) and primary.suffix.lower() != record.path.suffix.lower():
            return ()
        path = primary / selection.member if selection.member is not None else primary
        settings = _settings(path, options)
        try:
            files = tuple((path, path_fingerprint(path)) for path in unit.paths)
            if options.autopatch:
                if get_autopatches(path, options.skip_patch_formats, skip_container_formats=options.skip_container_formats):
                    return ()
                names = selection_patch_names(settings, path)
            else:
                names = frozenset()
        except (FRITException, OSError):
            return ()
        if any(state is None or state[0] != file for file, state in files):
            return ()
        copied.append((path, replace(
            record, path=settings.source, content_key=settings.content_key(selection),
            selection_key=settings.selection_key, dependencies=files,
            hashes=tuple(value for value in record.hashes if not value.view.startswith('match/') or primary.name == record.path.name),
            selection_dependencies=(*files, *((name, path_fingerprint(name)) for name in names)),
            variant=None, report=None, report_dependencies=(),
        )))
    return tuple(copied)


def preload_written_roms(
    mode: CachePreload, written: tuple[WrittenOutput, ...], copies: Mapping[int, tuple[int, ...]], options: ScanOptions, hashes: tuple[str, ...],
    match_hashes: tuple[str, ...], stopped: StopReason | None, frontend: ManageFrontend,
    executor: Executor | None, max_pending: int, cancelled: Callable[[], bool] | None,
) -> PreloadResult:
    '''Transfer reusable records and optionally scan outputs with incomplete records.'''
    if mode is CachePreload.NONE or not written or stopped is StopReason.CANCELLED or options.cache is None:
        return PreloadResult()
    cache = open_rom_cache(options.cache)
    written = tuple(replace(unit, paths=tuple(map(scan_root, unit.paths))) for unit in written)
    if cache is None:
        return PreloadResult()

    reused: set[Path] = set()
    complete: set[Path] = set()
    required = {HASH_SELECTORS[name] for name in hashes}
    copy_sources = {index for earlier in copies.values() for index in earlier} if mode is CachePreload.FULL else set()
    committed: dict[int, list[ROMResult]] = {}
    for unit in written:
        if not unit.verified or len(unit.fingerprints) != len(unit.paths) or not path_dependencies_unchanged(unit.fingerprints):
            continue
        candidates = tuple(_candidates(unit))
        found = cache.lookup_many((_source_request(output, options) for _, _, output, _ in candidates), readonly=True)
        for (path, paths, output, copied_archive), lookup in zip(candidates, found, strict=True):
            if not path_dependencies_unchanged(output.source.fingerprints):
                continue
            result = _transfer(path, paths, output, copied_archive, lookup.hashes, options)
            if result is None:
                continue
            count, ok = cache.commit((result,), warn=False)
            if count:
                reused.add(path)
                index = unit.output_indices[0]
                if result.selection is not None and index in copy_sources:
                    committed.setdefault(index, []).append(result)
            if ok and count and result.selection and not match_hashes and len(unit.paths) == 1 and not isinstance(unit.output, PlannedArchive):
                accepted = cache.lookup(LookupRequest(
                    path=result.path, selection_key=result.selection_key, content_key=result.content_key,
                ), readonly=True)
                if accepted.selection and required <= {value.algorithm for value in accepted.hashes if value.view == 'rom'}:
                    complete.add(unit.paths[0])
    saved = set(reused)
    if mode is CachePreload.REUSE or stopped is not None:
        return PreloadResult(preloaded=len(saved), reused=len(reused))

    pending = tuple(unit for unit in written if unit.paths[0] not in complete)
    if not pending:
        return PreloadResult(preloaded=len(saved), reused=len(reused))
    by_index = {unit.output_indices[0]: unit for unit in pending}
    # A copy with files that were not compared with the source can have other data than the copies after it.
    usable = {index for index, unit in by_index.items() if unit.verified}
    parents = {
        index: next((earlier for earlier in copies.get(index, ()) if earlier in usable), None)
        for index in by_index
    }
    first = tuple(index for index, parent in parents.items() if parent is None)
    later = tuple(index for index, parent in parents.items() if parent is not None)

    def primary(unit: WrittenOutput) -> Path:
        return unit.paths[-1] if isinstance(unit.output, PlannedConversion) else unit.paths[0]

    def scan_batch(indices: tuple[int, ...]) -> tuple[tuple[tuple[Path, ROMResult], ...], ...]:
        paths = tuple(primary(by_index[index]) for index in indices)
        if executor is None:
            return tuple(_scan_output(path, options, hashes, match_hashes) for path in paths)
        futures = [executor.submit(_scan_output, path, options, hashes, match_hashes) for path in paths]
        try:
            return tuple(future.result() for future in futures)
        finally:
            for future in futures:
                future.cancel()

    try:
        with frontend.preloading(len(pending)) as advance:
            def publish(index: int, records: tuple[tuple[Path, ROMResult], ...], /, *, transferred: bool = False) -> bool:
                accepted = []
                previous = {record.content_key: record for record in committed.get(index, ())}
                failed = False
                for path, record in records:
                    count, ok = cache.commit((record,), warn=False)
                    if count:
                        if record.selection is None and (earlier := previous.get(record.content_key)) is not None:
                            record = replace(record, selection=earlier.selection, selection_key=earlier.selection_key)
                        accepted.append(record)
                        unit = by_index[index]
                        identity = path if isinstance(unit.output, PlannedArchive) else primary(unit)
                        saved.add(identity)
                        if transferred:
                            reused.add(identity)
                    failed |= not ok
                if records:
                    committed[index] = accepted
                if advance is not None:
                    advance()
                return failed

            for wave in (first, later):
                for start in range(0, len(wave), max_pending):
                    if cancelled is not None and cancelled():
                        raise RunCancelled()
                    batch = wave[start:start + max_pending]
                    transfers: dict[int, tuple[tuple[Path, ROMResult], ...]] = {}
                    for index in batch:
                        parent = parents[index]
                        if parent is None:
                            continue
                        records = committed.get(parent, ())
                        found = cache.lookup_many((
                            LookupRequest(path=item.path, selection_key=item.selection_key, content_key=item.content_key)
                            for item in records
                        ), readonly=True)
                        if any(item.selection != lookup.selection for item, lookup in zip(records, found, strict=True)):
                            continue
                        current = tuple(
                            replace(item, hashes=lookup.hashes) for item, lookup in zip(records, found, strict=True)
                        )
                        if copied := _copy_records(current, by_index[index], options):
                            transfers[index] = copied
                    to_scan = tuple(index for index in batch if index not in transfers)
                    scanned = scan_batch(to_scan)
                    if cancelled is not None and cancelled():
                        raise RunCancelled()
                    failed = False
                    for index, scanned_records in zip(to_scan, scanned, strict=True):
                        failed |= publish(index, scanned_records)
                    for index, copied_records in transfers.items():
                        failed |= publish(index, copied_records, transferred=True)
                    if failed:
                        frontend.warn('Some results could not be saved while pre-loading the ROM cache')
    except (CancelledError, RunCancelled):
        stopped = StopReason.CANCELLED
    except BrokenExecutor:
        stopped = StopReason.WORKER_LOST
        frontend.warn('A worker was lost while pre-loading the ROM cache')
    return PreloadResult(preloaded=len(saved), reused=len(reused), stopped=stopped)


__all__: Final = ('CachePreload', 'PreloadResult', 'preload_written_roms')
