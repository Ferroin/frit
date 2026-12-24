# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM information commands for frit CLI.'''

import logging

from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import rich_click as click

from frit.core.rom.hash import ALL_SELECTION, DEFAULT_HASHES, DEFAULT_SELECTION, HASH_SELECTORS, OPTIONAL_HASHES, parse_hash_selection
lazy from frit.core.rom.header.exceptions import BadHeader
lazy from frit.core.verify import Step, Verification, failed_rom_verification, verify_rom
lazy from frit.frontend._common.rom_cache import LoadSettings, close_rom_caches, open_rom_cache
lazy from frit.frontend._common.rom_info import rom_info
lazy from frit.frontend._common.scan import raw_fallback_exclusions

from .util import EXCLUDE_ROM_FORMATS, ROM_ID_TYPE, get_rom
from .._paths import ArchivePath
from ..container.util import EXCLUDE_CONTAINER_FORMATS
from ..patch.util import EXCLUDE_PATCH_FORMATS, PATCH_ID_TYPE
from ..util import ExitStatus, autopatch_option, emit_output, get_config, log_message, processing_status, progress_option, raw_fallback_option
lazy from .._verify import run_verification

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from typing import Final

    from frit.core.rom.base import ROM
    from frit.frontend._common.rom_cache import CachedROM

_LOGGER: Final = logging.getLogger(__name__)


def _parse_hashes(ctx: click.Context, param: click.Parameter, value: str | None) -> tuple[str, ...]:
    '''Return the names of the hashes selected by the `--hashes` option, or by the configuration if it is not given.'''
    configured = get_config().hashes

    if value is None:
        return configured

    try:
        return parse_hash_selection(value, configured)
    except ValueError as e:
        raise click.BadParameter(str(e)) from e


