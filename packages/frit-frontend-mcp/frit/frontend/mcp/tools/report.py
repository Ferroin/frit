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
        follow_playlists: bool = False,
    ) -> dict[str, Any]:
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
            relative = path.relative_to(root).as_posix()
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
        ignored = sum(1 for outcome in counted if outcome is None)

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
        recursive: bool = True, strict: bool = False,
    ) -> dict[str, Any]:
        '''Scan a local directory for ROMs and match them against DATs or managed databases.

        JSON and YAML reports hold the rows under rows. ROMs without matches are counted as ignored.

        Supply DATs by path or Base64 data and filename, or use managed db_ids. With no source, use configured DATs.
        min_match accepts NAME, IDENTIFIER, PARTIAL, DERIVED, EXACT, or MISSING (include unmatched DAT entries).
        Return report text as JSON, YAML, or CSV, or write it to a new local output_path.
        '''
        from frit.core.dat.collection import DatabaseCollection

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
            matches = collection.match(rom, minimum=minimum)
            strongest = [match for match in matches if match.kind == matches[0].kind]
            if include_missing:
                found.update((id(match.database), match.index) for match in strongest)
            return {'matches': [match.serializable_info for match in strongest]} if strongest else {}

        def missing() -> list[dict[str, Any]]:
            return [
                {'path': '', 'kind': 'MISSING', 'database': database.name, 'entry': entry.name}
                for database in collection for index, entry in enumerate(database) if (id(database), index) not in found
            ]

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
            report = scan_report(directory, describe, report_format, output_path, additional_rows=missing if include_missing else None)
            dat_errors = [error.serializable_info for error in collection.errors]
            report['result']['dat_errors'] = (
                _worker.sanitize_paths(dat_errors, path, dat_filename)
                if dat_data is not None and dat_filename is not None and path is not None else dat_errors
            )
            return report

    def lr_report(
        directory: str, min_match: str = 'POSSIBLE_MATCH', report_format: Literal['json', 'yaml', 'csv'] = 'json',
        output_path: str | None = None, database_path: str | None = None,
    ) -> dict[str, Any]:
        '''Scan a local directory and report libretro database matches as JSON, YAML, or CSV.

        JSON and YAML reports hold the rows under rows. ROMs without matches get a row with no matches.

        Optionally use a local database_path of RDB files in place of the managed libretro database.
        '''
        from frit.core.dat.libretro import load_database
        from frit.core.dat.match import MatchSubject

        if database_path is None:
            collection = _database_collection('libretro')
        else:
            collection = load_database(
                local_db=local_path(database_path), skip_container_formats=container_exclusions(None),
                mem_entries=state.snapshot.config.cache.dat.mem_entries, disk_cache=dat_disk_cache(),
            )

        def describe(rom: ROM) -> dict[str, Any]:
            subject = MatchSubject(rom)
            return {'libretro_id': subject.identifier('libretro_crc'),
                    'matches': [match.serializable_info for match in collection.match_subject(subject)]}

        return scan_report(directory, describe, report_format, output_path, min_match=min_match)

    def ra_report(
        directory: str, min_match: str = 'POSSIBLE_MATCH',
        api_key: str | None = None, console: int | None = None,
        report_format: Literal['json', 'yaml', 'csv'] = 'json', output_path: str | None = None,
    ) -> dict[str, Any]:
        '''Scan a local directory and report RetroAchievements matches as JSON, YAML, or CSV.

        JSON and YAML reports hold the rows under rows. ROMs without matches get a row with no matches.

        The cache, api_key, and console work as in ra_lookup.
        '''
        from frit.core.dat.retroachievements.lookup import lookup

        plugin = cast('RetroAchievementsDatabasePlugin', _database('retroachievements'))
        cache = plugin.cache(api_key=api_key)

        def describe(rom: ROM) -> dict[str, Any]:
            matches = lookup(rom, cache=cache, consoles=plugin.config.consoles, console=console)
            return {'matches': [match.serializable_info for match in matches]}

        # The directory is server-local, so playlists in it are followed, as the CLI does.
        return scan_report(directory, describe, report_format, output_path, min_match=min_match, follow_playlists=True)

    return {
        'rom_report': rom_report,
        'dat_report': dat_report,
        'lr_report': lr_report,
        'ra_report': ra_report,
    }


__all__ = ('tools',)
