# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tool implementations for the frit MCP server frontend.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'base64',
    'contextlib',
    'frit.config',
    'frit.core.file.container',
    'frit.core.file.patch',
    'frit.core.registry',
    'frit.core.types.exceptions',
    'mcp.server.mcpserver.exceptions',
    'pathlib',
    'tempfile',
    'typing',
)

import base64
import contextlib
import tempfile

from pathlib import Path
from typing import TYPE_CHECKING, Any

from mcp.server.mcpserver.exceptions import ToolError

from frit.core.file.container import REGISTRY as CONTAINER_REGISTRY
from frit.core.file.patch import REGISTRY as PATCH_REGISTRY
from frit.core.registry import FORMAT_REGISTRY
from frit.core.types.exceptions import FRITException

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from typing import Final

    from frit.config import Config


def _decode_data(data: str) -> bytes:
    '''Decode base64-encoded string to raw bytes.'''
    try:
        return base64.b64decode(data, validate=True)
    except Exception as e:
        raise ToolError(f'Invalid base64-encoded file data: {e}') from e


def _safe_filename(filename: str) -> str:
    '''Sanitize filename to a secure basename.'''
    name = Path(filename).name.strip()
    if not name:
        raise ToolError('A valid, non-empty filename must be specified')
    return name


@contextlib.contextmanager
def _temp_file(data: str, filename: str) -> Generator[Path, None, None]:
    '''Write submitted data to an isolated temporary file with the given filename.'''
    name = _safe_filename(filename)
    raw_bytes = _decode_data(data)
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir) / name
        tmp_path.write_bytes(raw_bytes)
        yield tmp_path


def _sanitize_paths(obj: Any, client_filename: str) -> Any:
    '''Replace temporary paths in serializable metadata dictionaries with the client filename.'''
    if isinstance(obj, dict):
        new_dict: dict[str, Any] = {}
        for k, v in obj.items():
            if k == 'path' and isinstance(v, str):
                new_dict[k] = client_filename
            elif k == 'name' and isinstance(v, str) and (client_filename in v or v.endswith(client_filename)):
                new_dict[k] = client_filename
            else:
                new_dict[k] = _sanitize_paths(v, client_filename)
        return new_dict
    elif isinstance(obj, list):
        return [_sanitize_paths(item, client_filename) for item in obj]
    return obj