@click.command()
@click.option('--skip-hashes', is_flag=True, help='Skip hash computation and return an empty hashes mapping.')
@click.option(
    '--hashes', 'hashes', default=None, callback=_parse_hashes,
    metavar='[+|-]HASH[,...]',
    help=(
        f'Comma-separated list of the hashes to compute and report, from {", ".join(HASH_SELECTORS)}. '
        f'{", ".join(OPTIONAL_HASHES)} need optional packages; run `frit features` to see which hashes are available. '
        'Prefix a hash with + to add it to the hashes selected by the hashes configuration key, or with - to remove it, '
        f'use {DEFAULT_SELECTION!r} to select the default hashes ({", ".join(DEFAULT_HASHES)}), and use {ALL_SELECTION!r} to '
        'select all available hashes. Hashes that are not selected are left out, except that '
        'ra_hash and lr_crc are reported as Skipped. Defaults to the hashes configuration key.'
    ),
)
@click.option(
    '--format', 'fmt', default=None,
    type=ROM_ID_TYPE, metavar='FORMAT',
    help='Assume the ROM is the specified format instead of attempting to auto-detect.',
)
@click.option(
    '--patch', '-p', 'patch', default=(),
    multiple=True,
    type=ArchivePath(
        exists=True,
        file_okay=True,
        dir_okay=False,
        readable=True,
        allow_dash=False,
        path_type=Path,
    ),
    help='Specify patches to softpatch the ROM with. May be specified more than once.',
)
@click.option(
    '--patch-format', 'pfmt', default=None,
    type=PATCH_ID_TYPE, metavar='PATCH_FORMAT',
    help='Assume that any patches are in the specified format instead of attempting to auto-detect.',
)
@autopatch_option()
@raw_fallback_option()
@EXCLUDE_ROM_FORMATS
@EXCLUDE_PATCH_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@click.argument('ROMFILE', type=ArchivePath(
    exists=True,
    file_okay=True,
    dir_okay=True,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def info(
    ctx: click.Context,
    romfile: Path,
    patch: Sequence[Path] = (),
    fmt: str | None = None,
    pfmt: str | None = None,
    autopatch: bool = True,
    raw_fallback: bool = True,
    exclude_rom_formats: Sequence[str] = (),
    exclude_patch_formats: Sequence[str] = (),
    exclude_container_formats: Sequence[str] = (),
    skip_hashes: bool = False,
    hashes: Sequence[str] | None = None,
) -> None:
    '''Dump all information about a ROM.

       This command supports softpatching of ROM images. The output will
       reflect the values after the ROM is modified by any patches for the
       ROM that were either manually specified with the --patch option,
       or automatically detected.

       Automatic detection of patches uses frit's standard rules for
       finding patches. You can list what patches would be applied using
       the `patch auto list` command. Automatic softpatching can be
       disabled by specifying the `--no-autopatch` option.

       The --hashes option selects the hashes to compute for the ROM
       and its components. Its items are applied in order, starting
       from the hashes selected by the configuration, or from none if
       the first item is a hash without a prefix, so
       `--hashes crc32,sha1` selects only CRC32 and SHA1, while
       `--hashes -sha256` selects all configured hashes except SHA256.
       Container checksums are always reported. --skip-hashes takes
       precedence over --hashes.

       For a list of supported ROM formats, run `frit rom format list`.

       For a list of supported patch formats, run `frit patch format list`.'''
    config = get_config()
    cache = open_rom_cache(config.cache)
    if cache is not None:
        ctx.call_on_close(close_rom_caches)
    settings = LoadSettings(
        path=romfile, format=fmt, skip_formats=frozenset(exclude_rom_formats), skip_patch_formats=frozenset(exclude_patch_formats),
        skip_container_formats=frozenset(exclude_container_formats), patches=tuple(patch), patch_format=pfmt, autopatch=autopatch,
        patch_limits=config.limits.patch.to_patch_limits(), raw_fallback=raw_fallback,
    )
    skip_rom = raw_fallback_exclusions(exclude_rom_formats, raw_fallback)

    @contextmanager
    def load(cached: CachedROM, known: str | None) -> Iterator[ROM]:
        rom = get_rom(
            ctx, romfile, fmt if known is None else known, pfmt, patch, autopatch, skip_rom, exclude_patch_formats,
            exclude_container_formats, last_resort=raw_fallback, on_ambiguous=cached.indefinite,
        )
        with processing_status('Hashing ROM', quiet=skip_hashes):
            yield rom

    output = rom_info(cache, settings, load, hashes=None if skip_hashes else config.hashes if hashes is None else hashes)
    emit_output(output)


@click.command(name='hash')
@click.option(
    '--format', 'fmt', default=None,
    type=ROM_ID_TYPE, metavar='FORMAT',
    help='Assume the ROM is the specified format instead of attempting to auto-detect.',
)
@click.option(
    '--patch', '-p', 'patch', default=(),
    multiple=True,
    type=ArchivePath(
        exists=True,
        file_okay=True,
        dir_okay=False,
        readable=True,
        allow_dash=False,
        path_type=Path,
    ),
    help='Specify patches to softpatch the ROM with. May be specified more than once.',
)
@click.option(
    '--patch-format', 'pfmt', default=None,
    type=PATCH_ID_TYPE, metavar='PATCH_FORMAT',
    help='Assume that any patches are in the specified format instead of attempting to auto-detect.',
)
@autopatch_option()
@EXCLUDE_ROM_FORMATS
@EXCLUDE_PATCH_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@click.argument('ROMFILE', type=ArchivePath(
    exists=True,
    file_okay=True,
    dir_okay=True,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def rahash(
    ctx: click.Context,
    romfile: Path,
    patch: Sequence[Path] = (),
    fmt: str | None = None,
    pfmt: str | None = None,
    autopatch: bool = True,
    exclude_rom_formats: Sequence[str] = (),
    exclude_patch_formats: Sequence[str] = (),
    exclude_container_formats: Sequence[str] = (),
) -> None:
    '''Print the RetroAchievements hash of a ROM.

       In the human output format, the value is printed as a raw,
       unquoted string on a line by itself, so it is not interpreted as
       YAML. The shell output format also prints it unquoted, and other
       output formats print it as a quoted string.

       If the ROM format is not supported by RetroAchievements, exit with a non-zero exit status.

       This command supports softpatching of ROM images. The output will
       reflect the values after the ROM is modified by any patches for the
       ROM that were either manually specified with the --patch option,
       or automatically detected.

       Automatic detection of patches uses frit's standard rules for
       finding patches. You can list what patches would be applied using
       the `patch auto list` command. Automatic softpatching can be
       disabled by specifying the `--no-autopatch` option.

       For a list of supported ROM formats, run `frit rom format list`.

       For a list of supported patch formats, run `frit patch format list`.'''
    rom = get_rom(ctx, romfile, fmt, pfmt, patch, autopatch, exclude_rom_formats, exclude_patch_formats, exclude_container_formats)

    if rom.META.ra_hash.NAME == 'Not Supported':
        log_message(_LOGGER, logging.ERROR, f'{rom.META.name} ROMs are not supported by RetroAchievements')
        ctx.exit(ExitStatus.NOT_SUPPORTED)

    with processing_status('Hashing ROM'):
        output = rom.hashes['retroachievements_hash']

    # Playlists have no hash of their own when their first entry is missing or not supported.
    if not output:
        log_message(_LOGGER, logging.ERROR, f'No RetroAchievements hash could be computed for {romfile}')
        ctx.exit(ExitStatus.NOT_SUPPORTED)

    emit_output(output)


@click.command(name='crc')
@click.option(
    '--format', 'fmt', default=None,
    type=ROM_ID_TYPE, metavar='FORMAT',
    help='Assume the ROM is the specified format instead of attempting to auto-detect.',
)
@click.option(
    '--patch', '-p', 'patch', default=(),
    multiple=True,
    type=ArchivePath(
        exists=True,
        file_okay=True,
        dir_okay=False,
        readable=True,
        allow_dash=False,
        path_type=Path,
    ),
    help='Specify patches to softpatch the ROM with. May be specified more than once.',
)
@click.option(
    '--patch-format', 'pfmt', default=None,
    type=PATCH_ID_TYPE, metavar='PATCH_FORMAT',
    help='Assume that any patches are in the specified format instead of attempting to auto-detect.',
)
@autopatch_option()
@EXCLUDE_ROM_FORMATS
@EXCLUDE_PATCH_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@click.argument('ROMFILE', type=ArchivePath(
    exists=True,
    file_okay=True,
    dir_okay=True,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def lrid(
    ctx: click.Context,
    romfile: Path,
    patch: Sequence[Path] = (),
    fmt: str | None = None,
    pfmt: str | None = None,
    autopatch: bool = True,
    exclude_rom_formats: Sequence[str] = (),
    exclude_patch_formats: Sequence[str] = (),
    exclude_container_formats: Sequence[str] = (),
) -> None:
    '''Print the libretro ID of a ROM.

       In the human output format, the value is printed as a raw,
       unquoted string on a line by itself, so it is not interpreted as
       YAML. The shell output format also prints it unquoted, and other
       output formats print it as a quoted string.

       This command supports softpatching of ROM images. The output will
       reflect the values after the ROM is modified by any patches for the
       ROM that were either manually specified with the --patch option,
       or automatically detected.

       Automatic detection of patches uses frit's standard rules for
       finding patches. You can list what patches would be applied using
       the `patch auto list` command. Automatic softpatching can be
       disabled by specifying the `--no-autopatch` option.

       For a list of supported ROM formats, run `frit rom format list`.

       For a list of supported patch formats, run `frit patch format list`.'''
    rom = get_rom(ctx, romfile, fmt, pfmt, patch, autopatch, exclude_rom_formats, exclude_patch_formats, exclude_container_formats)
    with processing_status('Hashing ROM'):
        output = rom.hashes['libretro_crc']
    emit_output(output)


@click.command()
@click.option(
    '--format', 'fmt', default=None,
    type=ROM_ID_TYPE, metavar='FORMAT',
    help='Assume the ROM is the specified format instead of attempting to auto-detect.',
)
@click.option(
    '--patch', '-p', 'patch', default=(),
    multiple=True,
    type=ArchivePath(
        exists=True,
        file_okay=True,
        dir_okay=False,
        readable=True,
        allow_dash=False,
        path_type=Path,
    ),
    help='Specify patches to softpatch the ROM with. May be specified more than once.',
)
@click.option(
    '--patch-format', 'pfmt', default=None,
    type=PATCH_ID_TYPE, metavar='PATCH_FORMAT',
    help='Assume that any patches are in the specified format instead of attempting to auto-detect.',
)
@autopatch_option()
@EXCLUDE_ROM_FORMATS
@EXCLUDE_PATCH_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@click.argument('ROMFILE', type=ArchivePath(
    exists=True,
    file_okay=True,
    dir_okay=True,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@progress_option()
@click.pass_context
def verify(
    ctx: click.Context,
    romfile: Path,
    patch: Sequence[Path] = (),
    fmt: str | None = None,
    pfmt: str | None = None,
    autopatch: bool = True,
    exclude_rom_formats: Sequence[str] = (),
    exclude_patch_formats: Sequence[str] = (),
    exclude_container_formats: Sequence[str] = (),
) -> None:
    '''Verify container integrity and the checks defined by the ROM format after softpatching.'''
    def run(step: Step) -> Verification:
        with step('Reading ROM'):
            try:
                rom = get_rom(
                    ctx, romfile, fmt, pfmt, patch, autopatch, exclude_rom_formats, exclude_patch_formats, exclude_container_formats,
                    quiet=True, raise_header_errors=True,
                )
            except BadHeader as error:
                return failed_rom_verification(fmt, error)
        return verify_rom(rom, step)

    run_verification(ctx, fmt, run, ExitStatus.BAD_ROM)
