# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Nintendo 3DS ROM, homebrew, archive, bundle, and Azahar Z3DS wrapper formats.'''

import io

from operator import itemgetter
from struct import Struct
from typing import TYPE_CHECKING, Any, ClassVar, Final, Self, cast
lazy import tarfile
lazy import zlib

lazy from bisect import bisect_right
lazy from compression.zstd import CompressionParameter, ZstdDecompressor, ZstdError, compress
lazy from pathlib import Path

from ..platform import Platform
from ...rom.base import ROM, CanonicalData, CanonicalFile, ROMFile, ROMMedia, ViewDerivation
from ...rom.cartridge.rom_weaver import RomWeaverROM, convert_trim
from ...rom.convert import ConversionOption, ROMConverter
from ...rom.hash import DeferredHash, RANotSupported
from ...rom.trim import TrimRules
from ...types.format import PRIORITY_DIRECTORY
lazy from ...file import open_file
lazy from ...file.expansion import check_expanded_size
lazy from ...rom.base import ROMView, ROMViewRole
lazy from ...rom.cartridge.rom_weaver import TrimmedPart, full_part, read_footer
lazy from ...rom.convert import check_compression_level
lazy from ...rom.fs.ctr import CTRRomFSImage, ExeFSImage
lazy from ...types.exceptions import FRITException
lazy from ...types.format import FormatMatch, InvalidFormat
lazy from ...util import copy_file_data, new_output, preserve_stream_position, stream_lock

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterator, Mapping
    from typing import IO

    from ...file import FileObjectInfo
    from ...rom.base import ROMFSImage, ROMPart
    from ...rom.cartridge.rom_weaver import Footer
    from ...rom.convert import ConversionOptions
    from ...types.file import ROBinary

_CCI_ID: Final = 'nintendo-3ds-cci'
_CCI_TRIMMED_ID: Final = f'{_CCI_ID}-rom-weaver-trimmed'
_ZCCI_ID: Final = 'nintendo-3ds-zcci'
_ZCCI_TRIMMED_ID: Final = f'{_ZCCI_ID}-rom-weaver-trimmed'
_CXI_ID: Final = 'nintendo-3ds-cxi'
_ZCXI_ID: Final = 'nintendo-3ds-zcxi'
_3DSX_ID: Final = 'nintendo-3ds-3dsx'
_Z3DSX_ID: Final = 'nintendo-3ds-z3dsx'
_CIA_ID: Final = 'nintendo-3ds-cia'
_ZCIA_ID: Final = 'nintendo-3ds-zcia'
_BCCI_ID: Final = 'nintendo-3ds-bcci'
_BCXI_ID: Final = 'nintendo-3ds-bcxi'

_Z3DS_HEADER: Final = Struct('<4s4sBxHIQQ')
_SEEK_HEADER: Final = Struct('<II')
_SEEK_FOOTER: Final = Struct('<IBI')
_FRAME_ENTRY: Final = Struct('<II')
_SEEK_MAGIC: Final = 0x184d_2a5e
_FOOTER_MAGIC: Final = 0x8f92_eab1
_FRAME_SIZE: Final = 256 * 1024
#: The largest frame allowed by the seekable Zstandard format.
_MAX_FRAME_SIZE: Final = 1024 * 1024 * 1024
_NCSD_HEADER_SIZE: Final = 0x200
_NCCH_HEADER_SIZE: Final = 0x200
_MEDIA_EXTENT: Final = Struct('<II')
_3DSX_HEADER: Final = Struct('<4sHHIIIIII')
_3DSX_EXT_HEADER: Final = Struct('<III')
_CIA_HEADER: Final = Struct('<IHHIIIIQ')
_CIA_HEADER_SIZE: Final = 0x2020


def _read_at(file: ROBinary, offset: int, size: int) -> bytes:
    with stream_lock(file):
        previous = file.tell()
        try:
            file.seek(offset)
            data = file.read(size)
        finally:
            file.seek(previous)

    if len(data) != size:
        raise ValueError('Truncated 3DS image')
    return data


def _size(file: ROBinary) -> int:
    with stream_lock(file):
        previous = file.tell()
        try:
            return file.seek(0, 2)
        finally:
            file.seek(previous)


def _align64(value: int) -> int:
    return (value + 0x3f) & ~0x3f


def _ncsd_media_size(header: bytes) -> int:
    '''Return the size of the cartridge that an NCSD header states.'''
    return int.from_bytes(header[0x104:0x108], 'little') << (9 + header[0x18e])


def _validate_ncsd(file: ROBinary) -> tuple[tuple[int, int], ...]:
    header = _read_at(file, 0, _NCSD_HEADER_SIZE)
    if header[0x100:0x104] != b'NCSD':
        raise ValueError('Expected an NCSD cartridge header')

    unit_shift = header[0x18e]
    if unit_shift > 22:
        raise ValueError('Invalid NCSD media unit size')

    size = _size(file)
    media_size = _ncsd_media_size(header)
    partitions = tuple(
        (start << (9 + unit_shift), length << (9 + unit_shift))
        for start, length in _MEDIA_EXTENT.iter_unpack(header[0x120:0x160])
    )

    if not partitions[0][1]:
        raise ValueError('NCSD cartridge has no executable partition')

    for start, length in partitions:
        if length and (not start or start + length > min(size, media_size)):
            raise ValueError('NCSD partition extends beyond the cartridge image')

    executable = partitions[0][0]
    if _read_at(file, executable + 0x100, 4) != b'NCCH':
        raise ValueError('NCSD cartridge is missing its executable NCCH header')
    return partitions


def _validate_cxi(file: ROBinary) -> int:
    header = _read_at(file, 0, _NCCH_HEADER_SIZE)
    if header[0x100:0x104] != b'NCCH':
        raise ValueError('Expected an NCCH header')

    if not header[0x18d] & 0x02:
        raise ValueError('NCCH image is not executable (CXI)')

    unit_shift = header[0x18e]
    if unit_shift > 22:
        raise ValueError('Invalid NCCH media unit size')

    content_size = int.from_bytes(header[0x104:0x108], 'little') << (9 + unit_shift)
    if content_size < _NCCH_HEADER_SIZE or content_size > _size(file):
        raise ValueError('NCCH content size is invalid or truncated')
    return content_size


