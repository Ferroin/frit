# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tools inspecting, applying, creating and converting patches.'''

import contextlib

from typing import TYPE_CHECKING, Any, cast
lazy from dataclasses import replace

lazy from frit.core.file.patch import REGISTRY as PATCH_REGISTRY
lazy from frit.core.file.tempfile import SpooledCompressedTempFile
lazy from frit.core.util import copy_file_data, open_shared
lazy from mcp.server.mcpserver.exceptions import ToolError

lazy from .. import _worker
lazy from .._io import excluded

if TYPE_CHECKING:
    from frit.core.file.patch import CreatablePatch
    from frit.core.types.file import ROBinaryFile, RWBinaryFile

    from ._context import ToolContext, ToolFunction


def tools(context: ToolContext, /) -> dict[str, ToolFunction]:
    '''Return the patch tools, using the state and helpers of `context`.'''
    state = context.state
    submitted_file = context.inputs.file
    patch_exclusions = context.inputs.patch_exclusions
    container_exclusions = context.inputs.container_exclusions
    open_patch = context.inputs.patch
    output_file = context.outputs.file
    file_result = context.outputs.file_result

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
        format_id = _worker.format_id(PATCH_REGISTRY, format_id)
        if format_id not in PATCH_REGISTRY:
            raise ToolError(f'{format_id} is not a recognized patch format ID')
        fmt = PATCH_REGISTRY[format_id]
        return {'result': replace(fmt.META, preferred_extension=PATCH_REGISTRY.preferred_extension(fmt)).serializable_info}

    def patch_format_detect(
        data: str | None = None,
        filename: str | None = None,
        formats: list[str] | None = None,
        include_all: bool = False,
        ignore_extensions: bool = False,
        exclude_patch_formats: list[str] | None = None,
        *,
        file_path: str | None = None,
    ) -> dict[str, Any]:
        '''Run patch format autodetection on submitted file data.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        '''
        with submitted_file(data, filename, file_path) as (path, name):
            skip_patch = excluded(PATCH_REGISTRY, exclude_patch_formats, state.snapshot.default_exclude_patch)
            kwargs = {'skip_formats': skip_patch, 'return_all': include_all, 'ignore_extensions': ignore_extensions}
            return _worker.detect(state.roms, 'patch', path, name, tuple(formats or ()), kwargs)

    def patch_info(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_patch_formats: list[str] | None = None,
        *,
        file_path: str | None = None,
    ) -> dict[str, Any]:
        '''Dump information about a patch from submitted file data.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        '''
        with submitted_file(data, filename, file_path) as (path, name):
            snap = state.snapshot
            skip_patch = excluded(PATCH_REGISTRY, exclude_patch_formats, snap.default_exclude_patch)
            return _worker.patch_info(state.roms, path, name, format, skip_patch, snap.patch_limits)

    def patch_check(
        data: str | None = None, filename: str | None = None, file_path: str | None = None, *,
        patch_data: str | None = None, patch_filename: str | None = None, patch_path: str | None = None,
        format: str | None = None, exclude_patch_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Verify the input against the patch. Supply each file as a local path or Base64 data and filename.'''
        with (
            submitted_file(data, filename, file_path) as (source, _),
            open_patch(patch_data, patch_filename, patch_path, format, exclude_patch_formats) as patch,
            open_shared(source) as stream,
        ):
            return {'result': patch.verify(cast('ROBinaryFile', stream))}

    def patch_apply(
        data: str | None = None, filename: str | None = None, file_path: str | None = None, *,
        patch_data: str | None = None, patch_filename: str | None = None, patch_path: str | None = None,
        format: str | None = None, exclude_patch_formats: list[str] | None = None, output_path: str | None = None,
    ) -> dict[str, Any]:
        '''Apply a patch. Supply each file as a local path or Base64 data and filename.

        Return Base64 output up to mcp.max-cat-size, or write to a new server-local output_path.
        '''
        with (
            output_file(output_path) as output,
            submitted_file(data, filename, file_path) as (source, _),
            open_patch(patch_data, patch_filename, patch_path, format, exclude_patch_formats) as patch,
            open_shared(source) as stream,
        ):
            with output.open('w+b') as target:
                patch.apply(cast('ROBinaryFile', stream), cast('RWBinaryFile', target))
            return file_result(output, output_path)

    def patch_writer(output_format: str) -> type[CreatablePatch]:
        from frit.core.file.patch import CreatablePatch

        output_format = _worker.format_id(PATCH_REGISTRY, output_format)
        if output_format not in PATCH_REGISTRY:
            raise ToolError(f'{output_format} is not a recognized patch format ID')
        cls = PATCH_REGISTRY[output_format]
        if not isinstance(cls, type) or not issubclass(cls, CreatablePatch):
            raise ToolError(f'{output_format} does not support patch creation')
        return cls

    def generate_flags(cls: type[CreatablePatch], output_format: str, flags: dict[str, bool | int] | None) -> dict[str, bool | int]:
        '''Return the generation flags to use, defaulting a boolean flag named like the chosen alias to true, as the CLI does.'''
        chosen = dict(flags or {})
        alias = output_format.lower()
        declared = cls.META.generate_flags
        if alias in cls.META.aliases and alias in declared and declared[alias].type is bool:
            chosen.setdefault(alias, True)
        return chosen

    def patch_create(
        output_format: str, data: str | None = None, filename: str | None = None, file_path: str | None = None, *,
        target_data: str | None = None, target_filename: str | None = None, target_path: str | None = None,
        flags: dict[str, bool | int] | None = None, output_path: str | None = None,
    ) -> dict[str, Any]:
        '''Create a patch from an original and modified file, each submitted by path or by Base64 data and filename.

        Return Base64 output or write to a new server-local output_path. flags maps generation option names to values.
        '''
        with (
            submitted_file(data, filename, file_path) as (source, _),
            submitted_file(target_data, target_filename, target_path, prefix='target_') as (target, _),
            open_shared(source) as original,
            open_shared(target) as modified,
            output_file(output_path) as output,
        ):
            cls = patch_writer(output_format)
            chosen = cls.check_flags(generate_flags(cls, output_format, flags))
            output.write_bytes(cls.generate(cast('ROBinaryFile', original), cast('ROBinaryFile', modified), chosen))
            return file_result(output, output_path)

    def patch_convert(
        output_format: str, data: str | None = None, filename: str | None = None, file_path: str | None = None, *,
        patch_data: str | None = None, patch_filename: str | None = None, patch_path: str | None = None,
        format: str | None = None, exclude_patch_formats: list[str] | None = None,
        flags: dict[str, bool | int] | None = None, output_path: str | None = None,
    ) -> dict[str, Any]:
        '''Convert a patch using its original input file. Supply each by path or by Base64 data and filename.

        Return Base64 output or write to a new server-local output_path. format selects the input patch format directly
        instead of detecting it, and exclude_patch_formats excludes formats from detection (by default those excluded in
        the configuration). flags sets format-specific options of the output format writer.
        '''
        with (
            submitted_file(data, filename, file_path) as (source, _),
            open_patch(patch_data, patch_filename, patch_path, format, exclude_patch_formats) as patch,
            open_shared(source) as stream,
            output_file(output_path) as output,
            patch.with_source(cast('ROBinaryFile', stream)) as attached,
        ):
            cls = patch_writer(output_format)
            output.write_bytes(cls.convert(attached, cls.check_flags(generate_flags(cls, output_format, flags))))
            return file_result(output, output_path)

    def patch_auto_list(
        file_path: str, exclude_patch_formats: list[str] | None = None, exclude_container_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''List automatically discovered patches for a local file in application order.'''
        from frit.core.file.patch import get_autopatches

        with submitted_file(None, None, file_path) as (path, _):
            patches = get_autopatches(path, patch_exclusions(exclude_patch_formats),
                                      skip_container_formats=container_exclusions(exclude_container_formats))
            return {'result': list(map(str, patches))}

    def patch_auto_apply(
        file_path: str, output_path: str, exclude_patch_formats: list[str] | None = None, exclude_container_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Apply automatically discovered patches to a local file and write to a new local output_path.'''
        from frit.core.file.patch import apply_autopatches

        with output_file(output_path) as output, submitted_file(None, None, file_path) as (path, _), open_shared(path) as stream:
            patches, result = apply_autopatches(
                path, cast('ROBinaryFile', stream), SpooledCompressedTempFile, patch_exclusions(exclude_patch_formats),
                skip_container_formats=container_exclusions(exclude_container_formats), limits=state.snapshot.patch_limits,
            )
            if not patches:
                raise ToolError('No automatic patches could be applied')
            with contextlib.ExitStack() as stack:
                stack.callback(result.close)
                for patch in patches:
                    stack.callback(patch.close)
                with output.open('wb') as target:
                    copy_file_data(result, target)
            return file_result(output, output_path)

    return {
        'patch_format_list': patch_format_list,
        'patch_format_info': patch_format_info,
        'patch_format_detect': patch_format_detect,
        'patch_info': patch_info,
        'patch_check': patch_check,
        'patch_apply': patch_apply,
        'patch_create': patch_create,
        'patch_convert': patch_convert,
        'patch_auto_list': patch_auto_list,
        'patch_auto_apply': patch_auto_apply,
    }


__all__ = ('tools',)
