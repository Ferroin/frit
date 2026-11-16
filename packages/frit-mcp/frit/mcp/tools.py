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
    'frit.core.formats.nintendo.wii',
    'frit.core.registry',
    'frit.core.rom.base',
    'frit.core.rom.fs.access',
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
from frit.core.formats.nintendo.wii import set_wii_common_key
from frit.core.registry import FORMAT_REGISTRY
from frit.core.rom.base import ROMFSFile
from frit.core.rom.fs.access import list_entries, resolve_path, stat_entry
from frit.core.types.exceptions import FRITException

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from typing import Final

    from frit.config import Config
    from frit.core.rom.base import ROM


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
    set_wii_common_key(config.keys.wii_common_key)
    default_exclude_rom = config.exclude_formats.rom
    default_exclude_patch = config.exclude_formats.patch
    default_exclude_container = config.exclude_formats.container
    patch_limits = config.limits.patch.to_patch_limits()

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

    @contextlib.contextmanager
    def load_rom(
        data: str, filename: str, format: str | None,
        exclude_rom_formats: list[str] | None, exclude_container_formats: list[str] | None,
    ) -> Generator[ROM, None, None]:
        '''Load submitted ROM bytes without enabling access to adjacent local files.'''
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

            yield rom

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
        with load_rom(data, filename, format, exclude_rom_formats, exclude_container_formats) as rom:
            info = _sanitize_paths(rom.serializable_info, _safe_filename(filename))
            return {'result': info}

    def rom_fs_list(
        data: str,
        filename: str,
        path: str,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
    ) -> dict[str, object]:
        '''List ROM filesystem entries as name/type mappings (the CLI rom fs ls command).

        data is Base64 ROM content; filename is required and does not identify a local file.
        path uses POSIX separators beneath a virtual root containing all named filesystem parts.
        A leading / is accepted; / or . selects the root. Directories list immediate children;
        file paths list only the file itself. Paths cannot escape the virtual root.
        '''
        with load_rom(data, filename, format, exclude_rom_formats, exclude_container_formats) as rom:
            try:
                name, entry = resolve_path(rom, path)
                return {'result': list_entries(name, entry)}
            except (OSError, ValueError, FRITException, NotImplementedError) as error:
                raise ToolError(str(error)) from error

    def rom_fs_stat(
        data: str,
        filename: str,
        path: str,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
    ) -> dict[str, object]:
        '''Return ROM entry metadata, including name, type, size, and recorded timestamps.

        data is Base64 ROM content; filename is required and does not identify a local file.
        path uses the same virtual root and POSIX path rules as rom_fs_list.
        Unknown directory sizes are null. Additional metadata depends on the filesystem;
        valid recorded timestamps use ISO 8601 strings, retaining timezone and date-only precision.
        '''
        with load_rom(data, filename, format, exclude_rom_formats, exclude_container_formats) as rom:
            try:
                name, entry = resolve_path(rom, path)
                return {'result': stat_entry(name, entry)}
            except (OSError, ValueError, FRITException, NotImplementedError) as error:
                raise ToolError(str(error)) from error

    def rom_fs_cat(
        data: str,
        filename: str,
        path: str,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
    ) -> dict[str, object]:
        '''Return a ROM file's exact bytes as a Base64 string in result; directories are errors.

        data is Base64 ROM content; filename is required and does not identify a local file.
        path uses the same virtual root and POSIX path rules as rom_fs_list.
        The result is always Base64 binary data, without text decoding or an added newline.
        '''
        with load_rom(data, filename, format, exclude_rom_formats, exclude_container_formats) as rom:
            try:
                _, entry = resolve_path(rom, path)
                if not isinstance(entry, ROMFSFile):
                    raise ToolError(f'Is a directory: {path}')
                entry.seek(0)
                return {'result': base64.b64encode(entry.read()).decode('ascii')}
            except (OSError, ValueError, FRITException, NotImplementedError) as error:
                raise ToolError(str(error)) from error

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
                    patch = PATCH_REGISTRY[format](path, limits=patch_limits)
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
                            patch = matched_fmt(path, limits=patch_limits)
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
        'rom_fs_list': rom_fs_list,
        'rom_fs_stat': rom_fs_stat,
        'rom_fs_cat': rom_fs_cat,
        'patch_format_list': patch_format_list,
        'patch_format_info': patch_format_info,
        'patch_format_detect': patch_format_detect,
        'patch_info': patch_info,
        'container_format_list': container_format_list,
        'container_format_info': container_format_info,
        'container_format_detect': container_format_detect,
        'container_info': container_info,
    }
