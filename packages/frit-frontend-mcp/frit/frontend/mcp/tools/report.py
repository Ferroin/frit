# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tools reporting on directories of ROMs.'''

import contextlib
import os

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Literal, cast
lazy from functools import partial

lazy from frit.core.dat.match import MatchKind
lazy from frit.core.dat.registry import DATABASE_REGISTRY
lazy from frit.core.rom.hash import apply_hash_selection
lazy from frit.core.types.format import FormatMatch
lazy from frit.frontend._common.match_hashes import match_hash_warnings, select_match_hashes
lazy from frit.frontend._common.scan import SCAN_BATCH_SIZE, ScanOptions, load_rom, run_scan, scan_batch
lazy from mcp.server.mcpserver.exceptions import ToolError

lazy from ._context import _database, _database_collection, _database_collections
lazy from ._filter import DatFilters, LibretroFilters, NameFilters, entry_filter
lazy from .. import _worker
lazy from .._io import excluded

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from frit.core.dat.databases.retroachievements import RetroAchievementsDatabasePlugin
    from frit.core.rom.base import ROM

    from ._context import ToolContext, ToolFunction


@dataclass(frozen=True, slots=True, kw_only=True)
class _Described:
    '''What a report tool reports about a ROM.

       `row` holds the values of its row that are specific to the tool, or
       None if it gets no row. `filtered` says that the only entries it
       matched were left out by the filters of the tool. `entries` holds
       keys of the DAT entries it matched. A ROM without a row that is not
       filtered is ignored.'''
    row: dict[str, Any] | None
    filtered: bool = False
    entries: tuple[tuple[int, int], ...] = ()


def _first_format(_path: Path, formats: tuple[str, ...], /) -> str:
    '''Return the format ID that sorts first, as there is nobody to ask which of the formats to load a ROM as.'''
    return min(formats)


