# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tools reporting on directories of ROMs.'''

import contextlib
import os

from typing import TYPE_CHECKING, Any, Literal, cast

lazy from frit.core.dat.match import MatchKind
lazy from frit.core.dat.registry import DATABASE_REGISTRY
lazy from frit.core.file.node import Archive
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.hash import apply_hash_selection
lazy from frit.core.types.exceptions import FRITException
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


def tools(context: ToolContext, /) -> dict[str, ToolFunction]:
    '''Return the report tools, using the state and helpers of `context`.'''
    state = context.state
    submitted_source = context.inputs.source
    local_path = context.inputs.local_path
    container_exclusions = context.inputs.container_exclusions
    output_file = context.outputs.file
    rom_options = context.rom_options
    dat_disk_cache = context.dat_disk_cache

    def scan_report(
        directory: str, describe: Callable[[ROM], dict[str, Any]], report_format: Literal['json', 'yaml', 'csv'], output_path: str | None,
        *, min_match: str = 'POSSIBLE_MATCH', additional_rows: Callable[[], list[dict[str, Any]]] | None = None,
        follow_playlists: bool = False, filtered: set[Path] | None = None,
    ) -> dict[str, Any]:
        # With filtered, describe adds the paths of the ROMs whose only matches were left out by the filters of the tool
        # to it, and they are counted as filtered instead of ignored when they have no row.
        import csv
        import json

        from io import StringIO

        from frit.core.file.node import Directory, DirectoryBase, get_node
        from frit.core.types.format import FormatMatch

        from .._configuration import serialize_config

        root = local_path(directory)
        if not root.is_dir():
            raise ToolError(f'Not a directory: {root}')
        minimum = FormatMatch.__members__.get(min_match.upper())
        if minimum is None or minimum is FormatMatch.UNDETECTABLE:
            raise ToolError(f'{min_match} is not a recognized detection level')
        # The outcome of each path scanned, which is a row, an error, or None for a path that was ignored. Paths claimed
        # as secondary files of the ROMs found are files of those ROMs, so they are left out, whenever they were scanned.
        outcomes: dict[Path, tuple[str, dict[str, Any]] | None] = {}
        claimed: set[Path] = set()
        _, skip_rom, skip_container = rom_options(None, None, None)
        archive_skip = tuple(key for key, value in FORMAT_REGISTRY.formats.items() if not value.META.multi_file)
        pending = [root]
        seen = set()

        while pending:
            path = pending.pop()
            if path in claimed:
                continue
            relative = str(path.relative_to(root))
            try:
                node = get_node(path, skip_container_formats=skip_container)
                threshold = max(minimum, FormatMatch.POSSIBLE_MATCH) if isinstance(node, DirectoryBase) else minimum
                excluded = (*skip_rom, *archive_skip) if isinstance(node, Archive) else skip_rom
                detected = FORMAT_REGISTRY.detect_format(
                    path, return_all=True, skip_formats=excluded, skip_container_formats=skip_container, autopatch=False,
                )
                candidates = [(cls, score) for cls, score in detected if score >= threshold and score is not FormatMatch.UNDETECTABLE]
                nonfallback = [(cls, score) for cls, score in candidates if not cls.META.fallback]
                if candidates:
                    cls, score = min(
                        nonfallback or candidates, key=lambda x: (-x[1], FORMAT_REGISTRY.priority(x[0]), x[0].META.id),
                    )
                    options = (cls.META.id, skip_rom, skip_container)
                    with _worker._rom(state.roms, path, path.name, options, follow_playlists=follow_playlists) as rom:
                        if rom.primary_path == rom.path:
                            claimed.update(rom.secondary_paths)
                        row = describe(rom)
                        if filtered is not None and rom.path in filtered:
                            filtered.discard(rom.path)
                            filtered.add(path)
                    if row:
                        outcomes[path] = ('row', {**row, 'path': relative, 'format': cls.META.id, 'format_match': score.name})
                    else:
                        outcomes[path] = None
                elif isinstance(node, Directory):
                    info = path.stat()
                    key = (info.st_dev, info.st_ino)
                    if key not in seen:
                        seen.add(key)
                        pending.extend(sorted((item for item in path.iterdir() if item.is_file() or item.is_dir()), reverse=True))
                elif isinstance(node, DirectoryBase):
                    pending.extend(sorted((child.path for child in node.children), reverse=True))
                else:
                    outcomes[path] = None
            except (ToolError, FRITException, OSError, ValueError) as error:
                outcomes[path] = ('error', {'path': relative, 'error': str(error)})

        counted = [outcome for path, outcome in outcomes.items() if path not in claimed]
        rows = [outcome[1] for outcome in counted if outcome is not None and outcome[0] == 'row']
        errors = [outcome[1] for outcome in counted if outcome is not None and outcome[0] == 'error']
        found = filtered or set()
        ignored = sum(1 for path, outcome in outcomes.items() if path not in claimed and outcome is None and path not in found)

        if additional_rows is not None:
            rows.extend(additional_rows())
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
        result: dict[str, Any] = {'reported': len(rows), 'ignored': ignored, 'errors': errors}
        if filtered is not None:
            result['filtered'] = len(found - claimed)
        if output_path is None:
            result['report'] = report
        else:
            with output_file(output_path) as output:
                output.write_text(report, encoding='utf-8', newline='')
            result['path'] = output_path
        return {'result': result}

    def rom_report(
        directory: str, min_match: str = 'POSSIBLE_MATCH', hashes: list[str] | None = None,
        report_format: Literal['json', 'yaml', 'csv'] = 'json', output_path: str | None = None,
    ) -> dict[str, Any]:
        '''Scan a local directory for ROMs and report their format, metadata, and hashes.

        JSON and YAML reports hold the rows under rows.

        Return report text as JSON, YAML, or CSV, or write it to a new local output_path.
        '''
        configured = state.snapshot.default_hashes
        selected = configured if hashes is None else apply_hash_selection(hashes, configured)

        def describe(rom: ROM) -> dict[str, Any]:
            return {'rom': rom.serializable_info_with_hashes(selected)}

        return scan_report(directory, describe, report_format, output_path, min_match=min_match)

    def dat_report(
        directory: str, dat_data: str | None = None, dat_filename: str | None = None, dat_path: str | None = None,
        db_ids: list[str] | None = None, min_match: str = 'IDENTIFIER',
        report_format: Literal['json', 'yaml', 'csv'] = 'json', output_path: str | None = None, *,
        dat_formats: list[str] | None = None, exclude_dat_formats: list[str] | None = None,
        recursive: bool = True, strict: bool = False, filters: DatFilters | None = None,
    ) -> dict[str, Any]:
        '''Scan a local directory for ROMs and match them against DATs or managed databases.

        JSON and YAML reports hold the rows under rows. ROMs without matches are counted as ignored.

        Supply DATs by path or Base64 data and filename, or use managed db_ids. With no source, use configured DATs.
        min_match accepts NAME, IDENTIFIER, PARTIAL, DERIVED, EXACT, or MISSING (include unmatched DAT entries).
        Return report text as JSON, YAML, or CSV, or write it to a new local output_path.
        filters selects the DAT entries that ROMs are matched against and that are listed as missing, with the ROM
        filtering options of igir (https://igir.io/roms/filtering/) as keys. ROMs whose only matches are of the other
        entries are counted in filtered instead of ignored, and the entries left out in filtered_entries. Regular
        expressions in filters use Python syntax (https://docs.python.org/3/library/re.html), not the JavaScript syntax
        of igir.
        '''
        from frit.core.dat.collection import DatabaseCollection
        from frit.core.dat.match import MatchSubject

        selected = entry_filter(filters)
        filtered: set[Path] = set()

        cfg = state.snapshot.config
        custom = any(value is not None for value in (dat_data, dat_filename, dat_path))
        if db_ids and custom:
            raise ToolError('Specify a DAT submission or db_ids')
        include_missing = min_match.upper() == 'MISSING'
        kind = MatchKind.__members__.get(min_match.upper())
        if kind is None and not include_missing:
            raise ToolError(f'{min_match} is not a recognized match kind')
        minimum = MatchKind.NAME if include_missing or kind is None else kind
        found: set[tuple[int, int]] = set()

        def describe(rom: ROM) -> dict[str, Any]:
            result = collection.match_subject_filtered(MatchSubject(rom), minimum=minimum)
            matches = result.matches
            if not matches and result.filtered:
                filtered.add(rom.path)
            strongest = [match for match in matches if match.kind == matches[0].kind]
            if include_missing:
                found.update((id(match.database), match.index) for match in strongest)
            return {'matches': [match.serializable_info for match in strongest]} if strongest else {}

        rejected = 0

        def missing() -> list[dict[str, Any]]:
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
                    skip_container_formats=container_exclusions(None), mem_entries=cfg.cache.dat.mem_entries,
                    disk_cache=None if dat_data is not None else dat_disk_cache(),
                )
            collection = collection.with_filter(selected)
            report = scan_report(
                directory, describe, report_format, output_path, additional_rows=missing if include_missing or selected else None,
                filtered=filtered,
            )
            report['result']['filtered_entries'] = rejected
            dat_errors = [error.serializable_info for error in collection.errors]
            report['result']['dat_errors'] = (
                _worker.sanitize_paths(dat_errors, path, dat_filename)
                if dat_data is not None and dat_filename is not None and path is not None else dat_errors
            )
            return report

    def lr_report(
        directory: str, min_match: str = 'POSSIBLE_MATCH', report_format: Literal['json', 'yaml', 'csv'] = 'json',
        output_path: str | None = None, database_path: str | None = None, *, filters: LibretroFilters | None = None,
    ) -> dict[str, Any]:
        '''Scan a local directory and report libretro database matches as JSON, YAML, or CSV.

        JSON and YAML reports hold the rows under rows. ROMs without matches get a row with no matches.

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
        filtered: set[Path] = set()

        if database_path is None:
            collection = _database_collection('libretro')
        else:
            collection = load_database(
                local_db=local_path(database_path), skip_container_formats=container_exclusions(None),
                mem_entries=state.snapshot.config.cache.dat.mem_entries, disk_cache=dat_disk_cache(),
            )
        collection = collection.with_filter(selected)

        def describe(rom: ROM) -> dict[str, Any]:
            subject = MatchSubject(rom)
            result = collection.match_subject_filtered(subject)
            if not result.matches and result.filtered:
                filtered.add(rom.path)
            return {'libretro_id': subject.identifier('libretro_crc'),
                    'matches': [match.serializable_info for match in result.matches]}

        return scan_report(directory, describe, report_format, output_path, min_match=min_match, filtered=filtered)

    def ra_report(
        directory: str, min_match: str = 'POSSIBLE_MATCH',
        api_key: str | None = None, console: int | None = None,
        report_format: Literal['json', 'yaml', 'csv'] = 'json', output_path: str | None = None, *,
        filters: NameFilters | None = None,
    ) -> dict[str, Any]:
        '''Scan a local directory and report RetroAchievements matches as JSON, YAML, or CSV.

        JSON and YAML reports hold the rows under rows. ROMs without matches get a row with no matches.

        The cache, api_key, and console work as in ra_lookup.
        filters selects the games that ROMs are matched against by their titles, with filter_regex and
        filter_regex_exclude, the name filtering options of igir (https://igir.io/roms/filtering/), as keys. ROMs whose
        only matches are of the other games are counted in filtered. Regular expressions in filters use Python syntax
        (https://docs.python.org/3/library/re.html), not the JavaScript syntax of igir.
        '''
        from frit.core.dat.retroachievements.lookup import lookup

        selected = entry_filter(filters, NameFilters)
        filtered: set[Path] = set()

        plugin = cast('RetroAchievementsDatabasePlugin', _database('retroachievements'))
        cache = plugin.cache(api_key=api_key)

        def describe(rom: ROM) -> dict[str, Any]:
            matches = lookup(rom, cache=cache, consoles=plugin.config.consoles, console=console)
            kept = [match for match in matches if selected is None or selected(match.entry)]
            if matches and not kept:
                filtered.add(rom.path)
            return {'matches': [match.serializable_info for match in kept]}

        # The directory is server-local, so playlists in it are followed, as the CLI does.
        return scan_report(
            directory, describe, report_format, output_path, min_match=min_match, follow_playlists=True, filtered=filtered,
        )

    return {
        'rom_report': rom_report,
        'dat_report': dat_report,
        'lr_report': lr_report,
        'ra_report': ra_report,
    }


__all__ = ('tools',)
