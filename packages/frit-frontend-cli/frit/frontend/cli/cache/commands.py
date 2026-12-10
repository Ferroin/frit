# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Commands for inspecting and cleaning the caches kept by frit.'''

import logging

from typing import TYPE_CHECKING
lazy import sqlite3

import rich_click as click

lazy from frit.core.rom.infocache import ROMInfoCache

from ..dat.util import dat_disk_cache
from ..util import ExitStatus, emit_output, get_config, log_message

if TYPE_CHECKING:
    from typing import Final

_LOGGER: Final = logging.getLogger(__name__)


@click.command()
@click.pass_context
def stat(ctx: click.Context) -> None:
    '''Report the number of entries in each cache and the total apparent size of its files.

       The DAT and ROM info caches are reported as `dat` and `rom-info`.'''
    cache = dat_disk_cache()

    try:
        stats = cache.stat()
    except OSError as exc:
        log_message(_LOGGER, logging.ERROR, f'Failed to read the DAT cache in {cache.directory}: {exc}')
        ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)

    config = get_config().cache
    try:
        count, size = ROMInfoCache(config.rom_info_path, max_entries=config.rom_info.disk_entries).stat()
    except (OSError, sqlite3.Error) as exc:
        log_message(_LOGGER, logging.ERROR, f'Failed to read the ROM info cache in {config.rom_info_path}: {exc}')
        ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)

    output = {
        'dat': {'path': str(cache.directory), 'entries': stats.entries, 'size': stats.size},
        'rom-info': {'path': str(config.rom_info_path.parent), 'entries': count, 'size': size},
    }
    emit_output(output)


@click.command()
@click.pass_context
def prune(ctx: click.Context) -> None:
    '''Remove outdated and excess entries from the caches.

       Entries for DAT files that no longer exist are removed first, then
       entries that are missing any of their files, and then the least
       recently used entries until no more than `cache.dat.disk-entries`
       remain. ROM info entries for missing sources are removed first,
       then invalid entries. If the cache was over its limit, enough
       least recently used entries are removed to meet the limit and
       remove at least 1% of its configured capacity, rounded down with
       a minimum of one entry. The ROM info database is compacted. The total number of entries removed and bytes freed
       across the caches are reported.'''
    cache = dat_disk_cache()

    try:
        result = cache.prune()
    except OSError as exc:
        log_message(_LOGGER, logging.ERROR, f'Failed to prune the DAT cache in {cache.directory}: {exc}')
        ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)

    config = get_config().cache
    try:
        roms = ROMInfoCache(config.rom_info_path, max_entries=config.rom_info.disk_entries).prune()
    except (OSError, sqlite3.Error) as exc:
        log_message(_LOGGER, logging.ERROR, f'Failed to prune the ROM info cache in {config.rom_info_path}: {exc}')
        ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)

    output = {'removed': result.removed + roms.removed, 'freed': result.freed + roms.freed}
    emit_output(output)