def _validate_3dsx(file: ROBinary) -> tuple[int, int, int]:
    size = _size(file)
    magic, header_size, reloc_hdr_size, _version, _flags, _code_size, _rodata_size, data_size, bss_size = _3DSX_HEADER.unpack(
        _read_at(file, 0, _3DSX_HEADER.size),
    )
    if magic != b'3DSX':
        raise ValueError('Expected a 3DSX header')
    if header_size < _3DSX_HEADER.size or header_size > size:
        raise ValueError('Invalid 3DSX header size')
    if reloc_hdr_size < 0x08:
        raise ValueError('Invalid 3DSX relocation header size')
    if bss_size > data_size:
        raise ValueError('3DSX BSS size exceeds data segment size')

    if header_size >= _3DSX_HEADER.size + _3DSX_EXT_HEADER.size:
        smdh_offset, smdh_size, fs_offset = _3DSX_EXT_HEADER.unpack(
            _read_at(file, _3DSX_HEADER.size, _3DSX_EXT_HEADER.size),
        )
        if smdh_size and (smdh_offset < header_size or smdh_offset + smdh_size > size):
            raise ValueError('Invalid 3DSX SMDH extent')
        if fs_offset and (fs_offset < header_size or fs_offset >= size):
            raise ValueError('Invalid 3DSX RomFS offset')
        return smdh_offset, smdh_size, fs_offset

    return 0, 0, 0


def _validate_cia(file: ROBinary) -> tuple[tuple[int, int], ...]:
    size = _size(file)
    header_size, cia_type, cia_version, cert_size, ticket_size, tmd_size, meta_size, content_size = _CIA_HEADER.unpack(
        _read_at(file, 0, _CIA_HEADER.size),
    )
    if header_size != _CIA_HEADER_SIZE or cia_type != 0 or cia_version != 0:
        raise ValueError('Expected a version 0 CIA header of size 0x2020')
    if not cert_size or not ticket_size or not tmd_size or not content_size:
        raise ValueError('CIA archive is missing required sections')

    cert_offset = _align64(header_size)
    ticket_offset = cert_offset + _align64(cert_size)
    tmd_offset = ticket_offset + _align64(ticket_size)
    content_offset = tmd_offset + _align64(tmd_size)
    meta_offset = content_offset + _align64(content_size)
    end = meta_offset + meta_size if meta_size else content_offset + content_size
    if end > size:
        raise ValueError('Truncated CIA archive')

    return (
        (0, header_size),
        (cert_offset, cert_size),
        (ticket_offset, ticket_size),
        (tmd_offset, tmd_size),
        (content_offset, content_size),
        (meta_offset, meta_size),
    )


def _ncch_filesystems(file: ROBinary, start: int, length: int, prefix: str = '') -> Iterator[ROMFSImage]:
    if length < _NCCH_HEADER_SIZE:
        return
    try:
        header = _read_at(file, start, _NCCH_HEADER_SIZE)
    except (OSError, ValueError):
        return
    if header[0x100:0x104] != b'NCCH' or not header[0x18f] & 0x04:
        return

    unit_shift = header[0x18e]
    if unit_shift > 22:
        return
    unit = 1 << (9 + unit_shift)
    content_size = int.from_bytes(header[0x104:0x108], 'little') * unit
    limit = min(length, content_size)
    for label, parser, offset in (('ExeFS', ExeFSImage, 0x1a0), ('RomFS', CTRRomFSImage, 0x1b0)):
        if label == 'RomFS' and header[0x18f] & 0x02:
            continue
        offset_units, size_units = _MEDIA_EXTENT.unpack_from(header, offset)
        section_start = offset_units * unit
        section_size = size_units * unit
        if not section_size or section_start < _NCCH_HEADER_SIZE or section_start + section_size > limit:
            continue
        name = f'{prefix}{label}'
        section = ROMFile(file=file, start=start + section_start, size=section_size, name=name)
        try:
            yield parser(section, name=name)
        except (OSError, ValueError):
            continue


def _cartridge_filesystems(file: ROBinary, partitions: tuple[tuple[int, int], ...]) -> Iterator[ROMFSImage]:
    for index, (start, length) in enumerate(partitions):
        yield from _ncch_filesystems(file, start, length, prefix=f'Partition {index} ')


