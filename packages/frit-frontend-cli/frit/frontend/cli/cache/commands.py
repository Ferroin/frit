# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Commands for inspecting and cleaning the caches kept by frit.'''

import logging

from typing import TYPE_CHECKING
lazy import sqlite3

import rich_click as click

lazy from frit.core.dat.diskcache import delete_old_cache
lazy from frit.frontend._common.rom_cache import prune_rom_cache, rom_cache_stats

from ..dat.util import dat_disk_cache
from ..util import ExitStatus, emit_output, get_config, log_message

if TYPE_CHECKING:
    from typing import Final

_LOGGER: Final = logging.getLogger(__name__)


@click.command()
@click.pass_context
def stat(ctx: click.Context) -> None:
    '''Report the number of entries in each cache and the total apparent size of its files.

       The DAT and ROM caches are reported as `dat` and `rom`. For the ROM
       cache, the numbers of entries that hold a detected format
       (`selection`), hashes (`content`), and metadata (`metadata`) are
       reported as well, with the size of its files (`file-size`) and its
       limit (`max-size`), which applies to `size`.'''
    cache = dat_disk_cache()

    try:
        stats = cache.stat()
    except OSError as exc:
        log_message(_LOGGER, logging.ERROR, f'Failed to read the DAT cache in {cache.directory}: {exc}')
        ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)

    config = get_config().cache
    try:
        roms = rom_cache_stats(config)
    except (OSError, sqlite3.Error) as exc:
        log_message(_LOGGER, logging.ERROR, f'Failed to read the ROM cache in {config.rom_path}: {exc}')
        ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)

    output = {'dat': {'path': str(cache.directory), 'entries': stats.entries, 'size': stats.size}, 'rom': roms}
    emit_output(output)


@click.command()
@click.option('--check', is_flag=True, help='Also look for damage by reading every entry of the ROM cache, which can take a while.')
@click.pass_context
def prune(ctx: click.Context, check: bool = False) -> None:
    '''Remove outdated and excess entries from the caches.

       From the DAT cache, entries for DAT files that no longer exist are
       removed first, then entries that are missing any of their files,
       and then entries that were not used lately if there are more than
       `cache.dat.disk-entries`. The DAT cache of older versions of FRIT is
       deleted.

       From the ROM cache, entries for files that have changed or were
       deleted are removed, and then other entries until its size is below
       `cache.rom.max-size`. Entries for missing files are kept if their
       folder is missing or empty, as they may be on a drive that is not
       connected. The ROM cache is then compacted, unless something else is
       using it. The ROM info cache of older versions of FRIT is deleted.

       The number of entries removed and bytes freed are reported in total
       and for each cache. For the ROM cache, `compacted` tells whether it
       was compacted, and `old-database` whether the cache of older versions
       was deleted, which is not done while it is in use. It is null if
       there is none. `old-directory` tells the same for the DAT cache.'''
    cache = dat_disk_cache()
    config = get_config().cache

    try:
        result = cache.prune()
        deleted, freed = delete_old_cache(config.old_dat_path)
    except OSError as exc:
        log_message(_LOGGER, logging.ERROR, f'Failed to prune the DAT cache in {cache.directory}: {exc}')
        ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)

    dats = {'removed': result.removed, 'freed': result.freed + freed, 'old-directory': deleted}
    try:
        roms = prune_rom_cache(config, check=check)
    except (OSError, sqlite3.Error) as exc:
        log_message(_LOGGER, logging.ERROR, f'Failed to prune the ROM cache in {config.rom_path}: {exc}')
        ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)

    emit_output({
        'removed': result.removed + roms['removed'], 'freed': result.freed + freed + roms['freed'], 'dat': dats, 'rom': roms,
    })
