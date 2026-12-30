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
lazy from frit.frontend._common.rom_info import rom_info

from .util import EXCLUDE_ROM_FORMATS, ROM_ID_TYPE, get_rom, open_rom, rom_loader
from .._paths import ArchivePath
from ..container.util import EXCLUDE_CONTAINER_FORMATS
from ..patch.util import EXCLUDE_PATCH_FORMATS, PATCH_ID_TYPE
from ..util import (
    ExitStatus,
    OutputFormat,
    autopatch_option,
    emit_output,
    get_config,
    get_output_format,
    processing_status,
    progress_option,
    raw_fallback_option,
)
lazy from .._verify import run_verification

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from typing import Final

    from frit.core.rom.base import ROM
    from frit.core.types.info import SafeInfoProp
    from frit.frontend._common.rom_cache import CachedROM

_LOGGER: Final = logging.getLogger(__name__)
#: The key in the metadata of the Click context for whether the `--hashes` option asks for the derived libretro ID by name or with `all`.
_DERIVED_ID_REQUESTED: Final = f'{__name__}.derived_id_requested'


def _requests_derived_id(value: str) -> bool:
    '''Return whether the items of a hash selection, applied in order, end up asking for the derived libretro ID.

       Selecting it as one of the default hashes does not count.'''
    requested = False

    for item in value.split(','):
        match item.strip().lower():
            case 'libretro_derived_id' | '+libretro_derived_id' | 'all':
                requested = True
            case 'default' | '-libretro_derived_id':
                requested = False

    return requested


def _omit_same_derived_id(value: SafeInfoProp) -> SafeInfoProp:
    '''Return information about a ROM without the derived libretro IDs that are the same as the libretro ID reported with them.'''
    if isinstance(value, list):
        return [_omit_same_derived_id(item) for item in value]

    if not isinstance(value, dict):
        return value

    ret = {key: _omit_same_derived_id(item) for key, item in value.items()}
    hashes = ret.get('hashes')

    if isinstance(hashes, dict) and hashes.get('libretro_derived_id') == hashes.get('libretro_crc'):
        hashes.pop('libretro_derived_id', None)

    return ret


def _parse_hashes(ctx: click.Context, param: click.Parameter, value: str | None) -> tuple[str, ...]:
    '''Return the names of the hashes selected by the `--hashes` option, or by the configuration if it is not given.'''
    configured = get_config().hashes

    if value is None:
        return configured

    ctx.meta[_DERIVED_ID_REQUESTED] = _requests_derived_id(value)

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
        'ra_hash, lr_crc, and libretro_derived_id are reported as Skipped. Defaults to the hashes configuration key.'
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

       The libretro_derived_id is the libretro ID that the data of the ROM
       would have in a format that RetroArch's database scanner recognizes.
       In the human output format, it is left out if it is the same as the
       libretro ID, unless --hashes selects it by name or with `all`.

       For a list of supported ROM formats, run `frit rom format list`.

       For a list of supported patch formats, run `frit patch format list`.'''
    cache, settings, load_rom = rom_loader(
        ctx, romfile, fmt, pfmt, patch, autopatch, exclude_rom_formats, exclude_patch_formats, exclude_container_formats,
        raw_fallback=raw_fallback,
    )

    @contextmanager
    def load(cached: CachedROM, known: str | None) -> Iterator[ROM]:
        with load_rom(cached, known) as rom, processing_status('Hashing ROM', quiet=skip_hashes):
            yield rom

    output = rom_info(cache, settings, load, hashes=None if skip_hashes else get_config().hashes if hashes is None else hashes)

    if get_output_format() is OutputFormat.HUMAN and not ctx.meta.get(_DERIVED_ID_REQUESTED, False):
        output = _omit_same_derived_id(output)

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
    with open_rom(
        ctx, romfile, fmt, pfmt, patch, autopatch, exclude_rom_formats, exclude_patch_formats, exclude_container_formats,
    ) as rom:
        if rom.META.ra_hash.NAME == 'Not Supported':
            _LOGGER.error(f'{rom.META.name} ROMs are not supported by RetroAchievements')
            ctx.exit(ExitStatus.NOT_SUPPORTED)

        with processing_status('Hashing ROM'):
            output = rom.hashes['retroachievements_hash']

    # Playlists have no hash of their own when their first entry is missing or not supported.
    if not output:
        _LOGGER.error(f'No RetroAchievements hash could be computed for {romfile}')
        ctx.exit(ExitStatus.NOT_SUPPORTED)

    emit_output(output)


@click.command(name='crc')
@click.option(
    '--derived', is_flag=True, default=False,
    help='Print the derived libretro ID, which identifies the game rather than the file.',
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
    derived: bool = False,
) -> None:
    '''Print the libretro ID of a ROM.

       This is the ID that RetroArch's database scanner records for the
       file. With --derived, it is the one the scanner would record for
       the same game in a format whose contents it reads, which is only
       different for some formats, such as compressed disc images.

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
    with open_rom(
        ctx, romfile, fmt, pfmt, patch, autopatch, exclude_rom_formats, exclude_patch_formats, exclude_container_formats,
    ) as rom, processing_status('Hashing ROM'):
        output = rom.hashes['libretro_derived_id' if derived else 'libretro_crc']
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
