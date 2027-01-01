# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tools for DAT files, the managed databases and the DAT cache.'''

import contextlib

from dataclasses import replace
from typing import TYPE_CHECKING, Any, cast
lazy import os
lazy import sqlite3
lazy import stat

lazy from pathlib import Path
lazy from tempfile import TemporaryDirectory

lazy from frit.core.dat.diskcache import delete_old_cache
lazy from frit.core.dat.match import MatchKind
lazy from frit.core.dat.registry import DATABASE_REGISTRY
lazy from frit.core.file.container import REGISTRY as CONTAINER_REGISTRY
lazy from frit.core.file.node import Archive
lazy from frit.core.types.exceptions import FRITException
lazy from frit.frontend._common.match_hashes import select_match_hashes
lazy from frit.frontend._common.rom_cache import prune_rom_cache, rom_cache_stats
lazy from mcp.server.mcpserver.exceptions import ToolError

lazy from ._context import _database, _database_collections, _for_databases
lazy from ._filter import DatFilters, entry_filter
lazy from .. import _worker
lazy from .._io import excluded

if TYPE_CHECKING:

    from frit.core.dat.base import ROMDatabase

    from ._context import ToolContext, ToolFunction


def tools(context: ToolContext, /) -> dict[str, ToolFunction]:
    '''Return the dat tools, using the state and helpers of `context`.'''
    state = context.state
    submitted_file = context.inputs.file
    submitted_source = context.inputs.source
    local_path = context.inputs.local_path
    container_exclusions = context.inputs.container_exclusions
    output_file = context.outputs.file
    file_result = context.outputs.file_result
    rom_options = context.rom_options
    dat_disk_cache = context.dat_disk_cache
    container_writer = context.container_writer

    def dat_format_list(aliases: bool = False) -> dict[str, Any]:
        '''List supported DAT formats.

        Set aliases to True to also include format ID aliases.
        '''
        formats = set(DATABASE_REGISTRY.keys())
        if aliases:
            formats |= set(DATABASE_REGISTRY.aliases.keys())
        return {'result': sorted(formats)}

    def dat_format_info(format_id: str) -> dict[str, Any]:
        '''Print information about the specified DAT format ID.'''
        format_id = _worker.format_id(DATABASE_REGISTRY, format_id)
        if format_id not in DATABASE_REGISTRY:
            raise ToolError(f'{format_id} is not a recognized DAT format ID')
        fmt = DATABASE_REGISTRY[format_id]
        return {'result': replace(fmt.META, preferred_extension=DATABASE_REGISTRY.preferred_extension(fmt)).serializable_info}

    def dat_format_detect(
        data: str | None = None,
        filename: str | None = None,
        formats: list[str] | None = None,
        include_all: bool = False,
        ignore_extensions: bool = False,
        exclude_dat_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        *,
        file_path: str | None = None,
    ) -> dict[str, Any]:
        '''Run DAT format autodetection on submitted file data.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        '''
        with submitted_file(data, filename, file_path) as (path, name):
            snap = state.snapshot
            kwargs = {
                'skip_formats': excluded(DATABASE_REGISTRY, exclude_dat_formats, snap.default_exclude_dat),
                'skip_container_formats': excluded(CONTAINER_REGISTRY, exclude_container_formats, snap.default_exclude_container),
                'return_all': include_all,
                'ignore_extensions': ignore_extensions,
            }
            return _worker.detect(state.roms, 'dat', path, name, tuple(formats or ()), kwargs)

    def dat_info(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_dat_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        *,
        file_path: str | None = None,
    ) -> dict[str, Any]:
        '''Dump information about a DAT file from submitted file data.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        '''
        with submitted_file(data, filename, file_path) as (path, name):
            snap = state.snapshot
            skip_dat = excluded(DATABASE_REGISTRY, exclude_dat_formats, snap.default_exclude_dat)
            skip_container = excluded(CONTAINER_REGISTRY, exclude_container_formats, snap.default_exclude_container)
            return _worker.dat_info(state.roms, path, name, format, skip_dat, skip_container)

    def dat_match(
        data: str | None = None,
        filename: str | None = None,
        dat_data: str | None = None,
        dat_filename: str | None = None,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        dat_formats: list[str] | None = None,
        exclude_dat_formats: list[str] | None = None,
        min_match: str = 'DERIVED_IDENTIFIER',
        recursive: bool = True,
        strict: bool = False,
        db_ids: list[str] | None = None,
        *,
        file_path: str | None = None,
        files: dict[str, str] | None = None,
        dat_path: str | None = None,
        filters: DatFilters | None = None,
        match_hashes: list[str] | None = None,
        match_headered: bool = True,
        raw_fallback: bool | None = None,
    ) -> dict[str, Any]:
        '''Match a ROM from submitted file data against a submitted DAT file, managed databases, or the configured dats path.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        To match against custom DATs, provide dat_path on the server, a DAT file or a directory of DATs (searched
        recursively unless recursive is false), or both dat_data (Base64 of a DAT file or an archive of DATs) and
        dat_filename.
        To match against databases that FRIT manages, list their IDs from db_list in db_ids instead; they are parsed
        first if needed, and dat_formats, exclude_dat_formats, recursive, and strict do not apply.
        If all are omitted, the configured `dats` path is used instead, and the DAT files under it are cached on disk.
        raw_fallback enables the raw format for unrecognized files. If omitted, use the raw-fallback configuration key.
        min_match is the weakest kind of match to return: NAME, DERIVED_IDENTIFIER (the libretro ID that the data of the
        ROM would have in a format that RetroArch recognizes), IDENTIFIER, PARTIAL, DERIVED, or EXACT.
        When several DAT entries match the ROM, the order of the entries in matches is not guaranteed.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file.
        Set match_headered to false to skip matching header-stripped data.
        match_hashes selects the hashes that files are matched by, from the hashes that FDAT records: crc32, md5, sha1,
        sha256, sha512, sha3_224, sha3_256, sha3_384, sha3_512, blake2b, blake2b_256, blake2s, blake3, xxh3_64, and
        xxh3_128. Its items are applied as for hashes in rom_info, starting from sha256, sha1, md5, and crc32, which are
        also used if it is omitted. Every selected hash that a DAT records for a file must be equal. warnings in the
        result names the DATs that record none of the selected hashes.
        Each match lists required files that the ROM lacks or has with other data in missing, and sheets such as CUE that
        could not be checked in unverified: those a disc image cannot reproduce, or whose data the DAT does not record.
        A trimmed ROM of a format with known cartridge sizes matches as DERIVED if the DAT has a strong hash, such as
        SHA-1, of the full dump. The view of such a match gives the size of the data that is present as stored_size, that
        of the full dump as full_size, and the value of the byte that pads it as padding_byte.
        filters selects the DAT entries to match against, with the ROM filtering options of igir
        (https://igir.io/roms/filtering/) as keys. Matches of the other entries are counted in filtered. Regular
        expressions in filters use Python syntax (https://docs.python.org/3/library/re.html), not the JavaScript syntax
        of igir.
        '''
        selected = entry_filter(filters)

        try:
            hashes = select_match_hashes(match_hashes)
        except ValueError as e:
            raise ToolError(str(e)) from e

        if (dat_data is None) != (dat_filename is None):
            raise ToolError('Both dat_data and dat_filename must be specified when providing a custom DAT file')

        if dat_path is not None and (dat_data is not None or dat_filename is not None):
            raise ToolError('dat_path cannot be given together with dat_data or dat_filename')

        if db_ids and (dat_data is not None or dat_path is not None):
            raise ToolError('db_ids cannot be given together with dat_data and dat_filename or with dat_path')

        normalized_min = min_match.upper()
        if normalized_min not in MatchKind.__members__:
            raise ToolError(f'{min_match} is not a recognized match kind')

        snap = state.snapshot
        use_raw = snap.config.raw_fallback if raw_fallback is None else raw_fallback

        if db_ids:
            from frit.core.dat.collection import DatabaseCollection

            sources = _database_collections(db_ids)
            collection = DatabaseCollection(database for source in sources for database in source)
            db_options = rom_options(format, exclude_rom_formats, exclude_container_formats)

            with submitted_source(data, filename, file_path, files) as (path, name):
                return _worker.database_match(
                    state.roms, path, name, db_options, collection, 'managed databases', normalized_min, selected, hashes,
                    match_headered=match_headered, raw_fallback=use_raw, cache=snap.config.cache if file_path is not None else None,
                )

        cfg = snap.config
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)
        scan = {
            'recursive': recursive,
            'formats': _worker.format_ids(DATABASE_REGISTRY, dat_formats),
            'skip_formats': excluded(DATABASE_REGISTRY, exclude_dat_formats, snap.default_exclude_dat),
            'skip_container_formats': options[2],
            'strict': strict,
            'mem_entries': cfg.cache.dat.mem_entries,
        }

        with contextlib.ExitStack() as stack:
            disk_cache: tuple[Path, int] | None = None

            if dat_data is not None or dat_path is not None:
                dat_file, dat_label = stack.enter_context(submitted_source(dat_data, dat_filename, dat_path, prefix='dat_'))
                dat_filename = dat_label if dat_data is not None else None
            else:
                if cfg.dats is None:
                    raise ToolError('No DAT file specified and no default `dats` path configured')
                # Without local files, clients are not shown where the configured DATs are on the server.
                where = f' {cfg.dats}' if snap.local_files else ''
                if not cfg.dats.exists():
                    raise ToolError(f'Configured DAT path{where} does not exist')
                if not os.access(cfg.dats, os.R_OK):
                    raise ToolError(f'Configured DAT path{where} is not readable')
                dat_file = cfg.dats
                dat_label = str(cfg.dats) if snap.local_files else 'the configured DAT path'
                disk_cache = (cfg.cache.dat_path, cfg.cache.dat.disk_entries)
                # The configured DATs are loaded from the cache once they are cached in the background.
                state.wait_for_dats()

            path, name = stack.enter_context(submitted_source(data, filename, file_path, files))
            return _worker.dat_match(
                state.roms, path, name, options, dat_file, dat_label, dat_filename, scan, disk_cache, normalized_min, hashes,
                match_headered=match_headered, hide_root=dat_filename is None and not snap.local_files, entry_filter=selected, raw_fallback=use_raw,
                rom_cache=cfg.cache if file_path is not None else None,
            )

    def dat_cache(
        data: str | None = None, filename: str | None = None, file_path: str | None = None, *,
        formats: list[str] | None = None, exclude_dat_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None, recursive: bool = True, strict: bool = False, force: bool = False,
    ) -> dict[str, Any]:
        '''Populate the DAT disk cache from a local file or directory, or Base64 data and filename.

        With no source, use the configured DAT path. Returns counts and parse errors.
        '''
        from frit.core.dat.collection import populate_cache
        from frit.core.dat.registry import DATABASE_REGISTRY

        cfg = state.snapshot.config
        with contextlib.ExitStack() as stack:
            if all(value is None for value in (data, filename, file_path)):
                if cfg.dats is None:
                    raise ToolError('No default DAT path configured')
                path = cfg.dats
                name = str(path)
            else:
                path, name = stack.enter_context(submitted_source(data, filename, file_path))
            result = populate_cache(
                path, dat_disk_cache(), formats=_worker.format_ids(DATABASE_REGISTRY, formats),
                skip_formats=excluded(DATABASE_REGISTRY, exclude_dat_formats, cfg.exclude_formats.dat),
                skip_container_formats=container_exclusions(exclude_container_formats), recursive=recursive,
                strict=strict, force=force, mem_entries=cfg.cache.dat.mem_entries,
            )
            return {'result': {
                'added': result.added, 'updated': result.updated, 'evicted': result.evicted, 'broken': result.broken, 'missing': result.missing,
                'errors': [{'file': str(error.path) if data is None else name, 'error': str(error.error)} for error in result.errors],
            }}

    def db_list() -> dict[str, Any]:
        '''List the databases that FRIT manages, keyed by database ID.

        Each database has its description, the DAT format of its files, its homepage, whether it can be queried
        remotely, whether its files can be exported (exportable), whether it can be downloaded (fetchable; databases
        that cannot are only read from a local copy found on the server), and whether a local copy is fetched
        (downloaded, or found on the server), populated (parsed for matching), and needs_update (fetched files changed
        since they were parsed, or were parsed by an older version of FRIT that recorded less about them). Pass one or
        more database IDs to db_update to fetch and parse them.
        '''
        from frit.core.dat.plugin import database_plugins

        return {'result': {db_id: plugin.status() for db_id, plugin in sorted(database_plugins().items())}}

    def db_update(db_id: str | list[str], force: bool = False, match: list[str] | None = None) -> dict[str, Any]:
        '''Fetch a database listed by db_list and parse it for matching, in one step.

        db_id may be a list of database IDs, which are updated in parallel, with match applied to each of them; the
        results are then keyed by database ID, with an error message for each database that failed.

        Files that are up to date are not downloaded again where the database supports it, and the files are only
        parsed again if they changed, or if an older version of FRIT that recorded less about them parsed them, unless
        force is True. Databases that are not fetchable are only parsed from the local copy found on the server.

        match replaces the configured selection of the database for this update, as the --match option of
        `frit db update` does, and what its values match depends on the database. For fbneo, lost_level_archive,
        nointro, and tosec, give one shell glob matched against DAT filenames, such as ["Nintendo - Game Boy*.dat"].
        For libretro, give one case-sensitive shell glob matched against archive member basenames, such as ["Nintendo*.rdb"].
        For redump, give Redump system codes, such as ["PSX", "PS2"], to download only those systems, and at most one
        shell glob matched against DAT filenames; values containing *, ?, or [ are globs. For mame, give one MAME glob
        matched against short machine names, such as ["pacman*"]. For retroachievements, give the IDs of the consoles whose
        games are fetched, each value a comma-separated list of IDs or inclusive X-Y ranges, such as ["4,10-12"]. Other
        databases reject match. Other update options, such as those of nointro and lost_level_archive, are set through
        the options of the database plugins in the configuration. The DAT-o-MATIC terms for nointro cannot be accepted
        here; run frit db update nointro interactively first. Fetching can take a long time, especially for
        retroachievements, which requires the api_key option of its plugin. Returns the database ID, whether the parsed
        data was updated, how many databases it holds, whether the update is incomplete, and the files that could not be
        parsed.
        '''
        return _for_databases(db_id, lambda each: update_one(each, force, match))

    def update_one(db_id: str, force: bool, match: list[str] | None) -> dict[str, Any]:
        from frit.core.dat.databases.retroachievements import RetroAchievementsDatabasePlugin, RetroAchievementsFetchOptions
        from frit.core.dat.plugin import FetchOptions

        plugin = _database(db_id)

        try:
            options = FetchOptions(force=force, connection_retries=3)
            if match:
                selection = type(plugin).match_options(match)
                if isinstance(plugin, RetroAchievementsDatabasePlugin):
                    consoles = cast('tuple[int, ...]', selection['consoles'])
                    options = RetroAchievementsFetchOptions(
                        force=force, connection_retries=3, console_ranges=tuple(range(console, console + 1) for console in consoles),
                    )
                else:
                    plugin = type(plugin)(replace(plugin.config, **selection))

            if plugin.DB_INFO.fetchable:
                plugin.fetch(options=options)
            result = plugin.finish_update(None, options) if isinstance(plugin, RetroAchievementsDatabasePlugin) else plugin.populate(force=force)
        except (FRITException, OSError, ValueError) as error:
            raise ToolError(f'Updating the {db_id} database failed: {error}') from error

        return {'result': {
            'database': db_id,
            'updated': result.updated,
            'databases': result.databases,
            'incomplete': result.incomplete,
            'errors': [{'file': error.path.name, 'error': str(error.error)} for error in result.errors],
        }}

    def db_clean(db_id: str | list[str], parsed: bool = False) -> dict[str, Any]:
        '''Remove downloaded DATs for a managed database. Set parsed to also remove its parsed data.

        db_id may be a list of database IDs, which are cleaned in parallel; the results are then keyed by database ID,
        with an error message for each database that failed.
        '''
        def clean_one(each: str) -> dict[str, Any]:
            _database(each).clean(parsed=parsed)
            return {'result': {'database': each, 'parsed': parsed}}

        return _for_databases(db_id, clean_one)

    def db_status(db_id: str | list[str]) -> dict[str, Any]:
        '''Report a managed database's status, paths, and on-disk sizes in bytes.

        Without local files, the server paths of the database are left out, and the paths of parse errors are relative
        to the fetched files.

        db_id may be a list of database IDs, which are reported on in parallel; the results are then keyed by database
        ID, with an error message for each database that failed.
        '''
        def status_one(each: str) -> dict[str, Any]:
            report = _database(each).status(paths=True)
            for key, size_key in (('fetch_path', 'dat_size'), ('parsed_path', 'parsed_size')):
                if isinstance(path := report.get(key), str):
                    total = 0
                    for entry in Path(path).rglob('*'):
                        try:
                            info = entry.stat(follow_symlinks=False)
                        except FileNotFoundError:
                            continue
                        if stat.S_ISREG(info.st_mode):
                            total += info.st_size
                    report[size_key] = total
            if not state.snapshot.local_files:
                fetch_path = report.pop('fetch_path', None)
                for key in ('parsed_path', 'sources'):
                    report.pop(key, None)
                if isinstance(fetch_path, str):
                    report = _worker.relative_paths(report, Path(fetch_path))
            return {'result': report}

        return _for_databases(db_id, status_one)

    def db_export(
        db_id: str | list[str], destination: str | None = None, archive_format: str | None = None,
        flags: dict[str, str | int | bool] | None = None,
    ) -> dict[str, Any]:
        '''Export a managed database's source DATs to a local directory or archive.

        Set archive_format to create an archive. Omit destination to return a Base64 archive, which requires
        archive_format and is limited by mcp.max-cat-size; destination requires local files to be enabled.
        db_id may be a list of database IDs, which are exported in parallel into the local directory destination, created
        if it does not exist, each named after its database; the results are then keyed by database ID, with an error
        message for each database that failed.

        flags sets format-specific options of the archive_format writer, as the --flags option of `frit db export` does.
        With destination, returns the database, the path written, and the number of files.
        '''
        if isinstance(db_id, str):
            return export_one(db_id, destination, archive_format, flags)

        if destination is None:
            raise ToolError('Specify destination to export a list of databases')

        path = local_path(destination)

        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise ToolError(f'Cannot create the directory {destination}: {error}') from error

        return _for_databases(db_id, lambda each: export_one(each, str(path), archive_format, flags))

    def export_one(
        db_id: str, destination: str | None, archive_format: str | None, flags: dict[str, str | int | bool] | None,
    ) -> dict[str, Any]:
        from frit.core.dat.plugin import copy_sources

        plugin = _database(db_id)
        if not plugin.DB_INFO.exportable:
            raise ToolError(f'{db_id} does not support exporting source files')
        path = None if destination is None else local_path(destination)
        if archive_format is None:
            if path is None or flags:
                raise ToolError('Specify destination for directory export or archive_format for archive export')
            if path.is_dir():
                path /= db_id
            return {'result': {'database': db_id, 'path': str(path), 'files': plugin.export(path)}}
        cls = container_writer(archive_format, flags)
        if not issubclass(cls, Archive):
            raise ToolError(f'{archive_format} is not an archive format')
        if path is not None and path.is_dir():
            destination = str(path / (db_id + CONTAINER_REGISTRY.output_extension(cls)))
        with plugin.export_sources() as sources, TemporaryDirectory(prefix='.frit-') as directory, output_file(destination) as output:
            source = Path(directory) / db_id
            count = copy_sources(sources, source, link=True)
            cls.create(source, output, flags or {})
            if destination is None:
                return file_result(output, None)
            return {'result': {'database': db_id, 'path': destination, 'files': count}}

    def dat_convert(
        output_format: str, data: str | None = None, filename: str | None = None, file_path: str | None = None, *,
        db_id: str | None = None, dat_name: str | None = None, format: str | None = None,
        exclude_dat_formats: list[str] | None = None, exclude_container_formats: list[str] | None = None,
        flags: dict[str, str | int | bool] | None = None, strict: bool = False, output_path: str | None = None,
        filters: DatFilters | None = None,
    ) -> dict[str, Any]:
        '''Convert a DAT file, or a database that FRIT manages, to a Logiqx XML (logiqx-xml), ClrMamePro
        (clrmamepro-txt), or FRIT FDAT (fdat) DAT file.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename. format
        selects the DAT format of the file instead of detecting it, and exclude_dat_formats and exclude_container_formats
        exclude formats from detection (by default those excluded in the configuration).
        Instead of a file, give the ID of a managed database from db_list as db_id; its DATs are written to the new
        server-local directory output_path, one file each named after the DAT, or with dat_name only the DAT with that
        name is converted, as a single file. DAT files internal to FRIT, and the retroachievements database, cannot be
        converted.
        flags sets the write flags of output_format, as listed by dat_format_info. Entries none of whose files has a size
        or a hash of its data are left out. Data the output format cannot hold where it was read from is listed in losses
        with what happened to it; set strict to fail instead. For conversions FRIT does not support, use SabreTools.
        Return the Base64 output as data, or write to a new server-local output_path and return its path and size; if
        output_path is an existing directory, the file is written inside it, named after the DAT. The result includes the
        format, name, entries, and losses of each DAT.
        filters selects the entries to write, with the ROM filtering options of igir (https://igir.io/roms/filtering/)
        as keys, and the number of entries left out is reported as filtered. Clones of a parent that is left out get the
        first of them as their new parent, and the merge attributes of their files that named files of the old parent
        are removed, which is listed in losses. Regular expressions in filters use Python syntax
        (https://docs.python.org/3/library/re.html), not the JavaScript syntax of igir.
        '''
        from frit.core.dat.write import (
            DATConversionError,
            DATWriteLossError,
            check_source_format,
            convert_collection,
            convert_database,
            output_extension,
            output_file as write_output_file,
            writable_format,
        )

        selected = entry_filter(filters)

        if db_id is None:
            if dat_name is not None:
                raise ToolError('dat_name requires db_id')
        elif any(value is not None for value in (data, filename, file_path, format, exclude_dat_formats, exclude_container_formats)):
            raise ToolError('db_id cannot be given together with a DAT file or the options to load one')

        try:
            cls = writable_format(_worker.format_id(DATABASE_REGISTRY, output_format))
            options = cls.check_flags(flags or {})

            with contextlib.ExitStack() as stack:
                dat: ROMDatabase

                if db_id is None:
                    snap = state.snapshot
                    path, name = stack.enter_context(submitted_file(data, filename, file_path))
                    dat = _worker.load_dat(
                        path, name, format,
                        excluded(DATABASE_REGISTRY, exclude_dat_formats, snap.default_exclude_dat),
                        excluded(CONTAINER_REGISTRY, exclude_container_formats, snap.default_exclude_container),
                    )
                    check_source_format(dat.META.id)
                else:
                    plugin = _database(db_id)
                    check_source_format(plugin.DB_INFO.dat_format)
                    databases = tuple(_database_collections([db_id])[0])

                    if dat_name is None:
                        if output_path is None:
                            raise ToolError('Specify output_path to convert every DAT of a managed database')
                        reports = convert_collection(
                            databases, cls, local_path(output_path), options, strict=strict, entry_filter=selected,
                        )
                        return {'result': [report.serializable_info for report in reports]}

                    match tuple(database for database in databases if database.name == dat_name):
                        case (dat,):
                            pass
                        case ():
                            raise ToolError(f'The {db_id} database has no DAT named {dat_name!r}')
                        case _:
                            raise ToolError(f'The {db_id} database has more than one DAT named {dat_name!r}')

                if output_path is not None:
                    output_path = str(write_output_file(local_path(output_path), dat.name, cls))

                output = stack.enter_context(output_file(output_path, 'output' + output_extension(cls)))
                report = convert_database(dat, cls, output, options, strict=strict, entry_filter=selected)
                info = cast('dict[str, Any]', report.serializable_info)
                info['path'] = output_path
                written = file_result(output, output_path)['result']
                return {'result': {**info, **(written if isinstance(written, dict) else {'data': written})}}
        except DATWriteLossError as error:
            losses = '; '.join(map(str, error.report.losses))
            raise ToolError(f'Converting {error.report.name} to {error.report.format} would lose data: {losses}') from error
        except (DATConversionError, ValueError) as error:
            raise ToolError(str(error)) from error

    def cache_stat() -> dict[str, Any]:
        '''Report the path, number of entries, and size in bytes of the DAT cache (dat), ROM cache (rom), and submission cache (submission).

        For rom, the numbers of entries with a detected format (selection), hashes (content), and metadata (metadata) are
        reported as well, with the size of its files (file-size) and its limit (max-size), which applies to size.
        The paths are left out without local files.
        '''
        cache = dat_disk_cache()
        try:
            stats = cache.stat()
        except OSError as error:
            raise ToolError(f'Failed to read the DAT cache: {error}') from error
        submissions = state.submissions
        entries, size = submissions.stat()
        config = state.snapshot.config.cache
        try:
            roms = rom_cache_stats(config)
        except (OSError, sqlite3.Error) as error:
            raise ToolError(f'Failed to read the ROM cache: {error}') from error
        result = {
            'dat': {'path': str(cache.directory), 'entries': stats.entries, 'size': stats.size},
            'rom': roms,
            'submission': {'path': str(submissions.directory), 'entries': entries, 'size': size},
        }
        if not state.snapshot.local_files:
            for each in result.values():
                del each['path']
        return {'result': result}

    def cache_prune(check: bool = False) -> dict[str, Any]:
        '''Remove stale and excess entries of the DAT, ROM, and submission caches.

        Return the total number removed and bytes freed, and those of each cache under dat, rom, and submission.
        Set check to True to also look for damage by reading every entry of the ROM cache, which can take a while.
        For rom, compacted is false if something else that uses the cache prevented making its file smaller. old-database
        is true if the ROM info cache of older versions was deleted, false if it is in use, and null if there is none.
        For dat, old-directory tells the same about the DAT cache of older versions.
        '''
        config = state.snapshot.config.cache
        try:
            result = dat_disk_cache().prune()
            deleted, old_freed = delete_old_cache(config.old_dat_path)
        except OSError as error:
            raise ToolError(f'Failed to prune the DAT cache: {error}') from error
        try:
            roms = prune_rom_cache(config, check=check)
        except (OSError, sqlite3.Error) as error:
            raise ToolError(f'Failed to prune the ROM cache: {error}') from error
        removed, freed = state.submissions.prune()
        return {'result': {
            'removed': result.removed + roms['removed'] + removed, 'freed': result.freed + old_freed + roms['freed'] + freed,
            'dat': {'removed': result.removed, 'freed': result.freed + old_freed, 'old-directory': deleted},
            'rom': roms,
            'submission': {'removed': removed, 'freed': freed},
        }}

    return {
        'db_list': db_list,
        'db_update': db_update,
        'db_clean': db_clean,
        'db_status': db_status,
        'db_export': db_export,
        'dat_cache': dat_cache,
        'cache_stat': cache_stat,
        'cache_prune': cache_prune,
        'dat_format_list': dat_format_list,
        'dat_format_info': dat_format_info,
        'dat_format_detect': dat_format_detect,
        'dat_info': dat_info,
        'dat_match': dat_match,
        'dat_convert': dat_convert,
    }


__all__ = ('tools',)
