# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tools looking ROMs up in the libretro and RetroAchievements databases.'''

from typing import TYPE_CHECKING, Any, cast

lazy from ._context import _database, _database_collection
lazy from ._filter import LibretroFilters, NameFilters, entry_filter
lazy from .. import _worker

if TYPE_CHECKING:
    from frit.core.dat.databases.retroachievements import RetroAchievementsDatabasePlugin

    from ._context import ToolContext, ToolFunction


def tools(context: ToolContext, /) -> dict[str, ToolFunction]:
    '''Return the lookup tools, using the state and helpers of `context`.'''
    state = context.state
    submitted_source = context.inputs.source
    rom_options = context.rom_options

    def lr_lookup(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        *,
        file_path: str | None = None,
        files: dict[str, str] | None = None,
        filters: LibretroFilters | None = None,
        match_headered: bool = True,
    ) -> dict[str, Any]:
        '''Look up submitted ROM bytes in the libretro database.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        The libretro database must have been fetched with db_update, or be kept by RetroArch on the server; it is
        parsed first if needed. Automatic patch discovery is disabled, as for rom_info.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file.
        Set match_headered to false to skip matching header-stripped data.
        A trimmed ROM of a format with known cartridge sizes also matches by its full dump. The view of such a match gives
        stored_size, full_size, and padding_byte.
        filters selects the database records to look the ROM up in, with the ROM filtering options of igir
        (https://igir.io/roms/filtering/) as keys, except those for MAME devices and categories, which libretro
        databases do not record. Matches of the other records are counted in filtered. Regular expressions in filters
        use Python syntax (https://docs.python.org/3/library/re.html), not the JavaScript syntax of igir.
        '''
        selected = entry_filter(filters, LibretroFilters)
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)
        collection = _database_collection('libretro')

        with submitted_source(data, filename, file_path, files) as (path, name):
            return _worker.database_match(
                state.roms, path, name, options, collection, 'libretro database', entry_filter=selected,
                match_headered=match_headered, cache=state.snapshot.config.cache if file_path is not None else None,
            )

    def ra_lookup(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        api_key: str | None = None,
        console: int | None = None,
        *,
        file_path: str | None = None,
        files: dict[str, str] | None = None,
        filters: NameFilters | None = None,
    ) -> dict[str, Any]:
        '''Look up submitted ROM bytes in RetroAchievements.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        The cache refreshes on demand using the configured Web API key or api_key.
        console restricts lookup to one RetroAchievements console ID.
        For M3U, submit the media named by the first entry, unless the M3U is given by file_path, whose entries are followed.
        Automatic patch discovery is disabled, as for rom_info.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file.
        filters selects the games to look the ROM up in by their titles, with filter_regex and filter_regex_exclude, the
        name filtering options of igir (https://igir.io/roms/filtering/), as keys. Matches of the other games are
        counted in filtered. Regular expressions in filters use Python syntax
        (https://docs.python.org/3/library/re.html), not the JavaScript syntax of igir.
        '''
        selected = entry_filter(filters, NameFilters)
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)
        plugin = cast('RetroAchievementsDatabasePlugin', _database('retroachievements'))

        with submitted_source(data, filename, file_path, files) as (path, name):
            return _worker.ra_lookup(
                state.roms, path, name, options, plugin.cache(api_key=api_key), console, plugin.config.consoles,
                # Only server-local playlists may open the files they name.
                follow_playlists=file_path is not None, entry_filter=selected,
                rom_cache=state.snapshot.config.cache if file_path is not None else None,
            )

    return {
        'lr_lookup': lr_lookup,
        'ra_lookup': ra_lookup,
    }


__all__ = ('tools',)
