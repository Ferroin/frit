# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tools inspecting, verifying, converting and browsing ROMs.'''

import contextlib

from typing import TYPE_CHECKING, Any
lazy from dataclasses import replace

lazy from frit.core.file.patch import REGISTRY as PATCH_REGISTRY
lazy from frit.core.plugin import conversion_defaults
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.hash import apply_hash_selection
lazy from frit.frontend._common.container import File as ContainerFile
lazy from mcp.server.mcpserver.exceptions import ToolError

lazy from . import SubmittedPatch
lazy from .. import _worker
lazy from .._io import excluded

if TYPE_CHECKING:
    from frit.core.rom.fs.access import Node as ROMFSEntry
    from frit.frontend._common.container import Entry as ContainerEntry

    from ._context import ToolContext, ToolFunction


def tools(context: ToolContext, /) -> dict[str, ToolFunction]:
    '''Return the rom tools, using the state and helpers of `context`.'''
    state = context.state
    submitted_file = context.inputs.file
    submitted_source = context.inputs.source
    open_patch = context.inputs.patch
    output_files = context.outputs.files
    files_result = context.outputs.files_result
    rom_options = context.rom_options
    copy_destination = context.copy_destination
    copy_tree = context.copy_tree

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
        format_id = _worker.format_id(FORMAT_REGISTRY, format_id)
        if format_id not in FORMAT_REGISTRY:
            raise ToolError(f'{format_id} is not a recognized ROM format ID')
        fmt = FORMAT_REGISTRY[format_id]
        return {'result': replace(fmt.META, preferred_extension=FORMAT_REGISTRY.preferred_extension(fmt)).serializable_info}

    def rom_format_detect(
        data: str | None = None,
        filename: str | None = None,
        formats: list[str] | None = None,
        include_all: bool = False,
        ignore_extensions: bool = False,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        *,
        file_path: str | None = None,
        files: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        '''Run ROM format autodetection on submitted file data.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file.
        '''
        with submitted_source(data, filename, file_path, files) as (path, name):
            _, skip_rom, skip_container = rom_options(None, exclude_rom_formats, exclude_container_formats)
            kwargs = {
                'skip_formats': skip_rom,
                'skip_container_formats': skip_container,
                'return_all': include_all,
                'ignore_extensions': ignore_extensions,
            }
            return _worker.detect(state.roms, 'rom', path, name, tuple(formats or ()), kwargs)

    def rom_info(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        skip_hashes: bool = False,
        hashes: list[str] | None = None,
        *,
        file_path: str | None = None,
        files: dict[str, str] | None = None,
        raw_fallback: bool | None = None,
    ) -> dict[str, Any]:
        '''Dump all information about a ROM from submitted file data.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        raw_fallback enables the raw format for unrecognized files. If omitted, use the raw-fallback configuration key.
        Set skip_hashes to True to skip computing hashes and return empty hash mappings; it takes precedence over hashes.
        hashes is a list of strings selecting the hashes to compute for the ROM and its components, from crc32, md5,
        sha1, sha224, sha256, sha384, sha512, sha3_224, sha3_256, sha3_384, sha3_512, blake2b, blake2b_256, blake2s, blake3,
        shake_128, shake_256, xxh3_64, xxh3_128, ra_hash (retroachievements_hash), lr_crc (libretro_crc), and
        libretro_derived_id, the libretro identifier that the data of the ROM would have in a format that RetroArch's
        database scanner recognizes, which is the same as libretro_crc for most formats. blake3, xxh3_64, and xxh3_128
        need optional packages, and selecting one that is not installed is an error; the features tool lists the hashes
        that can be selected. shake_128 and shake_256 digests are 256 and 512 bits long.
        Items are applied in order, starting from the hashes configuration key, or from none if the first item has no
        prefix: a + prefix adds a hash, a - prefix removes one, "default" selects crc32, md5, sha1, sha256, ra_hash,
        lr_crc, and libretro_derived_id, and "all" selects every available hash. For example, ["crc32", "sha1"] selects
        only those two, and ["-sha256"] selects the configured hashes except SHA256.
        Unselected standard digests are left out, while unselected retroachievements_hash, libretro_crc, and
        libretro_derived_id values are "Skipped". Container checksums are always reported. Omit hashes or pass null to
        use the hashes configuration key; pass [] to select no hashes.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file.
        '''
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)
        snap = state.snapshot
        configured = snap.default_hashes
        use_raw = snap.config.raw_fallback if raw_fallback is None else raw_fallback

        try:
            selected = configured if hashes is None else apply_hash_selection(hashes, configured)
        except ValueError as e:
            raise ToolError(str(e)) from e

        with submitted_source(data, filename, file_path, files) as (path, name):
            cache = snap.config.cache if file_path is not None else None
            return _worker.rom_info(state.roms, path, name, options, skip_hashes, selected, cache=cache, raw_fallback=use_raw)

    def rom_verify(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        patches: list[SubmittedPatch] | None = None,
        patch_format: str | None = None,
        exclude_patch_formats: list[str] | None = None,
        *,
        file_path: str | None = None,
        files: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        '''Verify ROM storage and the internal checks defined by its format.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        Each patch is an object with file_path or with Base64 data and filename. Patches are applied in
        order before checking ROM structures. Automatic patch discovery is disabled. Each check reports passed as true,
        false, or null when it cannot be performed.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file.
        '''
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)
        snap = state.snapshot
        skip_patch = excluded(PATCH_REGISTRY, exclude_patch_formats, snap.default_exclude_patch)
        with contextlib.ExitStack() as stack:
            path, name = stack.enter_context(submitted_source(data, filename, file_path, files))
            patch_files = tuple(
                stack.enter_context(submitted_file(
                    patch.get('data'), patch.get('filename'), patch.get('file_path'), prefix=f'patches[{index}].',
                ))
                for index, patch in enumerate(patches or ())
            )
            return _worker.rom_verify(state.roms, path, name, options, patch_files, patch_format, skip_patch, snap.patch_limits)

    def rom_convert(
        output_format: str, data: str | None = None, filename: str | None = None, file_path: str | None = None, *,
        files: dict[str, str] | None = None,
        format: str | None = None, exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None, output_path: str | None = None,
        patches: list[SubmittedPatch] | None = None, patch_format: str | None = None, exclude_patch_formats: list[str] | None = None,
        options: dict[str, bool | int | str | list[str] | None] | None = None,
    ) -> dict[str, Any]:
        '''Convert a ROM to output_format. Submit by local path or Base64 data and filename.

        Each optional patch is an object with file_path or Base64 data and filename. Patches are applied in order.
        Return Base64 or write to a new server-local output_path. Automatic patch discovery is disabled.
        Formats made of several files, such as CUE sheets with their track files, return a mapping of filenames to
        Base64 data in files, with the name of the primary file in primary, in place of Base64 data. With output_path,
        the other files are written next to it under names derived from it, and all files are listed in files; existing
        files are never overwritten, and no file is written unless all are.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file. format selects the input ROM format
        directly instead of detecting it, and exclude_rom_formats and exclude_container_formats exclude formats from
        detection (by default those excluded in the configuration).
        options maps names of conversion options to values, as listed in conversion_options by rom_format_info for
        output_format, such as {"compression": "zstd", "compression-level": 19}. Options that are omitted use the
        configuration of the plugin that provides the format, or else their default, and those that are null use their
        default whatever is configured. Invalid options are reported before the ROM is read.
        '''
        from frit.core.types.format import CompoundFormat

        output_format = _worker.format_id(FORMAT_REGISTRY, output_format)
        if output_format not in FORMAT_REGISTRY:
            raise ToolError(f'{output_format} is not a recognized ROM format ID')
        cls = FORMAT_REGISTRY[output_format]
        if isinstance(cls, CompoundFormat) or cls.META.converter is None:
            raise ToolError(f'Conversion to {output_format} is not supported')
        convert_options = options or {}
        if convert_options:
            try:
                cls.META.converter.check_options({**conversion_defaults(cls, None, convert_options), **convert_options})
            except (TypeError, ValueError) as error:
                raise ToolError(f'Invalid options: {error}') from error
        load_options = rom_options(format, exclude_rom_formats, exclude_container_formats)
        with contextlib.ExitStack() as stack:
            source, name = stack.enter_context(submitted_source(data, filename, file_path, files))
            if patches:
                loaded = tuple(
                    stack.enter_context(open_patch(
                        patch.get('data'), patch.get('filename'), patch.get('file_path'), patch_format, exclude_patch_formats,
                        prefix=f'patches[{index}].',
                    ))
                    for index, patch in enumerate(patches)
                )
                rom = _worker._load_rom(source, name, load_options, loaded, state.snapshot.patch_limits)
            else:
                rom = stack.enter_context(_worker._rom(state.roms, source, name, load_options))
            if rom.META.id not in cls.META.converter.formats:
                raise ToolError(f'Conversion from {rom.META.id} to {output_format} is not supported')
            output_name = 'output' + FORMAT_REGISTRY.output_extension(cls)
            with output_files(output_path, output_name) as output:
                if cls.convert(rom, output, convert_options) is NotImplemented:
                    raise ToolError(f'Conversion from {rom.META.id} to {output_format} is not supported')
                result = files_result(output, output_path)
            return result

    def lr_crc(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        *,
        file_path: str | None = None,
        files: dict[str, str] | None = None,
        derived: bool = False,
    ) -> dict[str, Any]:
        '''Return the libretro CRC identifier of submitted ROM bytes.

        This is the ID that RetroArch's database scanner records for the file. If derived is true, it is the one that the
        scanner would record for the same game in a format whose contents it reads, which is only different for some
        formats, such as compressed disc images.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        Automatic patch discovery is disabled, as for rom_info.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file.
        '''
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)

        with submitted_source(data, filename, file_path, files) as (path, name):
            return _worker.lr_crc(
                state.roms, path, name, options, cache=state.snapshot.config.cache if file_path is not None else None,
                derived=derived,
            )

    def ra_hash(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        *,
        file_path: str | None = None,
        files: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        '''Return the RetroAchievements hash of submitted ROM bytes.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        For M3U, submit the media named by the first entry, unless the M3U is given by file_path, whose entries are followed.
        Automatic patch discovery is disabled, as for rom_info.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file.
        '''
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)

        with submitted_source(data, filename, file_path, files) as (path, name):
            # Only server-local playlists may open the files they name.
            return _worker.ra_hash(
                state.roms, path, name, options, follow_playlists=file_path is not None,
                cache=state.snapshot.config.cache if file_path is not None else None,
            )

    def rom_fs_list(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        *,
        path: str,
        file_path: str | None = None,
        files: dict[str, str] | None = None,
    ) -> dict[str, object]:
        '''List ROM filesystem entries as name/type mappings, adding target for symbolic links (the CLI rom fs ls command).

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        path uses POSIX separators beneath a virtual root containing all named filesystem parts.
        A leading / is accepted; / or . selects the root. Directories list immediate children;
        file paths list only the file itself. Paths cannot escape the virtual root.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file.
        '''
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)

        with submitted_source(data, filename, file_path, files) as (stored, name):
            return _worker.rom_fs_list(state.roms, stored, name, options, path)

    def rom_fs_stat(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        *,
        path: str,
        file_path: str | None = None,
        files: dict[str, str] | None = None,
    ) -> dict[str, object]:
        '''Return ROM entry metadata, including name, type, size, and recorded timestamps.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        path uses the same virtual root and POSIX path rules as rom_fs_list.
        Unknown directory sizes are null. Additional metadata depends on the filesystem;
        valid recorded timestamps use ISO 8601 strings, retaining timezone and date-only precision.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file.
        '''
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)

        with submitted_source(data, filename, file_path, files) as (stored, name):
            return _worker.rom_fs_stat(state.roms, stored, name, options, path)

    def rom_fs_cat(
        data: str | None = None,
        filename: str | None = None,
        format: str | None = None,
        exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
        offset: int = 0,
        length: int | None = None,
        *,
        path: str,
        file_path: str | None = None,
        files: dict[str, str] | None = None,
    ) -> dict[str, object]:
        '''Return a ROM file's exact bytes as a Base64 string in result; directories are errors.

        Provide file_path on the server when features.local_files is true, or provide Base64 data and filename.
        path uses the same virtual root and POSIX path rules as rom_fs_list.
        offset and length select a byte range, by default the whole file; a range past the end is shortened.
        Reads larger than the configured mcp.max-cat-size are errors, so large files must be read in ranges.
        The result is always Base64 binary data, without text decoding or an added newline.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file.
        '''
        if offset < 0 or (length is not None and length < 0):
            raise ToolError('offset and length must be nonnegative')

        max_cat_size = state.snapshot.max_cat_size
        options = rom_options(format, exclude_rom_formats, exclude_container_formats)

        with submitted_source(data, filename, file_path, files) as (stored, name):
            return _worker.rom_fs_cat(state.roms, stored, name, options, path, offset, length, max_cat_size)

    def rom_fs_cp(
        data: str | None = None, filename: str | None = None, file_path: str | None = None, *,
        files: dict[str, str] | None = None,
        path: str, destination: str, format: str | None = None, exclude_rom_formats: list[str] | None = None,
        exclude_container_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Copy a ROM filesystem file or directory tree to a server-local destination. Requires local file access.

        Submit the ROM by local path or Base64 data and filename. Symlinks are copied as text containing their targets.
        For a ROM made of several files, such as a CUE sheet and its tracks, provide files mapping each plain filename to
        its Base64 data instead of data, with filename naming the primary file.
        '''
        from io import BytesIO

        from frit.core.rom.base import ROMFSDir, ROMFSFile
        from frit.core.rom.fs.access import resolve_path, symlink_target

        def tree(entry: ROMFSEntry) -> ContainerEntry:
            if (link := symlink_target(entry)) is not None:
                return ContainerFile(opener=lambda: BytesIO(link.encode('utf-8', 'surrogateescape')))
            if isinstance(entry, ROMFSFile):
                return ContainerFile(opener=lambda: _worker.rom_file_reader(entry))
            children = entry.children if isinstance(entry, ROMFSDir) else entry
            return {name: tree(child) for name, child in children.items()}

        options = rom_options(format, exclude_rom_formats, exclude_container_formats)
        with submitted_source(data, filename, file_path, files) as (source, name), _worker._rom(state.roms, source, name, options) as rom:
            entry_name, entry = resolve_path(rom, path, follow=False)
            target = copy_destination(destination, entry_name)
            copy_tree(target, tree(entry))
            return {'result': {'path': str(target)}}

    return {
        'rom_format_list': rom_format_list,
        'rom_format_info': rom_format_info,
        'rom_format_detect': rom_format_detect,
        'rom_info': rom_info,
        'rom_verify': rom_verify,
        'lr_crc': lr_crc,
        'ra_hash': ra_hash,
        'rom_fs_list': rom_fs_list,
        'rom_fs_stat': rom_fs_stat,
        'rom_fs_cat': rom_fs_cat,
        'rom_convert': rom_convert,
        'rom_fs_cp': rom_fs_cp,
    }


__all__ = ('tools',)
