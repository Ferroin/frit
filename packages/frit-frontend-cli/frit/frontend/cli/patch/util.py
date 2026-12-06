# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Utility functions for patch commands for the frit CLI.'''

import logging

from contextlib import contextmanager
from typing import TYPE_CHECKING
lazy import sys

import rich_click as click

lazy from rich.progress import DownloadColumn

from frit.core.file.patch import REGISTRY, CreatablePatch, Patch, UnreadablePatch, load_patch
lazy from frit.core.types.exceptions import FRITException

from ..format_id import FormatIDType
from ..util import ExitStatus, exclude_formats_option, get_config, log_message
lazy from .._paths import patch_input
lazy from .._status import awaiting_input
lazy from ..util import make_progress, show_progress

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence
    from pathlib import Path
    from typing import IO, Final, Self

    from frit.core.file.patch import PatchLimits
    from frit.core.types.file import RWBinaryFile

_LOGGER: Final = logging.getLogger(__name__)

# Aliases are accepted as for ROM format IDs, so that alias-specific defaults such as xdelta3 can be selected.
PATCH_ID_TYPE: Final = FormatIDType(lambda: REGISTRY, 'patch')

#: Decorator adding the `--exclude-patch-formats` option to a command.
EXCLUDE_PATCH_FORMATS: Final = exclude_formats_option(
    lambda: REGISTRY, 'patch', lambda config: config.exclude_formats.patch,
)


def get_creatable_patch(ctx: click.Context, fmt: str) -> type[CreatablePatch]:
    '''Get the registered patch class if it supports creation.'''
    p = REGISTRY[fmt]

    if not isinstance(p, type) or not issubclass(p, CreatablePatch):
        log_message(_LOGGER, logging.ERROR, f'{fmt} does not support patch creation')
        ctx.exit(ExitStatus.INVALID_FORMAT)

    return p


_TRUE: Final = frozenset({'true', 'yes', '1'})
_FALSE: Final = frozenset({'false', 'no', '0'})


def parse_generate_flags(cls: type[CreatablePatch], fmt: str, values: Sequence[str]) -> frozendict[str, bool | int]:
    '''Parse `NAME[=VALUE]` generation flags for a creatable patch format.

       A flag given without a value sets a boolean flag to true. Boolean
       values may be true, false, yes, no, 1, or 0, ignoring case, and
       integer values are parsed as Python integer literals. When `fmt`
       is an alias of the format that matches the name of one of its
       boolean flags, such as xdelta3 for VCDIFF, that flag defaults to
       true.

       Raises click.BadParameter for unknown, repeated, or invalid flags.'''
    declared = cls.META.generate_flags
    supported = ', '.join(sorted(declared)) or 'none'
    flags: dict[str, bool | int] = {}

    for item in values:
        name, separator, raw = item.partition('=')

        if name not in declared:
            raise click.BadParameter(f'Unknown flag {name!r} for {cls.META.id} patches (supported: {supported})', param_hint='--flag')

        if name in flags:
            raise click.BadParameter(f'Flag {name!r} given more than once', param_hint='--flag')

        if declared[name].type is bool:
            if not separator or raw.lower() in _TRUE:
                flags[name] = True
            elif raw.lower() in _FALSE:
                flags[name] = False
            else:
                raise click.BadParameter(f'Invalid boolean value {raw!r} for flag {name!r}', param_hint='--flag')
        else:
            try:
                flags[name] = int(raw, 0)
            except ValueError as error:
                raise click.BadParameter(f'Invalid integer value {raw!r} for flag {name!r}', param_hint='--flag') from error

    alias = fmt.lower()

    if alias in cls.META.aliases and alias in declared and declared[alias].type is bool:
        flags.setdefault(alias, True)

    return cls.check_flags(flags)


