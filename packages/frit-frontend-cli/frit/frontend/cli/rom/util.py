# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Utility functions for ROM commands for frit CLI.'''

import logging

from typing import TYPE_CHECKING

import rich_click as click

from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.types.exceptions import FRITException
lazy from frit.core.types.format import FormatMatch

from ..format_id import FormatIDType
from ..util import ExitStatus, exclude_formats_option, get_config, log_message, processing_status
lazy from .._status import awaiting_input
lazy from ..patch.util import get_patch

_LOGGER: Final = logging.getLogger(__name__)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path
    from typing import Final

    from frit.core.rom.base import ROM

ROM_ID_TYPE: Final = FormatIDType(lambda: FORMAT_REGISTRY, 'ROM')

#: Decorator adding the `--exclude-rom-formats` option to a command.
EXCLUDE_ROM_FORMATS: Final = exclude_formats_option(
    lambda: FORMAT_REGISTRY, 'ROM', lambda config: config.exclude_formats.rom,
)


def get_rom(
    ctx: click.Context,
    path: Path,
    fmt: str | None = None,
    pfmt: str | None = None,
    patches: Sequence[Path] = (),
    autopatch: bool = True,
    skip_formats: Sequence[str] = (),
    skip_patch_formats: Sequence[str] = (),
    skip_container_formats: Sequence[str] = (),
    *,
    last_resort: bool = False,
    quiet: bool = False,
    raise_header_errors: bool = False,
    on_ambiguous: Callable[[], None] | None = None,
) -> ROM:
    '''Get a ROM instance for the given path.

       fmt should be a format ID for the format to try to use for the
       ROM. If fmt is None (the default) then format autodetection will
       be done. If autodetection returns exactly _one_ format, then that
       format will be used, otherwise the user will be prompted to choose
       from the detected formats. Formats listed in skip_formats are
       not checked during autodetection of the ROM format, and formats
       listed in skip_patch_formats are not checked during autodetection
       of the formats of the patches given in patches, and softpatch
       files in those formats are not used for autopatching. Container
       formats listed in skip_container_formats are never used when
       detecting or loading the ROM. Set `last_resort` to include the
       final fallback tier during autodetection.

       pfmt is the format ID of the patches given in patches, which are
       detected if it is None. autopatch enables applying softpatch files
       found next to the ROM. quiet suppresses the status messages shown
       while the ROM is read and detected. If raise_header_errors is True, a
       BadHeader error from loading the ROM is raised instead of exiting.

       on_ambiguous is called before prompting for an ambiguous format.

       If autodetection fails or the ROM can't be parsed as a given
       format, exit.'''
    from frit.core.rom.header.exceptions import BadHeader

    patch_limits = get_config().limits.patch.to_patch_limits()

    if patches:
        apply_patches = tuple(map(lambda x: get_patch(ctx, x, pfmt, skip_patch_formats, limits=patch_limits), patches))
    else:
        apply_patches = ()

    if fmt is not None:
        if f := FORMAT_REGISTRY.get(fmt, None):
            try:
                with processing_status('Reading ROM', quiet=quiet):
                    return f(
                        path,
                        patches=apply_patches,
                        autopatch=autopatch,
                        skip_patch_formats=skip_patch_formats,
                        skip_container_formats=skip_container_formats,
                        patch_limits=patch_limits,
                    )
            except (OSError, IOError):
                log_message(_LOGGER, logging.ERROR, f'Failed to open file {path}')
                ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)
            except FRITException as error:
                if raise_header_errors and isinstance(error, BadHeader):
                    raise
                log_message(_LOGGER, logging.ERROR, f'Parsing {path} as {fmt} ROM failed')
                ctx.exit(ExitStatus.BAD_ROM)
        else:
            log_message(_LOGGER, logging.ERROR, f'{fmt} is not a recognized ROM format')
            ctx.exit(ExitStatus.INVALID_FORMAT)

    try:
        with processing_status('Detecting ROM formats', quiet=quiet):
            detected = FORMAT_REGISTRY.detect_format(
                path,
                patches=apply_patches,
                autopatch=autopatch,
                skip_patch_formats=skip_patch_formats,
                skip_container_formats=skip_container_formats,
                skip_formats=skip_formats,
                last_resort=last_resort,
                patch_limits=patch_limits,
            )

        match detected:
            case []:
                log_message(_LOGGER, logging.ERROR, f'Could not determine format of {path}')
                ctx.exit(ExitStatus.AUTODETECTION_FAILED)
            case [(_, FormatMatch.UNDETECTABLE), *_]:
                log_message(_LOGGER, logging.ERROR, f'Cannot determine format of {path}: the archive holds more than one file that may be the ROM')
                ctx.exit(ExitStatus.AUTODETECTION_FAILED)
            case [(Format, _)]:
                f = Format
            case formats:
                if on_ambiguous is not None:
                    on_ambiguous()
                click.echo(f'Multiple ROM formats detected: {" ".join(tuple(map(lambda x: x[0].META.id, formats)))}', err=True)
                with awaiting_input():
                    choice = click.prompt(
                        'Select format to use',
                        type=click.Choice(sorted(tuple(map(lambda x: x[0].META.id, formats))), case_sensitive=False),
                        show_choices=True,
                        err=True,
                    )
                f = FORMAT_REGISTRY[choice]

        try:
            with processing_status('Reading ROM', quiet=quiet):
                return f(
                    path,
                    patches=apply_patches,
                    autopatch=autopatch,
                    skip_patch_formats=skip_patch_formats,
                    skip_container_formats=skip_container_formats,
                    patch_limits=patch_limits,
                )
        except FRITException as error:
            if raise_header_errors and isinstance(error, BadHeader):
                raise
            log_message(_LOGGER, logging.ERROR, f'Parsing {path} as {f.META.id} ROM failed')
            ctx.exit(ExitStatus.BAD_ROM)
    except (OSError, IOError):
        log_message(_LOGGER, logging.ERROR, f'Failed to open file {path}')
        ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)