def tools(context: ToolContext, /) -> dict[str, ToolFunction]:
    '''Return the report tools, using the state and helpers of `context`.'''
    state = context.state
    submitted_source = context.inputs.source
    local_path = context.inputs.local_path
    container_exclusions = context.inputs.container_exclusions
    output_file = context.outputs.file
    rom_options = context.rom_options
    patch_exclusions = context.inputs.patch_exclusions
    dat_disk_cache = context.dat_disk_cache

    def scan_report(
        directory: str, describe: Callable[[ROM], _Described], report_format: Literal['json', 'yaml', 'csv'], output_path: str | None,
        *, autopatch: bool, last_resort: bool | None = None, min_match: str = 'POSSIBLE_MATCH', count_filtered: bool = True,
        additional_rows: Callable[[set[tuple[int, int]]], list[dict[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        # additional_rows is given the keys of the entries matched by the ROMs in the report.
        import csv
        import json

        from io import StringIO

        from .._configuration import serialize_config

        root = local_path(directory)
        if not root.is_dir():
            raise ToolError(f'Not a directory: {root}')
        minimum = FormatMatch.__members__.get(min_match.upper())
        if minimum is None or minimum is FormatMatch.UNDETECTABLE:
            raise ToolError(f'{min_match} is not a recognized detection level')
        _, skip_rom, skip_container = rom_options(None, None, None)
        options = ScanOptions(
            root=root, autopatch=autopatch, skip_formats=skip_rom, skip_patch_formats=patch_exclusions(None),
            skip_container_formats=skip_container, patch_limits=state.snapshot.patch_limits, last_resort=last_resort,
            cache=state.snapshot.config.cache,
        )

        def describe_path(
            path: Path, level: FormatMatch, formats: tuple[type[ROM], ...], /, *, chosen: str | None,
        ) -> tuple[_Described, ...]:
            rom = load_rom(path, formats, options, chosen=chosen)
            described = describe(rom)
            if described.row is None:
                return (described,) if described.filtered else ()
            if type(rom) not in formats:
                # A raw fallback loaded after the detected formats failed.
                level = FormatMatch.POSSIBLE_MATCH
            row = {**described.row, 'path': str(path.relative_to(root)), 'format': rom.META.id, 'format_match': level.name}
            return (replace(described, row=row),)

        # The tool already runs in a worker process, so the scan does not use any.
        scan = run_scan(
            root, None, None, choose_format=_first_format, batch_size=SCAN_BATCH_SIZE,
            scan_batch=partial(scan_batch, options=options, minimum=minimum, describe=describe_path),
        )
        found = scan.items
        rows = [described.row for described in found if described.row is not None]
        errors = [{'path': str(failure.path.relative_to(root)), 'error': failure.error} for failure in scan.errors]

        if additional_rows is not None:
            rows.extend(additional_rows({key for described in found for key in described.entries}))
        if report_format == 'csv':
            buffer = StringIO(newline='')
            fields = ['path', *sorted({key for row in rows for key in row if key != 'path'})]
            writer = csv.DictWriter(buffer, fieldnames=fields)
            writer.writeheader()
            for row in rows:
                writer.writerow({key: json.dumps(value) if isinstance(value, (dict, list)) else value for key, value in row.items()})
            report = buffer.getvalue()
        else:
            report = serialize_config({'rows': rows}, report_format)
        result: dict[str, Any] = {'reported': len(rows), 'ignored': scan.ignored, 'errors': errors}
        if count_filtered:
            result['filtered'] = sum(1 for described in found if described.filtered)
        if output_path is None:
            result['report'] = report
        else:
            with output_file(output_path) as output:
                output.write_text(report, encoding='utf-8', newline='')
            result['path'] = output_path
        return {'result': result}

    def rom_report(
        directory: str, min_match: str = 'POSSIBLE_MATCH', hashes: list[str] | None = None,
        report_format: Literal['json', 'yaml', 'csv'] = 'json', output_path: str | None = None, *, autopatch: bool = True,
    ) -> dict[str, Any]:
        '''Scan a local directory for ROMs and report their format, metadata, and hashes.

        JSON and YAML reports hold the rows under rows.

        Patches found beside a ROM are applied to it, unless autopatch is false.

        Return report text as JSON, YAML, or CSV, or write it to a new local output_path.
        '''
        configured = state.snapshot.default_hashes

        try:
            selected = configured if hashes is None else apply_hash_selection(hashes, configured)
        except ValueError as e:
            raise ToolError(str(e)) from e

        def describe(rom: ROM) -> _Described:
            return _Described(row={'rom': rom.serializable_info_with_hashes(selected)})

        return scan_report(directory, describe, report_format, output_path, autopatch=autopatch, min_match=min_match, count_filtered=False)

    def dat_report(
        directory: str, dat_data: str | None = None, dat_filename: str | None = None, dat_path: str | None = None,
        db_ids: list[str] | None = None, min_match: str = 'DERIVED_IDENTIFIER',
        report_format: Literal['json', 'yaml', 'csv'] = 'json', output_path: str | None = None, *,
        dat_formats: list[str] | None = None, exclude_dat_formats: list[str] | None = None,
        recursive: bool = True, strict: bool = False, filters: DatFilters | None = None, autopatch: bool = True,
        match_hashes: list[str] | None = None,
        match_headered: bool = True,
        raw_fallback: bool | None = None,
    ) -> dict[str, Any]:
        '''Scan a local directory for ROMs and match them against DATs or managed databases.

        JSON and YAML reports hold the rows under rows. ROMs without matches are counted as ignored.

        raw_fallback enables the raw format for unrecognized files. If omitted, use the raw-fallback configuration key.
        Patches found beside a ROM are applied to it, unless autopatch is false.

        Supply DATs by path or Base64 data and filename, or use managed db_ids. With no source, use configured DATs.
        min_match accepts NAME, DERIVED_IDENTIFIER (the libretro ID that the data of the ROM would have in a format that
        RetroArch recognizes), IDENTIFIER, PARTIAL, DERIVED, EXACT, or MISSING (include unmatched DAT entries).
        Return report text as JSON, YAML, or CSV, or write it to a new local output_path.
        Set match_headered to false to skip matching header-stripped data.
        match_hashes selects the hashes that files are matched by, from the hashes that FDAT records: crc32, md5, sha1,
        sha256, sha512, sha3_224, sha3_256, sha3_384, sha3_512, blake2b, blake2b_256, blake2s, blake3, xxh3_64, and
        xxh3_128. Its items are applied as for hashes in rom_info, starting from sha256, sha1, md5, and crc32, which are
        also used if it is omitted. Every selected hash that a DAT records for a file must be equal. warnings in the
        result names the DATs that record none of the selected hashes.
        Each match lists required files that the ROM lacks or has with other data in missing, and sheets such as CUE that
        could not be checked in unverified: those a disc image cannot reproduce, or whose data the DAT does not record.
        A trimmed ROM of a format with known cartridge sizes matches as DERIVED if the DAT has a strong hash, such as
        SHA-1, of the full dump. The view of such a match gives stored_size, full_size, and padding_byte.
        filters selects the DAT entries that ROMs are matched against and that are listed as missing, with the ROM
        filtering options of igir (https://igir.io/roms/filtering/) as keys. ROMs whose only matches are of the other
        entries are counted in filtered instead of ignored, and the entries left out in filtered_entries. Regular
        expressions in filters use Python syntax (https://docs.python.org/3/library/re.html), not the JavaScript syntax
        of igir.
        '''
        from frit.core.dat.collection import DatabaseCollection
        from frit.core.dat.match import MatchSubject

        selected = entry_filter(filters)

        try:
            hashes = select_match_hashes(match_hashes)
        except ValueError as e:
            raise ToolError(str(e)) from e

        cfg = state.snapshot.config
        custom = any(value is not None for value in (dat_data, dat_filename, dat_path))
        if db_ids and custom:
            raise ToolError('Specify a DAT submission or db_ids')
        include_missing = min_match.upper() == 'MISSING'
        kind = MatchKind.__members__.get(min_match.upper())
        if kind is None and not include_missing:
            raise ToolError(f'{min_match} is not a recognized match kind')
        minimum = MatchKind.NAME if include_missing or kind is None else kind

        def describe(rom: ROM) -> _Described:
            result = collection.match_subject_filtered(MatchSubject(rom, hashes, match_headered=match_headered), minimum=minimum)
            matches = result.matches
            if not matches:
                return _Described(row=None, filtered=bool(result.filtered))
            strongest = [match for match in matches if match.kind == matches[0].kind]
            return _Described(
                row={'matches': [match.serializable_info for match in strongest]},
                entries=tuple((id(match.database), match.index) for match in strongest),
            )

        rejected = 0

        def missing(found: set[tuple[int, int]]) -> list[dict[str, Any]]:
            # Counts the entries the filter rejects in the same pass, so that it is applied to each entry once.
            nonlocal rejected
            rows = []

            for position, index, entry, passed in collection.entries():
                if not passed:
                    rejected += 1
                elif include_missing and (id(collection[position]), index) not in found:
                    rows.append({'path': '', 'kind': 'MISSING', 'database': collection[position].name, 'entry': entry.name})

            return rows

        path = None
        with contextlib.ExitStack() as stack:
            if db_ids:
                sources = _database_collections(db_ids)
                collection = DatabaseCollection(database for source in sources for database in source)
            else:
                path = stack.enter_context(submitted_source(dat_data, dat_filename, dat_path, prefix='dat_'))[0] if custom else cfg.dats
                if path is None:
                    raise ToolError('No DAT file specified and no default `dats` path configured')
                if not custom:
                    if not path.exists():
                        raise ToolError(f'Configured DAT path {path} does not exist')
                    if not os.access(path, os.R_OK):
                        raise ToolError(f'Configured DAT path {path} is not readable')
                collection = DatabaseCollection.scan(
                    path, recursive=recursive, formats=_worker.format_ids(DATABASE_REGISTRY, dat_formats), strict=strict,
                    skip_formats=excluded(DATABASE_REGISTRY, exclude_dat_formats, cfg.exclude_formats.dat),
                    skip_container_formats=container_exclusions(None), read_entries=True, mem_entries=cfg.cache.dat.mem_entries,
                    disk_cache=None if dat_data is not None else dat_disk_cache(),
                )
            collection = collection.with_filter(selected)
            report = scan_report(
                directory, describe, report_format, output_path, autopatch=autopatch,
                last_resort=cfg.raw_fallback if raw_fallback is None else raw_fallback,
                additional_rows=missing if include_missing or selected else None,
            )
            report['result']['filtered_entries'] = rejected
            report['result']['warnings'] = list(match_hash_warnings(collection, hashes))
            dat_errors = [error.serializable_info for error in collection.errors]
            report['result']['dat_errors'] = (
                _worker.sanitize_paths(dat_errors, path, dat_filename)
                if dat_data is not None and dat_filename is not None and path is not None else dat_errors
            )
            return report

    def lr_report(
        directory: str, min_match: str = 'POSSIBLE_MATCH', report_format: Literal['json', 'yaml', 'csv'] = 'json',
        output_path: str | None = None, database_path: str | None = None, *, filters: LibretroFilters | None = None,
        autopatch: bool = True,
        match_headered: bool = True,
    ) -> dict[str, Any]:
        '''Scan a local directory and report libretro database matches as JSON, YAML, or CSV.

        Each match lists required files that the ROM lacks in missing, and files that could not be checked in unverified.
        Both are empty for matches by an identifier.

        JSON and YAML reports hold the rows under rows. ROMs without matches get a row with no matches.

        Set match_headered to false to skip matching header-stripped data.
        Patches found beside a ROM are applied to it, unless autopatch is false.

        Optionally use a local database_path of RDB files in place of the managed libretro database.
        filters selects the database records that ROMs are matched against, with the ROM filtering options of igir
        (https://igir.io/roms/filtering/) as keys, except those for MAME devices and categories, which libretro
        databases do not record. ROMs whose only matches are of the other records are counted in filtered. Regular
        expressions in filters use Python syntax (https://docs.python.org/3/library/re.html), not the JavaScript syntax
        of igir.
        '''
        from frit.core.dat.libretro import load_database
        from frit.core.dat.match import MatchSubject

        selected = entry_filter(filters, LibretroFilters)

        if database_path is None:
            collection = _database_collection('libretro')
        else:
            collection = load_database(
                local_db=local_path(database_path), skip_container_formats=container_exclusions(None),
                mem_entries=state.snapshot.config.cache.dat.mem_entries, disk_cache=dat_disk_cache(),
            )
        collection = collection.with_filter(selected)

        def describe(rom: ROM) -> _Described:
            subject = MatchSubject(rom, match_headered=match_headered)
            result = collection.match_subject_filtered(subject)
            return _Described(
                row={
                    'libretro_id': subject.identifier('libretro_crc'),
                    'libretro_derived_id': subject.identifier('libretro_derived_id'),
                    'matches': [match.serializable_info for match in result.matches],
                },
                filtered=bool(result.filtered) and not result.matches,
            )

        return scan_report(directory, describe, report_format, output_path, autopatch=autopatch, min_match=min_match)

    def ra_report(
        directory: str, min_match: str = 'POSSIBLE_MATCH',
        api_key: str | None = None, console: int | None = None,
        report_format: Literal['json', 'yaml', 'csv'] = 'json', output_path: str | None = None, *,
        filters: NameFilters | None = None, autopatch: bool = True,
    ) -> dict[str, Any]:
        '''Scan a local directory and report RetroAchievements matches as JSON, YAML, or CSV.

        Each match lists required files that the ROM lacks in missing, and files that could not be checked in unverified.
        Both are empty for matches by an identifier.

        JSON and YAML reports hold the rows under rows. ROMs without matches get a row with no matches.

        Patches found beside a ROM are applied to it, unless autopatch is false.

        The cache, api_key, and console work as in ra_lookup.
        filters selects the games that ROMs are matched against by their titles, with filter_regex and
        filter_regex_exclude, the name filtering options of igir (https://igir.io/roms/filtering/), as keys. ROMs whose
        only matches are of the other games are counted in filtered. Regular expressions in filters use Python syntax
        (https://docs.python.org/3/library/re.html), not the JavaScript syntax of igir.
        '''
        from frit.core.dat.retroachievements.lookup import lookup

        selected = entry_filter(filters, NameFilters)

        plugin = cast('RetroAchievementsDatabasePlugin', _database('retroachievements'))
        cache = plugin.cache(api_key=api_key)

        def describe(rom: ROM) -> _Described:
            matches = lookup(rom, cache=cache, consoles=plugin.config.consoles, console=console)
            kept = [match for match in matches if selected is None or selected(match.entry)]
            return _Described(row={'matches': [match.serializable_info for match in kept]}, filtered=bool(matches) and not kept)

        return scan_report(directory, describe, report_format, output_path, autopatch=autopatch, min_match=min_match)

    return {
        'rom_report': rom_report,
        'dat_report': dat_report,
        'lr_report': lr_report,
        'ra_report': ra_report,
    }


__all__ = ('tools',)