def get_patch(
    ctx: click.Context,
    path: Path,
    fmt: str | None = None,
    skip_formats: Sequence[str] = (),
    limits: PatchLimits | None = None,
) -> Patch:
    '''Get a Patch instance for the given path.

       fmt should be a format ID for the format to try to use for the
       patch. If fmt is None (the default) then format autodetection will
       be done. If autodetection returns exactly _one_ format, then that
       format will be used, otherwise the user will be prompted to choose
       from the detected formats. Formats listed in skip_formats are
       not checked during autodetection.

       The command context closes the patch on exit. `limits` overrides
       the configured patch resource limits when given.

       If autodetection fails, the patch can't be parsed as a given
       format, or the format can only be detected and not read, exit.'''
    limits = get_config().limits.patch.to_patch_limits() if limits is None else limits

    if fmt is not None:
        if fmt in REGISTRY:
            try:
                _LOGGER.info(f'Parsing {path} as a {fmt} patch')
                return ctx.with_resource(load_patch(patch_input(path, ctx), REGISTRY[fmt], limits=limits))
            except UnreadablePatch as error:
                log_message(_LOGGER, logging.ERROR, str(error))
                ctx.exit(ExitStatus.INVALID_FORMAT)
            except (OSError, IOError):
                log_message(_LOGGER, logging.ERROR, f'Failed to open file {path}')
                ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)
            except (FRITException, ValueError, IndexError):
                log_message(_LOGGER, logging.ERROR, f'Parsing {path} as {fmt} patch failed')
                ctx.exit(ExitStatus.BAD_PATCH)
        else:
            log_message(_LOGGER, logging.ERROR, f'{fmt} is not a recognized patch format')
            ctx.exit(ExitStatus.INVALID_FORMAT)

    try:
        source = patch_input(path, ctx)
        match REGISTRY.detect_format(source, skip_formats=skip_formats):
            case []:
                log_message(_LOGGER, logging.ERROR, f'Could not determine format of {path}')
                ctx.exit(ExitStatus.AUTODETECTION_FAILED)
            case [(matched_fmt, _)]:
                f = matched_fmt
            case formats:
                log_message(_LOGGER, logging.ERROR, f'Multiple patch formats detected: {" ".join(tuple(map(lambda x: x[0].META.id, formats)))}')
                with awaiting_input():
                    choice = click.prompt(
                        'Select format to use',
                        type=click.Choice(sorted(tuple(map(lambda x: x[0].META.id, formats))), case_sensitive=False),
                        show_choices=True,
                        err=True,
                    )
                f = next(fmt for fmt, _ in formats if fmt.META.id == choice)

        try:
            _LOGGER.info(f'Parsing {path} as a {f.META.id} patch')
            return ctx.with_resource(load_patch(source, f, limits=limits))
        except UnreadablePatch as error:
            log_message(_LOGGER, logging.ERROR, str(error))
            ctx.exit(ExitStatus.INVALID_FORMAT)
        except (FRITException, ValueError, IndexError):
            log_message(_LOGGER, logging.ERROR, f'Parsing {path} as {f.META.id} patch failed')
            ctx.exit(ExitStatus.BAD_PATCH)
    except (OSError, IOError):
        log_message(_LOGGER, logging.ERROR, f'Failed to open file {path}')
        ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)


class CountingOutput:
    '''Forward to a binary output file, reporting how many bytes it holds after each change.

       The count is the size of the file as written so far: data written
       over bytes that were already written is not counted again, and
       truncation reduces the count. `report` is called with the new
       count whenever it changes. Instances MUST NOT be used from several
       threads at once.'''
    __slots__ = ('_file', '_report', '_written')

    def __init__(self: Self, file: IO[bytes] | RWBinaryFile, report: Callable[[int], None]) -> None:
        self._file = file
        self._report = report
        self._written = 0

    def _update(self: Self, written: int) -> None:
        if written != self._written:
            self._written = written
            self._report(written)

    def write(self: Self, data: bytes) -> int:
        count = self._file.write(data)
        self._update(max(self._written, self._file.tell()))
        return count

    def truncate(self: Self, size: int | None = None, /) -> int:
        if size is None:
            size = self._file.tell()

        # Some files, such as SpooledCompressedTempFile, return None instead of the new size.
        self._file.truncate(size)
        self._update(size)
        return size

    def __getattr__(self: Self, name: str) -> object:
        return getattr(self._file, name)


@contextmanager
def write_progress(total: int | None, description: str = 'Applying Patch') -> Iterator[Callable[[int], None] | None]:
    '''Show the bytes written out of `total` on stderr when show_progress() allows it.

       Yields a callback taking the number of bytes written, for use with
       `CountingOutput`, or None when no progress is shown.'''
    stderr = sys.stderr
    if not show_progress(stderr):
        yield None
        return

    with make_progress(stderr, DownloadColumn()) as display:
        task = display.add_task(description, total=total)
        display.refresh()

        def update(written: int) -> None:
            display.update(task, completed=written, refresh=True)

        yield update