class _Z3DSStream:
    '''Seekable decompressed Z3DS payload data. Callers sharing an instance must synchronize position changes and reads.'''

    __slots__ = ('__weakref__', '_cached_data', '_cached_index', '_compressed', '_decoded', '_file', '_position')

    def __init__(self: Self, file: ROBinary, image_type: bytes = b'NCSD') -> None:
        magic, actual_type, version, header_size, metadata_size, compressed_size, size = _Z3DS_HEADER.unpack(
            _read_at(file, 0, _Z3DS_HEADER.size),
        )
        if magic != b'Z3DS' or actual_type != image_type or version != 1:
            raise ValueError('Expected a version 1 Z3DS header')

        check_expanded_size(size)
        start = header_size + metadata_size
        end = start + compressed_size
        if header_size < _Z3DS_HEADER.size or end != _size(file) or compressed_size < _SEEK_HEADER.size + _SEEK_FOOTER.size:
            raise ValueError('Invalid Z3DS data extent')

        count, descriptor, footer_magic = _SEEK_FOOTER.unpack(_read_at(file, end - _SEEK_FOOTER.size, _SEEK_FOOTER.size))
        if footer_magic != _FOOTER_MAGIC or descriptor & 0x7c:
            raise ValueError('Invalid seekable Zstandard footer')

        # Zstandard validates checksums embedded in the frames themselves. The optional seek-table
        # checksum fields are skipped.
        entry_size = 12 if descriptor & 0x80 else 8
        table_size = entry_size * count + _SEEK_FOOTER.size
        table_start = end - table_size - _SEEK_HEADER.size
        if table_start < start or _SEEK_HEADER.unpack(_read_at(file, table_start, _SEEK_HEADER.size)) != (_SEEK_MAGIC, table_size):
            raise ValueError('Invalid seekable Zstandard table extent')

        table = _read_at(file, table_start + _SEEK_HEADER.size, entry_size * count)
        compressed = [start]
        decoded = [0]
        for offset in range(0, len(table), entry_size):
            packed, unpacked = _FRAME_ENTRY.unpack_from(table, offset)
            if not packed:
                raise ValueError('Empty compressed Z3DS frame')
            compressed.append(compressed[-1] + packed)
            decoded.append(decoded[-1] + unpacked)
            check_expanded_size(decoded[-1])

        if compressed[-1] != table_start or decoded[-1] != size:
            raise ValueError('Z3DS frame sizes disagree with the header')

        self._file = file
        self._compressed = tuple(compressed)
        self._decoded = tuple(decoded)
        self._position = 0
        self._cached_index = -1
        self._cached_data = b''

    def tell(self: Self) -> int:
        return self._position

    def seek(self: Self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence == io.SEEK_CUR:
            offset += self._position
        elif whence == io.SEEK_END:
            offset += self._decoded[-1]
        elif whence != io.SEEK_SET:
            raise ValueError(f'Invalid whence: {whence}')

        if offset < 0:
            raise ValueError('Negative seek position')
        self._position = offset
        return offset

    def _frame(self: Self, index: int) -> bytes:
        if self._cached_index != index:
            start = self._compressed[index]
            packed = _read_at(self._file, start, self._compressed[index + 1] - start)
            expected = self._decoded[index + 1] - self._decoded[index]
            decoder = ZstdDecompressor()
            try:
                data = decoder.decompress(packed, max_length=expected + 1)
            except ZstdError as exc:
                raise ValueError('Invalid Z3DS frame') from exc
            if len(data) != expected or not decoder.eof or decoder.unused_data:
                raise ValueError('Z3DS frame does not match its seek table entry')
            self._cached_data = data
            self._cached_index = index
        return self._cached_data

    def read(self: Self, size: int = -1) -> bytes:
        position = self._position
        end = self._decoded[-1] if size < 0 else min(position + size, self._decoded[-1])
        data = bytearray()
        while position < end:
            index = bisect_right(self._decoded, position) - 1
            frame_start = self._decoded[index]
            next_position = min(end, self._decoded[index + 1])
            data.extend(self._frame(index)[position - frame_start:next_position - frame_start])
            position = next_position
        self._position = position
        return bytes(data)


_ZCCIStream: Final = _Z3DSStream


def _to_z3ds(image_type: bytes, get_data: Callable[[ROM], ROMPart] = itemgetter('data')) -> Callable[[ROM, Path, ConversionOptions], None]:
    '''Return a converter function that compresses the data that `get_data` returns for a ROM.'''
    def _convert(source: ROM, target: Path, options: ConversionOptions) -> None:
        data = get_data(source)
        frame_size = cast(int, options.get('block-size', _FRAME_SIZE))
        parameters: dict[int, int] = {CompressionParameter.checksum_flag: 1}
        if 'compression-level' in options:
            parameters[CompressionParameter.compression_level] = cast(int, options['compression-level'])
        with new_output(target) as output:
            output.write(bytes(_Z3DS_HEADER.size))
            table = bytearray()
            with stream_lock(data):
                previous = data.tell()
                try:
                    data.seek(0)
                    while chunk := data.read(frame_size):
                        frame = compress(chunk, options=parameters)
                        output.write(frame)
                        table.extend(_FRAME_ENTRY.pack(len(frame), len(chunk)))
                    size = data.tell()
                finally:
                    data.seek(previous)

            output.write(_SEEK_HEADER.pack(_SEEK_MAGIC, len(table) + _SEEK_FOOTER.size))
            output.write(table)
            output.write(_SEEK_FOOTER.pack(len(table) // _FRAME_ENTRY.size, 0, _FOOTER_MAGIC))
            compressed_size = output.tell() - _Z3DS_HEADER.size
            output.seek(0)
            output.write(_Z3DS_HEADER.pack(b'Z3DS', image_type, 1, _Z3DS_HEADER.size, 0, compressed_size, size))

    return _convert


def _check_options(options: ConversionOptions) -> None:
    check_compression_level(options, {'zstd': (1, 22)})
    size = cast(int, options.get('block-size', _FRAME_SIZE))
    if not 0 < size <= _MAX_FRAME_SIZE or size & (size - 1):
        raise ValueError(f'The Z3DS block size must be a power of two of at most {_MAX_FRAME_SIZE} bytes, not {size}')


_Z3DS_OPTIONS: Final = frozendict({
    'compression': ConversionOption(type=str, default='zstd', doc='Compression algorithm.', choices=('zstd',)),
    'compression-level': ConversionOption(type=int, doc='Compression level, from 1 to 22. Defaults to that of Zstandard, which is 3.'),
    'block-size': ConversionOption(
        type=int,
        doc=(
            'Size in bytes of the parts of the image that are compressed independently, which must be a power of two of at most '
            '1 GiB. Defaults to 256 KiB.'
        ),
    ),
})


def _z3ds_converter(converters: Mapping[str, Callable[[ROM, Path, ConversionOptions], None]]) -> ROMConverter:
    return ROMConverter(converters, _Z3DS_OPTIONS, _check_options)


def _from_z3ds(label: str, part: str = 'data') -> Callable[[ROM, Path], None]:
    '''Return a converter function that copies a part of a ROM, which `label` describes in errors.'''
    def _convert(source: ROM, target: Path) -> None:
        data = source[part]
        try:
            with new_output(target) as output, stream_lock(data):
                previous = data.tell()
                try:
                    copy_file_data(data, output)
                finally:
                    data.seek(previous)
        except ValueError as exc:
            raise InvalidFormat(f'Cannot decode {label}: {exc}') from exc

    return _convert


def _try_unwrap_z3ds(file: ROBinary, image_type: bytes) -> ROBinary | None:
    try:
        return _Z3DSStream(file, image_type)
    except (FRITException, OSError, ValueError):
        return None


def _validate_bundle(
    file: ROBinary,
    *,
    primary_kind: str,
) -> tuple[str, ROBinary, tuple[tuple[int, int], ...] | int, tuple[ROMFile, ...]]:
    with stream_lock(file):
        previous = file.tell()
        try:
            file.seek(0)
            try:
                with tarfile.open(fileobj=cast('IO[bytes]', file), mode='r:') as archive:
                    members = archive.getmembers()
            except (tarfile.TarError, OSError, ValueError, EOFError) as exc:
                raise ValueError(f'Not a valid uncompressed TAR archive: {exc}') from exc
        finally:
            file.seek(previous)

    primary_name: str | None = None
    primary_data: ROBinary | None = None
    primary_meta: tuple[tuple[int, int], ...] | int | None = None
    extras: list[ROMFile] = []

    for member in members:
        if member.isdir():
            continue
        if not member.isfile():
            raise ValueError(f'Unsupported TAR member type in bundle: {member.name}')

        view = ROMFile(file=file, start=member.offset_data, size=member.size, name=member.name)

        # Check if this member is a primary image (CCI/ZCCI or CXI/ZCXI).
        matched_primary = False
        if primary_kind == 'cci':
            candidate = _try_unwrap_z3ds(view, b'NCSD') or view
            try:
                partitions = _validate_ncsd(candidate)
            except (FRITException, OSError, ValueError):
                pass
            else:
                if primary_data is not None:
                    raise ValueError('Bundle contains multiple primary CCI images')
                primary_name = member.name
                primary_data = candidate
                primary_meta = partitions
                matched_primary = True
        else:
            candidate = _try_unwrap_z3ds(view, b'NCCH') or view
            try:
                content_size = _validate_cxi(candidate)
            except (FRITException, OSError, ValueError):
                pass
            else:
                if primary_data is not None:
                    raise ValueError('Bundle contains multiple primary CXI images')
                primary_name = member.name
                primary_data = candidate
                primary_meta = content_size
                matched_primary = True

        if matched_primary:
            continue

        # Otherwise it must be a CIA or ZCIA member.
        cia_candidate = _try_unwrap_z3ds(view, b'CIA\0') or view
        try:
            _validate_cia(cia_candidate)
        except (FRITException, OSError, ValueError) as exc:
            raise ValueError(f'Bundle member {member.name!r} is not a valid CIA/ZCIA image') from exc
        extras.append(view)

    if primary_data is None or primary_name is None or primary_meta is None:
        raise ValueError(f'Bundle does not contain a primary {primary_kind.upper()} image')

    return primary_name, primary_data, primary_meta, tuple(extras)


class _N3DSBase(ROM, base=True):
    '''Common handling for Nintendo 3DS formats with optional Z3DS unwrapping.'''

    __slots__ = ()

    _SKIP_CONTAINERS: ClassVar[frozenset[str]] = frozenset()

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = (), **kwargs: Any) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)
        effective_skip = frozenset(skip_container_formats) | self._SKIP_CONTAINERS
        try:
            opened = open_file(path, skip_container_formats=effective_skip)
            try:
                data = self._load(opened.file)
                self._parts['raw'] = ROMFile(file=opened.unpatched_file, name=path.name)
                self._populate_parts(data)
            except BaseException:
                opened.close()
                raise
        except (FRITException, OSError, ValueError) as exc:
            raise InvalidFormat(f'{path} is not a valid {self.META.name}: {exc}') from exc

    @classmethod
    def _load(cls: type[_N3DSBase], file: ROBinary) -> ROBinary:
        return file

    @classmethod
    def _validate(cls: type[_N3DSBase], data: ROBinary) -> Any:
        raise NotImplementedError

    def _populate_parts(self: Self, data: ROBinary) -> None:
        raise NotImplementedError

    @classmethod
    def _match_format(
        cls: type[_N3DSBase],
        file: Path | FileObjectInfo,
        *args: Any,
        skip_container_formats: Collection[str] = (),
        ignore_extensions: bool = False,
        **kwargs: Any,
    ) -> FormatMatch:
        effective_skip = frozenset(skip_container_formats) | cls._SKIP_CONTAINERS
        match = super()._match_format(file, skip_container_formats=effective_skip, ignore_extensions=ignore_extensions)
        if match is FormatMatch.UNDETECTABLE:
            return match

        try:
            if isinstance(file, Path):
                with open_file(file, skip_container_formats=effective_skip) as opened:
                    cls._validate(cls._load(opened.file))
            else:
                cls._validate(cls._load(file.file))
        except (FRITException, OSError, ValueError):
            return FormatMatch.BAD_STRUCTURE

        return FormatMatch.FULL_MATCH if match is FormatMatch.EXTENSION_MATCH else FormatMatch.STRUCTURE_MATCH

    @property
    def _hash_data(self: Self) -> ROMPart:
        return self._parts['data']

    @property
    def _whole_hash_data(self: Self) -> ROMPart:
        return self._parts['data']


class _Cartridge(_N3DSBase, base=True):
    '''Common handling for the stored file and the decoded NCSD image.'''

    __slots__ = ()

    @classmethod
    def _validate(cls: type[_Cartridge], data: ROBinary) -> tuple[tuple[int, int], ...]:
        return _validate_ncsd(data)

    def _populate_parts(self: Self, data: ROBinary) -> None:
        partitions = _validate_ncsd(data)
        self._parts['data'] = ROMFile(file=data, name='ROM data')
        for index, filesystem in enumerate(_cartridge_filesystems(data, partitions)):
            self._parts[f'fs{index}'] = filesystem


class _CXI(_N3DSBase, base=True):
    '''Common handling for standalone executable NCCH (CXI) images.'''

    __slots__ = ()

    @classmethod
    def _validate(cls: type[_CXI], data: ROBinary) -> int:
        return _validate_cxi(data)

    def _populate_parts(self: Self, data: ROBinary) -> None:
        content_size = _validate_cxi(data)
        self._parts['data'] = ROMFile(file=data, name='ROM data')
        for index, filesystem in enumerate(_ncch_filesystems(data, 0, content_size)):
            self._parts[f'fs{index}'] = filesystem


class _3DSX(_N3DSBase, base=True):
    '''Common handling for Nintendo 3DS homebrew 3DSX executables.'''

    __slots__ = ()

    @classmethod
    def _validate(cls: type[_3DSX], data: ROBinary) -> tuple[int, int, int]:
        return _validate_3dsx(data)

    def _populate_parts(self: Self, data: ROBinary) -> None:
        smdh_offset, smdh_size, fs_offset = _validate_3dsx(data)
        self._parts['data'] = ROMFile(file=data, name='ROM data')
        if smdh_size:
            self._parts['smdh'] = ROMFile(file=data, start=smdh_offset, size=smdh_size, name='SMDH')
        if fs_offset:
            size = _size(data)
            section = ROMFile(file=data, start=fs_offset, size=size - fs_offset, name='RomFS')
            try:
                self._parts['fs0'] = CTRRomFSImage(section, name='RomFS')
            except (OSError, ValueError):
                pass


class _CIA(_N3DSBase, base=True):
    '''Common handling for Nintendo 3DS CIA distribution archives.

       Decryption of encrypted CIA content is not yet implemented and is planned for a future version.
       Unencrypted archive sections (header, certificate chain, ticket, TMD, content data, and optional
       metadata) are exposed directly, and filesystems are exposed when the content is an unencrypted NCCH.'''

    __slots__ = ()

    @classmethod
    def _validate(cls: type[_CIA], data: ROBinary) -> tuple[tuple[int, int], ...]:
        return _validate_cia(data)

    def _populate_parts(self: Self, data: ROBinary) -> None:
        (
            (header_offset, header_size),
            (cert_offset, cert_size),
            (ticket_offset, ticket_size),
            (tmd_offset, tmd_size),
            (content_offset, content_size),
            (meta_offset, meta_size),
        ) = _validate_cia(data)
        self._parts['data'] = ROMFile(file=data, name='ROM data')
        self._parts['header'] = ROMFile(file=data, start=header_offset, size=header_size, name='CIA Header')
        self._parts['cert'] = ROMFile(file=data, start=cert_offset, size=cert_size, name='Certificate Chain')
        self._parts['ticket'] = ROMFile(file=data, start=ticket_offset, size=ticket_size, name='Ticket')
        self._parts['tmd'] = ROMFile(file=data, start=tmd_offset, size=tmd_size, name='Title Metadata (TMD)')
        self._parts['content'] = ROMFile(file=data, start=content_offset, size=content_size, name='Content Data')
        if meta_size:
            self._parts['meta'] = ROMFile(file=data, start=meta_offset, size=meta_size, name='Metadata')
        for index, filesystem in enumerate(_ncch_filesystems(data, content_offset, content_size)):
            self._parts[f'fs{index}'] = filesystem


class _Bundle(_N3DSBase, base=True):
    '''Common handling for Azahar TAR-based application bundles (BCCI and BCXI).'''

    __slots__ = ()

    _SKIP_CONTAINERS: ClassVar[frozenset[str]] = frozenset({'tar'})
    _PRIMARY_KIND: ClassVar[str] = ''

    @classmethod
    def _validate(cls: type[_Bundle], data: ROBinary) -> tuple[str, ROBinary, tuple[tuple[int, int], ...] | int, tuple[ROMFile, ...]]:
        return _validate_bundle(data, primary_kind=cls._PRIMARY_KIND)

    def _populate_parts(self: Self, data: ROBinary) -> None:
        primary_name, primary_data, primary_meta, extras = _validate_bundle(data, primary_kind=self._PRIMARY_KIND)
        self._parts['data'] = ROMFile(file=primary_data, name=primary_name)
        if isinstance(primary_meta, tuple):
            filesystems = _cartridge_filesystems(primary_data, primary_meta)
        else:
            filesystems = _ncch_filesystems(primary_data, 0, primary_meta)
        for index, filesystem in enumerate(filesystems):
            self._parts[f'fs{index}'] = filesystem
        for index, extra in enumerate(extras):
            self._parts[f'cia{index}'] = extra


def _libretro_product_code(file: ROBinary) -> str | None:
    '''Read the product code the way RetroArch's detect_3ds_game() does, or return None if it would find none.'''
    try:
        header = _read_at(file, 0, _NCCH_HEADER_SIZE)
        if header[0x100:0x104] == b'NCSD':
            ncch = int.from_bytes(header[0x120:0x124], 'little') << (9 + header[0x18e])
            if header[0x18e] > 15 or not ncch:
                return None
            header = _read_at(file, ncch, _NCCH_HEADER_SIZE)
    except ValueError:
        return None

    if header[0x100:0x104] != b'NCCH':
        return None

    code = header[0x150:0x160].split(b'\0', 1)[0]
    if not code or any(byte <= 0x20 or byte > 0x7e for byte in code):
        return None
    return code.decode('ascii')


class LibRetro3DSID(
    DeferredHash,
    name='Product code, or CRC32 of the file',
):
    '''Deferred hash for the libretro playlist ID of a 3DS image.

       RetroArch's database scanner identifies `.3ds`, `.cci`, and `.cxi` files by the product code in the header
       of their executable NCCH partition, recorded as `<product code>|serial`. Files with no readable product code, and
       files with other extensions, such as Z3DS images, are identified by the CRC32 of the file as stored,
       recorded as `<CRC32>|crc` with the CRC32 written as 8 uppercase hexadecimal digits.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        data = rom['raw']
        with preserve_stream_position(data):
            if rom.path.suffix.lower() in {'.3ds', '.cci', '.cxi'} and (code := _libretro_product_code(data)) is not None:
                self.__value = f'{code}|serial'
                return

            crc = 0
            data.seek(0)
            while block := data.read(0x10_0000):
                crc = zlib.crc32(block, crc)

        self.__value = f'{crc:08X}|crc'

    @property
    def value(self: Self) -> str:
        return self.__value


# The largest full size of a cartridge image that a footer of Rom Weaver may state.
_MAX_CARTRIDGE_SIZE: Final = 8 * 1024 * 1024 * 1024


def _read_cartridge_footer(file: ROBinary) -> Footer | None:
    '''Return the footer that Rom Weaver added to an uncompressed cartridge image, or None if it has no valid one.'''
    return read_footer(file, _MAX_CARTRIDGE_SIZE)


def _without_footer(file: ROBinary, footer: Footer) -> TrimmedPart:
    '''Return the data of an uncompressed cartridge image before its footer.'''
    return TrimmedPart(ROMFile(file=file, name='ROM data'), footer)


class _UntrimmedCartridge(_Cartridge, base=True):
    '''Common handling for cartridge images that do not end with the footer of Rom Weaver.'''

    __slots__ = ()

    @classmethod
    def _validate(cls: type[_UntrimmedCartridge], data: ROBinary) -> tuple[tuple[int, int], ...]:
        partitions = super()._validate(data)

        if (footer := _read_cartridge_footer(data)) is not None:
            try:
                _validate_ncsd(_without_footer(data, footer))
            except ValueError:
                # What looks like a footer is part of the last partition.
                return partitions

            raise ValueError('The image was trimmed by Rom Weaver')

        return partitions


class _RomWeaverCartridge(RomWeaverROM, _Cartridge, base=True):
    '''Common handling for cartridge images that Rom Weaver trimmed, and that end with its footer.

       The `uncompressed` part is the image with the footer, the `trimmed`
       part the image without it, and the `data` part the full dump.'''

    __slots__ = ()

    @classmethod
    def _split(cls: type[_RomWeaverCartridge], data: ROBinary) -> TrimmedPart:
        footer = _read_cartridge_footer(data)
        if footer is None:
            raise ValueError('The image does not end with a valid footer of Rom Weaver')
        return _without_footer(data, footer)

    @classmethod
    def _validate(cls: type[_RomWeaverCartridge], data: ROBinary) -> tuple[tuple[int, int], ...]:
        # The header is checked first, as reading the end of a compressed file can take long.
        _validate_ncsd(data)
        return _validate_ncsd(cls._split(data))

    @classmethod
    def _cut(cls: type[_RomWeaverCartridge], rom: ROM, data: ROMPart) -> int:
        try:
            return max(start + length for start, length in _validate_ncsd(data) if length)
        except ValueError as exc:
            raise InvalidFormat(f'Cannot trim {rom.path}: {exc}') from exc

    def _uncompressed_part(self: Self, data: ROBinary) -> ROMPart:
        return self._parts['raw']

    def _populate_parts(self: Self, data: ROBinary) -> None:
        trimmed = self._split(data)
        partitions = _validate_ncsd(trimmed)
        self._parts['uncompressed'] = self._uncompressed_part(data)
        self._parts['trimmed'] = trimmed
        self._parts['data'] = full_part(trimmed)
        for index, filesystem in enumerate(_cartridge_filesystems(trimmed, partitions)):
            self._parts[f'fs{index}'] = filesystem

    @property
    def _hash_data(self: Self) -> ROMPart:
        return self._parts['uncompressed']

    @property
    def _whole_hash_data(self: Self) -> ROMPart:
        return self._parts['uncompressed']

    @property
    def match_views(self: Self) -> tuple[ROMView, ...]:
        '''The stored file, as described for ROM. The full dump is not a view, as it is only a candidate for matching.'''
        raw = self._parts['raw']
        return (ROMView(name=raw.name, role=ROMViewRole.STORED, data=raw, part='raw', path=self._stored_path(raw)),)


def _declared_size(rom: ROM) -> int:
    '''Return the size of the cartridge that the header of a cartridge image states.'''
    return _ncsd_media_size(_read_at(rom['data'], 0, _NCSD_HEADER_SIZE))


# Full dumps of 3DS cartridges have 128 MiB to 4 GiB, always a power of two.
_CARTRIDGE_SIZES: Final = tuple(1 << shift for shift in range(27, 33))


class Nintendo3DSCCI(
    _UntrimmedCartridge,
    name='Nintendo 3DS Cartridge Dump (CCI)',
    id=_CCI_ID,
    file_extensions=frozenset({'.cci', '.3ds'}),
    preferred_extension='.cci',
    platform=Platform.NINTENDO_3DS,
    media_types=(ROMMedia.CARTRIDGE,),
    ra_hash=RANotSupported,
    lr_crc=LibRetro3DSID,
    supports_softpatching=False,
    converter=ROMConverter({
        _CCI_TRIMMED_ID: _from_z3ds('CCI'),
        _ZCCI_ID: _from_z3ds('ZCCI'),
        _ZCCI_TRIMMED_ID: _from_z3ds('ZCCI'),
    }),
    trimming=TrimRules(sizes=_CARTRIDGE_SIZES, declared_size=_declared_size),
):
    '''An uncompressed NCSD cartridge image.'''

    __slots__ = ()


class Nintendo3DSCCIRomWeaver(
    _RomWeaverCartridge,
    name='Nintendo 3DS Cartridge Dump (CCI) (Trimmed by Rom Weaver)',
    id=_CCI_TRIMMED_ID,
    aliases=frozenset({f'{_CCI_ID}-rwt'}),
    file_extensions=frozenset({'.cci', '.3ds'}),
    preferred_extension='.cci',
    platform=Platform.NINTENDO_3DS,
    media_types=(ROMMedia.CARTRIDGE,),
    ra_hash=RANotSupported,
    lr_crc=LibRetro3DSID,
    supports_softpatching=False,
    trimming=TrimRules(sizes=_CARTRIDGE_SIZES, part='trimmed', part_format=_CCI_ID),
    converter=ROMConverter({
        _CCI_ID: convert_trim(_CCI_TRIMMED_ID),
        _ZCCI_ID: convert_trim(_CCI_TRIMMED_ID),
        _ZCCI_TRIMMED_ID: _from_z3ds('ZCCI', 'uncompressed'),
    }),
):
    '''An uncompressed NCSD cartridge image that Rom Weaver trimmed, and that ends with its footer.'''

    __slots__ = ()


def _uncompressed(rom: ROM, ending: str, part: str = 'data', /) -> CanonicalData:
    '''Return the canonical data of a ROM in a Z3DS wrapper, whose reader checks the size of the uncompressed file.'''
    view = next(view for view in rom.match_views if view.part == part)
    return CanonicalData(files=(CanonicalFile(view=view, ending=ending),))


class Nintendo3DSZCCI(
    _UntrimmedCartridge,
    name='Nintendo 3DS Cartridge Dump (ZCCI)',
    id=_ZCCI_ID,
    file_extensions=frozenset({'.zcci', '.z3ds'}),
    preferred_extension='.zcci',
    platform=Platform.NINTENDO_3DS,
    media_types=(ROMMedia.CARTRIDGE,),
    ra_hash=RANotSupported,
    lr_crc=LibRetro3DSID,
    supports_softpatching=False,
    converter=_z3ds_converter({
        _CCI_ID: _to_z3ds(b'NCSD'),
        _CCI_TRIMMED_ID: _to_z3ds(b'NCSD'),
        _ZCCI_TRIMMED_ID: _to_z3ds(b'NCSD'),
    }),
    trimming=TrimRules(
        sizes=_CARTRIDGE_SIZES,
        declared_size=_declared_size,
        part='data',
        part_format=_CCI_ID,
        derivations=frozenset({ViewDerivation.DECOMPRESSED}),
    ),
):
    '''An NCSD cartridge image stored in an Azahar Z3DS wrapper.'''

    __slots__ = ()

    _DATA_DERIVATION = ViewDerivation.DECOMPRESSED

    @property
    def canonical_data(self: Self) -> CanonicalData | None:
        '''The uncompressed file, as described for ROM.'''
        return _uncompressed(self, '.cci')

    @classmethod
    def _load(cls: type[Nintendo3DSZCCI], file: ROBinary) -> ROBinary:
        return _Z3DSStream(file, b'NCSD')


def _trimmed_cartridge(rom: ROM) -> ROMPart:
    '''Return the data of a cartridge image without its padding, but with the footer of Rom Weaver.'''
    return Nintendo3DSZCCIRomWeaver.trim(rom)


class Nintendo3DSZCCIRomWeaver(
    _RomWeaverCartridge,
    name='Nintendo 3DS Cartridge Dump (ZCCI) (Trimmed by Rom Weaver)',
    id=_ZCCI_TRIMMED_ID,
    aliases=frozenset({f'{_ZCCI_ID}-rwt'}),
    file_extensions=frozenset({'.zcci', '.z3ds'}),
    preferred_extension='.zcci',
    platform=Platform.NINTENDO_3DS,
    media_types=(ROMMedia.CARTRIDGE,),
    ra_hash=RANotSupported,
    lr_crc=LibRetro3DSID,
    supports_softpatching=False,
    trimming=TrimRules(
        sizes=_CARTRIDGE_SIZES,
        part='trimmed',
        part_format=_CCI_ID,
        derivations=frozenset({ViewDerivation.DECOMPRESSED}),
    ),
    converter=_z3ds_converter({
        _CCI_ID: _to_z3ds(b'NCSD', _trimmed_cartridge),
        _CCI_TRIMMED_ID: _to_z3ds(b'NCSD', itemgetter('uncompressed')),
        _ZCCI_ID: _to_z3ds(b'NCSD', _trimmed_cartridge),
    }),
):
    '''An NCSD cartridge image that Rom Weaver trimmed, stored in an Azahar Z3DS wrapper. The footer is part of the compressed data.'''

    __slots__ = ()

    @property
    def match_views(self: Self) -> tuple[ROMView, ...]:
        '''The stored file and the uncompressed image with the footer, as described for ROM.'''
        data = self._parts['uncompressed']
        derivations = frozenset({ViewDerivation.DECOMPRESSED})
        return (
            *super().match_views,
            ROMView(name=data.name, role=ROMViewRole.DERIVED, data=data, part='uncompressed', derivations=derivations),
        )

    @property
    def canonical_data(self: Self) -> CanonicalData | None:
        '''The uncompressed file with the footer, as described for ROM.'''
        return _uncompressed(self, '.cci', 'uncompressed')

    @classmethod
    def _load(cls: type[Nintendo3DSZCCIRomWeaver], file: ROBinary) -> ROBinary:
        return _Z3DSStream(file, b'NCSD')

    def _uncompressed_part(self: Self, data: ROBinary) -> ROMPart:
        return ROMFile(file=data, name='ROM data')


class Nintendo3DSCXI(
    _CXI,
    name='Nintendo 3DS Executable Content (CXI)',
    id=_CXI_ID,
    file_extensions=frozenset({'.cxi', '.app'}),
    preferred_extension='.cxi',
    platform=Platform.NINTENDO_3DS,
    media_types=(ROMMedia.DIGITAL_FILE,),
    ra_hash=RANotSupported,
    lr_crc=LibRetro3DSID,
    supports_softpatching=False,
    converter=ROMConverter({_ZCXI_ID: _from_z3ds('ZCXI')}),
):
    '''A standalone executable NCCH (CXI) image.'''

    __slots__ = ()


class Nintendo3DSZCXI(
    _CXI,
    name='Nintendo 3DS Executable Content (ZCXI)',
    id=_ZCXI_ID,
    file_extensions=frozenset({'.zcxi'}),
    platform=Platform.NINTENDO_3DS,
    media_types=(ROMMedia.DIGITAL_FILE,),
    ra_hash=RANotSupported,
    lr_crc=LibRetro3DSID,
    supports_softpatching=False,
    converter=_z3ds_converter({_CXI_ID: _to_z3ds(b'NCCH')}),
):
    '''A standalone executable NCCH (CXI) image stored in an Azahar Z3DS wrapper.'''

    __slots__ = ()

    _DATA_DERIVATION = ViewDerivation.DECOMPRESSED

    @property
    def canonical_data(self: Self) -> CanonicalData | None:
        '''The uncompressed file, as described for ROM.'''
        return _uncompressed(self, '.cxi')

    @classmethod
    def _load(cls: type[Nintendo3DSZCXI], file: ROBinary) -> ROBinary:
        return _Z3DSStream(file, b'NCCH')


class Nintendo3DS3DSX(
    _3DSX,
    name='Nintendo 3DS Homebrew Executable (3DSX)',
    id=_3DSX_ID,
    file_extensions=frozenset({'.3dsx'}),
    platform=Platform.NINTENDO_3DS,
    media_types=(ROMMedia.DIGITAL_FILE,),
    ra_hash=RANotSupported,
    lr_crc=LibRetro3DSID,
    supports_softpatching=False,
    converter=ROMConverter({_Z3DSX_ID: _from_z3ds('Z3DSX')}),
):
    '''A relocatable Nintendo 3DS homebrew executable in 3DSX format.'''

    __slots__ = ()


class Nintendo3DSZ3DSX(
    _3DSX,
    name='Nintendo 3DS Homebrew Executable (Z3DSX)',
    id=_Z3DSX_ID,
    file_extensions=frozenset({'.z3dsx'}),
    platform=Platform.NINTENDO_3DS,
    media_types=(ROMMedia.DIGITAL_FILE,),
    ra_hash=RANotSupported,
    lr_crc=LibRetro3DSID,
    supports_softpatching=False,
    converter=_z3ds_converter({_3DSX_ID: _to_z3ds(b'3DSX')}),
):
    '''A 3DSX homebrew executable stored in an Azahar Z3DS wrapper.'''

    __slots__ = ()

    _DATA_DERIVATION = ViewDerivation.DECOMPRESSED

    @property
    def canonical_data(self: Self) -> CanonicalData | None:
        '''The uncompressed file, as described for ROM.'''
        return _uncompressed(self, '.3dsx')

    @classmethod
    def _load(cls: type[Nintendo3DSZ3DSX], file: ROBinary) -> ROBinary:
        return _Z3DSStream(file, b'3DSX')


class Nintendo3DSCIA(
    _CIA,
    name='Nintendo 3DS Distribution Archive (CIA)',
    id=_CIA_ID,
    priority=PRIORITY_DIRECTORY,
    file_extensions=frozenset({'.cia'}),
    platform=Platform.NINTENDO_3DS,
    media_types=(ROMMedia.DIGITAL_ARCHIVE,),
    ra_hash=RANotSupported,
    lr_crc=LibRetro3DSID,
    supports_softpatching=False,
    converter=ROMConverter({_ZCIA_ID: _from_z3ds('ZCIA')}),
):
    '''A CTR Importable Archive (CIA).

       Decryption of encrypted CIA content is not implemented in this version and is planned for a future version.'''

    __slots__ = ()


class Nintendo3DSZCIA(
    _CIA,
    name='Nintendo 3DS Distribution Archive (ZCIA)',
    id=_ZCIA_ID,
    priority=PRIORITY_DIRECTORY,
    file_extensions=frozenset({'.zcia'}),
    platform=Platform.NINTENDO_3DS,
    media_types=(ROMMedia.DIGITAL_ARCHIVE,),
    ra_hash=RANotSupported,
    lr_crc=LibRetro3DSID,
    supports_softpatching=False,
    converter=_z3ds_converter({_CIA_ID: _to_z3ds(b'CIA\0')}),
):
    '''A CTR Importable Archive (CIA) stored in an Azahar Z3DS wrapper.

       Decryption of encrypted CIA content is not implemented in this version and is planned for a future version.'''

    __slots__ = ()

    _DATA_DERIVATION = ViewDerivation.DECOMPRESSED

    @property
    def canonical_data(self: Self) -> CanonicalData | None:
        '''The uncompressed file, as described for ROM.'''
        return _uncompressed(self, '.cia')

    @classmethod
    def _load(cls: type[Nintendo3DSZCIA], file: ROBinary) -> ROBinary:
        return _Z3DSStream(file, b'CIA\0')


class Nintendo3DSBCCI(
    _Bundle,
    name='Nintendo 3DS Application Bundle (BCCI)',
    id=_BCCI_ID,
    priority=PRIORITY_DIRECTORY,
    file_extensions=frozenset({'.bcci'}),
    platform=Platform.NINTENDO_3DS,
    media_types=(ROMMedia.DIGITAL_ARCHIVE,),
    ra_hash=RANotSupported,
    lr_crc=LibRetro3DSID,
    supports_softpatching=False,
):
    '''An Azahar BCCI application bundle containing a CCI/ZCCI image and optional CIA/ZCIA members.'''

    __slots__ = ()

    _PRIMARY_KIND: ClassVar[str] = 'cci'


class Nintendo3DSBCXI(
    _Bundle,
    name='Nintendo 3DS Application Bundle (BCXI)',
    id=_BCXI_ID,
    priority=PRIORITY_DIRECTORY,
    file_extensions=frozenset({'.bcxi'}),
    platform=Platform.NINTENDO_3DS,
    media_types=(ROMMedia.DIGITAL_ARCHIVE,),
    ra_hash=RANotSupported,
    lr_crc=LibRetro3DSID,
    supports_softpatching=False,
):
    '''An Azahar BCXI application bundle containing a CXI/ZCXI image and optional CIA/ZCIA members.'''

    __slots__ = ()

    _PRIMARY_KIND: ClassVar[str] = 'cxi'


FORMATS: Final = (
    Nintendo3DSCCI,
    Nintendo3DSCCIRomWeaver,
    Nintendo3DSZCCI,
    Nintendo3DSZCCIRomWeaver,
    Nintendo3DSCXI,
    Nintendo3DSZCXI,
    Nintendo3DS3DSX,
    Nintendo3DSZ3DSX,
    Nintendo3DSCIA,
    Nintendo3DSZCIA,
    Nintendo3DSBCCI,
    Nintendo3DSBCXI,
)