def create_tools(config: Config) -> dict[str, Callable[..., dict[str, Any]]]:
    '''Create all MCP tool functions configured with the provided Config.'''
    default_exclude_rom = config.exclude_formats.rom
    default_exclude_patch = config.exclude_formats.patch
    default_exclude_container = config.exclude_formats.container

    def rom_format_list(aliases: bool = False) -> dict[str, Any]:
        '''List supported ROM formats.

        Set aliases to True to also include format ID aliases.
        '''
        formats = set(FORMAT_REGISTRY.keys())
        if aliases:
            formats |= set(FORMAT_REGISTRY.aliases.keys())
        return {'result': sorted(formats)}

    def rom_format_info(format_id: str) -> dict[str, Any]:
        '''Print information about the specified ROM format ID.'''
        if format_id not in FORMAT_REGISTRY:
            raise ToolError(f'{format_id} is not a recognized ROM format ID')
        meta = FORMAT_REGISTRY[format_id].META
        return {'result': meta.serializable_info}

    def rom_format_detect(
        data: str,
        filename: str,
        formats: list[str] | None = None,
        include_all: bool = False,
        ignore_extensions: bool = False,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Run ROM format autodetection on submitted file data.

        data must be a base64-encoded file representation. filename is required.
        '''
        with _temp_file(data, filename) as path:
            skip_rom = tuple(exclude_rom_formats) if exclude_rom_formats is not None else default_exclude_rom
            skip_container = tuple(exclude_container_formats) if exclude_container_formats is not None else default_exclude_container
            fmt_seq = tuple(formats) if formats is not None else ()
            try:
                detected = FORMAT_REGISTRY.detect_format(
                    file=path,
                    formats=fmt_seq,
                    skip_formats=skip_rom,
                    skip_container_formats=skip_container,
                    return_all=include_all,
                    ignore_extensions=ignore_extensions,
                )
            except (OSError, IOError) as e:
                raise ToolError(f'Failed to open file {filename}: {e}') from e

            output = {x.META.id: {'match': y.name, 'name': x.META.name} for x, y in detected}
            return {'result': output}

    def rom_info_dump(
        data: str,
        filename: str,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Dump all information about a ROM from submitted file data.

        data must be a base64-encoded file representation. filename is required.
        '''
        with _temp_file(data, filename) as path:
            skip_rom = tuple(exclude_rom_formats) if exclude_rom_formats is not None else default_exclude_rom
            skip_container = tuple(exclude_container_formats) if exclude_container_formats is not None else default_exclude_container

            if format is not None:
                if format not in FORMAT_REGISTRY:
                    raise ToolError(f'{format} is not a recognized ROM format ID')
                rom_cls = FORMAT_REGISTRY[format]
                try:
                    rom = rom_cls(path, autopatch=False, skip_container_formats=skip_container)
                except (OSError, IOError) as e:
                    raise ToolError(f'Failed to open file {filename}: {e}') from e
                except FRITException as e:
                    raise ToolError(f'Parsing {filename} as {format} ROM failed: {e}') from e
            else:
                try:
                    detected = FORMAT_REGISTRY.detect_format(
                        path,
                        skip_formats=skip_rom,
                        skip_container_formats=skip_container,
                    )
                except (OSError, IOError) as e:
                    raise ToolError(f'Failed to open file {filename}: {e}') from e

                match detected:
                    case []:
                        raise ToolError(f'Could not determine format of {filename}')
                    case [(matched_fmt, _)]:
                        try:
                            rom = matched_fmt(path, autopatch=False, skip_container_formats=skip_container)
                        except (OSError, IOError) as e:
                            raise ToolError(f'Failed to open file {filename}: {e}') from e
                        except FRITException as e:
                            raise ToolError(f'Parsing {filename} as {matched_fmt.META.id} ROM failed: {e}') from e
                    case formats:
                        format_ids = ', '.join(x[0].META.id for x in formats)
                        raise ToolError(f'Multiple ROM formats detected for {filename}: {format_ids}. Please specify a format.')

            info = _sanitize_paths(rom.serializable_info, _safe_filename(filename))
            return {'result': info}

    def patch_format_list(aliases: bool = False) -> dict[str, Any]:
        '''List supported patch formats.

        Set aliases to True to also include format ID aliases.
        '''
        formats = set(PATCH_REGISTRY.keys())
        if aliases:
            formats |= set(PATCH_REGISTRY.aliases.keys())
        return {'result': sorted(formats)}

    def patch_format_info(format_id: str) -> dict[str, Any]:
        '''Print information about the specified patch format ID.'''
        if format_id not in PATCH_REGISTRY:
            raise ToolError(f'{format_id} is not a recognized patch format ID')
        meta = PATCH_REGISTRY[format_id].META
        return {'result': meta.serializable_info}

    def patch_format_detect(
        data: str,
        filename: str,
        formats: list[str] | None = None,
        include_all: bool = False,
        ignore_extensions: bool = False,
        exclude_patch_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Run patch format autodetection on submitted file data.

        data must be a base64-encoded file representation. filename is required.
        '''
        with _temp_file(data, filename) as path:
            skip_patch = tuple(exclude_patch_formats) if exclude_patch_formats is not None else default_exclude_patch
            fmt_seq = tuple(formats) if formats is not None else ()
            try:
                detected = PATCH_REGISTRY.detect_format(
                    file=path,
                    formats=fmt_seq,
                    skip_formats=skip_patch,
                    return_all=include_all,
                    ignore_extensions=ignore_extensions,
                )
            except (OSError, IOError) as e:
                raise ToolError(f'Failed to open file {filename}: {e}') from e

            output = {x.META.id: {'match': y.name, 'name': x.META.name} for x, y in detected}
            return {'result': output}

    def patch_info(
        data: str,
        filename: str,
        format: str | None = None,
        exclude_patch_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Dump information about a patch from submitted file data.

        data must be a base64-encoded file representation. filename is required.
        '''
        with _temp_file(data, filename) as path:
            skip_patch = tuple(exclude_patch_formats) if exclude_patch_formats is not None else default_exclude_patch
            if format is not None:
                if format not in PATCH_REGISTRY:
                    raise ToolError(f'{format} is not a recognized patch format ID')
                try:
                    patch = PATCH_REGISTRY[format](path)
                except (OSError, IOError) as e:
                    raise ToolError(f'Failed to open file {filename}: {e}') from e
                except (FRITException, ValueError) as e:
                    raise ToolError(f'Parsing {filename} as {format} patch failed: {e}') from e
            else:
                try:
                    detected = PATCH_REGISTRY.detect_format(path, skip_formats=skip_patch)
                except (OSError, IOError) as e:
                    raise ToolError(f'Failed to open file {filename}: {e}') from e

                match detected:
                    case []:
                        raise ToolError(f'Could not determine format of {filename}')
                    case [(matched_fmt, _)]:
                        try:
                            patch = matched_fmt(path)
                        except (OSError, IOError) as e:
                            raise ToolError(f'Failed to open file {filename}: {e}') from e
                        except (FRITException, ValueError) as e:
                            raise ToolError(f'Parsing {filename} as {matched_fmt.META.id} patch failed: {e}') from e
                    case formats:
                        format_ids = ', '.join(x[0].META.id for x in formats)
                        raise ToolError(f'Multiple patch formats detected for {filename}: {format_ids}. Please specify a format.')

            info = _sanitize_paths(patch.serializable_info, _safe_filename(filename))
            return {'result': info}

    def container_format_list(aliases: bool = False) -> dict[str, Any]:
        '''List supported container formats.

        Set aliases to True to also include format ID aliases.
        '''
        formats = set(CONTAINER_REGISTRY.keys())
        if aliases:
            formats |= set(CONTAINER_REGISTRY.aliases.keys())
        return {'result': sorted(formats)}

    def container_format_info(format_id: str) -> dict[str, Any]:
        '''Print information about the specified container format ID.'''
        if format_id not in CONTAINER_REGISTRY:
            raise ToolError(f'{format_id} is not a recognized container format ID')
        meta = CONTAINER_REGISTRY[format_id].META
        return {'result': meta.serializable_info}

    def container_format_detect(
        data: str,
        filename: str,
        formats: list[str] | None = None,
        include_all: bool = False,
        ignore_extensions: bool = False,
        exclude_container_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Run container format autodetection on submitted file data.

        data must be a base64-encoded file representation. filename is required.
        '''
        with _temp_file(data, filename) as path:
            skip_container = tuple(exclude_container_formats) if exclude_container_formats is not None else default_exclude_container
            fmt_seq = tuple(formats) if formats is not None else ()
            try:
                detected = CONTAINER_REGISTRY.detect_format(
                    file=path,
                    formats=fmt_seq,
                    skip_formats=skip_container,
                    return_all=include_all,
                    ignore_extensions=ignore_extensions,
                )
            except (OSError, IOError) as e:
                raise ToolError(f'Failed to open file {filename}: {e}') from e

            output = {x.META.id: {'match': y.name, 'name': x.META.name} for x, y in detected}
            return {'result': output}

    def container_info(
        data: str,
        filename: str,
        format: str | None = None,
        exclude_container_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Dump information about a container from submitted file data.

        data must be a base64-encoded file representation. filename is required.
        '''
        with _temp_file(data, filename) as path:
            skip_container = tuple(exclude_container_formats) if exclude_container_formats is not None else default_exclude_container

            if format is not None:
                if format not in CONTAINER_REGISTRY:
                    raise ToolError(f'{format} is not a recognized container format ID')
                fmt = CONTAINER_REGISTRY[format]
                try:
                    if not fmt.check_structure(path):
                        raise ToolError(f'Parsing {filename} as {format} container failed')
                    container = fmt(path)
                except ToolError:
                    raise
                except Exception as e:
                    raise ToolError(f'Parsing {filename} as {format} container failed: {e}') from e
            else:
                try:
                    detected = CONTAINER_REGISTRY.detect_format(path, skip_formats=skip_container)
                except (OSError, IOError) as e:
                    raise ToolError(f'Failed to open file {filename}: {e}') from e

                match detected:
                    case []:
                        raise ToolError(f'Could not determine format of {filename}')
                    case [(matched_fmt, _)]:
                        try:
                            if not matched_fmt.check_structure(path):
                                raise ToolError(f'Parsing {filename} as {matched_fmt.META.id} container failed')
                            container = matched_fmt(path)
                        except ToolError:
                            raise
                        except Exception as e:
                            raise ToolError(f'Parsing {filename} as {matched_fmt.META.id} container failed: {e}') from e
                    case formats:
                        format_ids = ', '.join(x[0].META.id for x in formats)
                        raise ToolError(f'Multiple container formats detected for {filename}: {format_ids}. Please specify a format.')

            info = _sanitize_paths(container.serializable_info, _safe_filename(filename))
            return {'result': info}

    return {
        'rom_format_list': rom_format_list,
        'rom_format_info': rom_format_info,
        'rom_format_detect': rom_format_detect,
        'rom_info_dump': rom_info_dump,
        'patch_format_list': patch_format_list,
        'patch_format_info': patch_format_info,
        'patch_format_detect': patch_format_detect,
        'patch_info': patch_info,
        'container_format_list': container_format_list,
        'container_format_info': container_format_info,
        'container_format_detect': container_format_detect,
        'container_info': container_info,
    }
