# Copyright (c) 2025-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM conversion commands for frit CLI.'''

import logging

from pathlib import Path
from typing import TYPE_CHECKING

import rich_click as click

lazy from frit.core.plugin import conversion_defaults
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.types.exceptions import FRITException
lazy from frit.core.types.format import CompoundFormat
lazy from frit.frontend._common.selection import rom_name

from .util import EXCLUDE_ROM_FORMATS, ROM_ID_TYPE, get_rom
from .._paths import ArchivePath, output_stem
from ..container.util import EXCLUDE_CONTAINER_FORMATS
from ..patch.util import EXCLUDE_PATCH_FORMATS, PATCH_ID_TYPE
from ..util import ExitStatus, autopatch_option, parse_flags, processing_status

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Any, Final

    from frit.core.rom.convert import ConversionOptionValue

_LOGGER: Final = logging.getLogger(__name__)


def _conversion_options(fmt: Any, values: tuple[str, ...]) -> dict[str, ConversionOptionValue]:
    '''Parse the conversion options given for a format, and check them along with the configured ones.'''
    if not values:
        return {}

    name = fmt.META.id
    converter = None if isinstance(fmt, CompoundFormat) else fmt.META.converter

    if converter is None:
        raise click.BadParameter(f'Conversion to {name} is not supported', param_hint='--flags')

    options = parse_flags(converter.options, values, f'conversion to {name}')

    try:
        converter.check_options({**conversion_defaults(fmt, None, options), **options})
    except (TypeError, ValueError) as error:
        raise click.BadParameter(str(error), param_hint='--flags') from error

    return options


@click.command()
@click.option(
    '--input-format', 'ifmt', default=None,
    type=ROM_ID_TYPE, metavar='INPUTFORMAT',
    help='Assume the source ROM is the specified format instead of attempting to auto-detect.',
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
    type=PATCH_ID_TYPE,
    help='Assume that any patches are in the specified format instead of attempting to auto-detect.',
)
@click.option(
    '--flags', '--flag', 'flags', multiple=True, metavar='NAME[=VALUE]',
    help='Set a conversion option of the output format. Lists are separated by commas. May be given multiple times. '
         'Run `frit rom format info OUTPUTFORMAT` to list supported options.',
)
@autopatch_option()
@EXCLUDE_ROM_FORMATS
@EXCLUDE_PATCH_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@click.argument('INPUTFILE', type=ArchivePath(
    exists=True,
    file_okay=True,
    dir_okay=True,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.argument('OUTPUTFORMAT', metavar='OUTPUTFORMAT', type=ROM_ID_TYPE)
@click.argument('OUTPUTFILE', type=click.Path(
    exists=False,
    file_okay=True,
    dir_okay=True,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def convert(
    ctx: click.Context,
    inputfile: Path,
    outputformat: str,
    outputfile: Path,
    patch: Sequence[Path] = (),
    ifmt: str | None = None,
    pfmt: str | None = None,
    flags: tuple[str, ...] = (),
    autopatch: bool = True,
    exclude_rom_formats: Sequence[str] = (),
    exclude_patch_formats: Sequence[str] = (),
    exclude_container_formats: Sequence[str] = (),
) -> None:
    '''Convert a ROM file from one format to another.

       On success, this command prints nothing to standard output.

       Converts INPUTFILE to the format specified by OUTPUTFORMAT, and writes
       the result to OUTPUTFILE. If OUTPUTFILE is an existing directory, the
       result is written inside it, named after INPUTFILE with the preferred
       extension of the output format.

       This command supports softpatching of ROM images. The output will
       reflect the values after the ROM is modified by any patches for the
       ROM that were either manually specified with the --patch option,
       or automatically detected.

       Automatic detection of patches uses frit's standard rules for
       finding patches. You can list what patches would be applied using
       the `patch auto list` command. Automatic softpatching can be
       disabled by specifying the `--no-autopatch` option.

       For a list of supported ROM formats, run `frit rom format list`.

       For a list of supported patch formats, run `frit patch format list`.

       For information about what formats can be converted to a given
       output format, and what options can be set with --flag, see the
       output of `frit rom format info` for the output format. Options
       that are not given use the values in the configuration of the
       plugin that provides the format, if there are any.'''
    R = FORMAT_REGISTRY[outputformat]
    options = _conversion_options(R, flags)
    rom = get_rom(ctx, inputfile, ifmt, pfmt, patch, autopatch, exclude_rom_formats, exclude_patch_formats, exclude_container_formats)

    if isinstance(R, CompoundFormat) or R.META.converter is None or rom.META.id not in R.META.converter.formats:
        _LOGGER.error(f'Conversion from {rom.META.id} to {outputformat} is not supported')
        ctx.exit(ExitStatus.INVALID_FORMAT)

    if outputfile.is_dir():
        outputfile /= output_stem(rom_name(rom), rom.primary_path) + FORMAT_REGISTRY.output_extension(R)

    try:
        with processing_status('Generating ROM'):
            R.convert(rom, outputfile, options)
    except OSError as exc:
        _LOGGER.error(str(exc))
        ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)
    except (FRITException, ValueError) as exc:
        _LOGGER.error(str(exc))
        ctx.exit(ExitStatus.BAD_ROM)
