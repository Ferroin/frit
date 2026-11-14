# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM information commands for frit CLI.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'frit.cli._group',
    'frit.cli.container.util',
    'frit.cli.patch.util',
    'frit.cli.rom.util',
    'frit.cli.util',
    'logging',
    'pathlib',
    'typing',
)

import logging

from pathlib import Path
from typing import TYPE_CHECKING

import click

from .util import EXCLUDE_ROM_FORMATS, ROM_ID_TYPE, get_rom
from .._group import Group
from ..container.util import EXCLUDE_CONTAINER_FORMATS
from ..patch.util import EXCLUDE_PATCH_FORMATS, PATCH_ID_TYPE
from ..util import ExitStatus, emit_output, log_message

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final

_LOGGER: Final = logging.getLogger(__name__)


@click.command()
@click.option(
    '--format', 'fmt', default=None,
    type=ROM_ID_TYPE, metavar='FORMAT',
    help='Assume the ROM is the specified format instead of attempting to auto-detect.',
)
@click.option(
    '--patch', '-p', 'patch', default=(),
    multiple=True,
    type=click.Path(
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
@click.option(
    '--autopatch/--no-autopatch', default=True,
    help='Automatically softpatch the ROM with discovered patches.',
)
@EXCLUDE_ROM_FORMATS
@EXCLUDE_PATCH_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@click.argument('ROMFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def dump(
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
    '''Dump all information about a ROM.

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
    emit_output(rom.serializable_info, rom.yaml)


@click.command()
@click.option(
    '--format', 'fmt', default=None,
    type=ROM_ID_TYPE, metavar='FORMAT',
    help='Assume the ROM is the specified format instead of attempting to auto-detect.',
)
@click.option(
    '--patch', '-p', 'patch', default=(),
    multiple=True,
    type=click.Path(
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
@click.option(
    '--autopatch/--no-autopatch', default=True,
    help='Automatically softpatch the ROM with discovered patches.',
)
@EXCLUDE_ROM_FORMATS
@EXCLUDE_PATCH_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@click.argument('ROMFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def crc(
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
    '''Print the CRC32 of a ROM.

       In the human output format, the value is printed as a raw,
       unquoted string on a line by itself, so it is not interpreted as
       YAML. Other output formats print it as a quoted string.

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
    emit_output(rom.hashes['crc32'], rom.hashes['crc32'])


@click.command()
@click.option(
    '--format', 'fmt', default=None,
    type=ROM_ID_TYPE, metavar='FORMAT',
    help='Assume the ROM is the specified format instead of attempting to auto-detect.',
)
@click.option(
    '--patch', '-p', 'patch', default=(),
    multiple=True,
    type=click.Path(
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
@click.option(
    '--autopatch/--no-autopatch', default=True,
    help='Automatically softpatch the ROM with discovered patches.',
)
@EXCLUDE_ROM_FORMATS
@EXCLUDE_PATCH_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@click.argument('ROMFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def md5(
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
    '''Print the MD5 hash of a ROM.

       In the human output format, the value is printed as a raw,
       unquoted string on a line by itself, so it is not interpreted as
       YAML. Other output formats print it as a quoted string.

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
    emit_output(rom.hashes['md5'], rom.hashes['md5'])


@click.command()
@click.option(
    '--format', 'fmt', default=None,
    type=ROM_ID_TYPE, metavar='FORMAT',
    help='Assume the ROM is the specified format instead of attempting to auto-detect.',
)
@click.option(
    '--patch', '-p', 'patch', default=(),
    multiple=True,
    type=click.Path(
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
@click.option(
    '--autopatch/--no-autopatch', default=True,
    help='Automatically softpatch the ROM with discovered patches.',
)
@EXCLUDE_ROM_FORMATS
@EXCLUDE_PATCH_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@click.argument('ROMFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def sha1(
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
    '''Print the SHA-1 of a ROM.

       In the human output format, the value is printed as a raw,
       unquoted string on a line by itself, so it is not interpreted as
       YAML. Other output formats print it as a quoted string.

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
    emit_output(rom.hashes['sha1'], rom.hashes['sha1'])


@click.command()
@click.option(
    '--format', 'fmt', default=None,
    type=ROM_ID_TYPE, metavar='FORMAT',
    help='Assume the ROM is the specified format instead of attempting to auto-detect.',
)
@click.option(
    '--patch', '-p', 'patch', default=(),
    multiple=True,
    type=click.Path(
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
@click.option(
    '--autopatch/--no-autopatch', default=True,
    help='Automatically softpatch the ROM with discovered patches.',
)
@EXCLUDE_ROM_FORMATS
@EXCLUDE_PATCH_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@click.argument('ROMFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def sha256(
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
    '''Print the SHA-256 of a ROM.

       In the human output format, the value is printed as a raw,
       unquoted string on a line by itself, so it is not interpreted as
       YAML. Other output formats print it as a quoted string.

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
    emit_output(rom.hashes['sha256'], rom.hashes['sha256'])


@click.command()
@click.option(
    '--format', 'fmt', default=None,
    type=ROM_ID_TYPE, metavar='FORMAT',
    help='Assume the ROM is the specified format instead of attempting to auto-detect.',
)
@click.option(
    '--patch', '-p', 'patch', default=(),
    multiple=True,
    type=click.Path(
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
@click.option(
    '--autopatch/--no-autopatch', default=True,
    help='Automatically softpatch the ROM with discovered patches.',
)
@EXCLUDE_ROM_FORMATS
@EXCLUDE_PATCH_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@click.argument('ROMFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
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
       YAML. Other output formats print it as a quoted string.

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

    emit_output(rom.hashes['retroachievements_hash'], rom.hashes['retroachievements_hash'])


@click.command()
@click.option(
    '--format', 'fmt', default=None,
    type=ROM_ID_TYPE, metavar='FORMAT',
    help='Assume the ROM is the specified format instead of attempting to auto-detect.',
)
@click.option(
    '--patch', '-p', 'patch', default=(),
    multiple=True,
    type=click.Path(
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
@click.option(
    '--autopatch/--no-autopatch', default=True,
    help='Automatically softpatch the ROM with discovered patches.',
)
@EXCLUDE_ROM_FORMATS
@EXCLUDE_PATCH_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@click.argument('ROMFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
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
       YAML. Other output formats print it as a quoted string.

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
    emit_output(rom.hashes['libretro_crc'], rom.hashes['libretro_crc'])


def cb(ctx: click.Context) -> None:
    pass


INFO: Final = Group(
    name='info',
    help='Commands for querying ROM information',
    callback=cb,
    commands=(
        dump,
        crc,
        md5,
        sha1,
        sha256,
        rahash,
        lrid,
    ),
)
