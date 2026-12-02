# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tools looking ROMs up in the libretro and RetroAchievements databases.'''

from typing import TYPE_CHECKING, Any, cast

lazy from ._context import _database, _database_collection
lazy from .. import _worker

if TYPE_CHECKING:
    from frit.core.dat.databases.retroachievements import RetroAchievementsDatabasePlugin

    from ._context import ToolContext, ToolFunction


def tools(context: ToolContext, /) -> dict[str, ToolFunction]:
    '''Return the lookup tools, using the state and helpers of `context`.'''
    state = context.state
    submitted_file = context.inputs.file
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
    ) -> dict[str, Any]:
        '''Look up submitted ROM bytes in the libretro database.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        The libretro database must have been fetched with db_update, or be kept by RetroArch on the server; it is
        parsed first if it changed. Automatic patch discovery is disabled, as for rom_info.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file.
        '''
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)
        collection = _database_collection('libretro')

        with submitted_file(data, filename, file_path, files) as (path, name):
            return _worker.database_match(state.roms, path, name, options, collection, 'libretro database')

    def ra_lookup(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        source: str | None = None,
        api_key: str | None = None,
        console: int | None = None,
        *,
        file_path: str | None = None,
        files: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        '''Look up submitted ROM bytes in RetroAchievements.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        source accepts local or remote, defaulting to local when the
        database fetched with db_update contains console snapshots, otherwise remote.
        console restricts lookup to one RetroAchievements console ID.
        api_key overrides the api_key option of the retroachievements database plugin for remote access.
        The tool returns an error if neither a local snapshot nor a web API key is available.
        For M3U, submit the media named by the first entry.
        Automatic patch discovery is disabled, as for rom_info.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file.
        '''
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)
        plugin = cast('RetroAchievementsDatabasePlugin', _database('retroachievements'))
        key = plugin.config.api_key if api_key is None else api_key

        with submitted_file(data, filename, file_path, files) as (path, name), plugin.snapshot_sources() as local_db:
            return _worker.ra_lookup(state.roms, path, name, options, local_db, source, key, console, plugin.source_url)

    return {
        'lr_lookup': lr_lookup,
        'ra_lookup': ra_lookup,
    }


__all__ = ('tools',)
