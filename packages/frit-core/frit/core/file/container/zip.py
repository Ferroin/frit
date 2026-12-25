# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container plugins for ZIP archives.

   ZIP archives are read and written by the Zip class, which uses
   Python’s zipfile module. It can write three types of archive,
   selected by its `type` creation flag:

   - `torrentzip` (the default): deterministic TorrentZip archives, which
     are compressed with deflate.
   - `rvzstd`: deterministic RVZSTD archives, which are compressed with
     zstd.
   - `zip`: regular ZIP archives written by Python’s zipfile module.

   The deterministic types are only supported when the optional
   frit.native.zip package is installed. Without it, they are rejected
   as invalid flag values, and `zip` is the default instead. See
   frit.core.file.container._torrentzip for their details.

   Self-extracting ZIP archives are read by the read-only ZipSFX class.'''

import struct
import zipfile

from typing import TYPE_CHECKING, ClassVar, Final, Self, cast
lazy from functools import partial
lazy from threading import RLock
lazy from zipfile import BadZipFile

from ._sfx import SFXArchive
from ..node import Archive, CreateFlag, WritableArchive
from ...types.format import PRIORITY_DIRECTORY
lazy from ._sfx import find_archive
lazy from ._torrentzip import RVZSTD, TORRENTZIP, TorrentZipWriter, available as deterministic_available, has_torrentzip_comment
lazy from ._volumes import VolumeFile, numbered_paths
lazy from ..expansion import open_zip_entry
lazy from ..sequential import SpooledSequentialFile
lazy from ...rom.hash import CRC32, ContainerHash, RecordedDigest, update_hashes
lazy from ...util import copy_file_data, note_read_errors, open_shared, record_path_dependency

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
    from pathlib import Path
    from typing import IO, Literal
    from zipfile import ZipInfo

    from ..node import CreateFlagValue, CreateProgress, MemberOpener
    from ...types.file import ROBinary, ROBinaryFile


# Translate PKWARE ZIP disk addresses for Python's ZIP reader.

_END: Final = b'PK\x05\x06'
_END64: Final = b'PK\x06\x06'
_LOCATOR: Final = b'PK\x06\x07'


def _end_record(path: Path) -> tuple[int, bytes] | None:
    with open_shared(path) as source:
        size = source.seek(0, 2)
        start = max(0, size - 65_535 - 22)
        source.seek(start)
        tail = source.read()
    end = len(tail)
    while (end := tail.rfind(_END, 0, end)) >= 0:
        if len(tail) - end >= 22 and len(tail) - end - 22 == int.from_bytes(tail[end + 20:end + 22], 'little'):
            return start + end, tail[end:]
    return None


def open_volumes(path: Path) -> VolumeFile | None:
    '''Open numbered byte splits or normalize the end records of a spanned ZIP.'''
    if path.name.lower().endswith('.zip.001'):
        return VolumeFile(numbered_paths(path))
    end_record = _end_record(path)
    if end_record is None:
        return None
    end, record = end_record
    disk, cd_disk, _, entries, cd_size, cd_offset = struct.unpack_from('<4H2I', record, 4)
    locator = b''
    if end >= 20:
        with open_shared(path) as source:
            source.seek(end - 20)
            locator = source.read(20)
    if locator.startswith(_LOCATOR):
        end_disk, end_offset, disks = struct.unpack_from('<IQI', locator, 4)
        if disks == 1 and end_disk == 0 and disk in (0, 0xffff):
            return None
        if disks < 2 or disk not in (disks - 1, 0xffff):
            raise BadZipFile('Invalid ZIP64 volume count')
        disk = disks - 1
    elif disk == 0:
        return None

    # The final disk index comes from the archive, but the filenames come only from the supplied path.
    paths = []
    stem = path.stem
    with note_read_errors():
        names = {sibling.name.lower(): sibling for sibling in sorted(path.parent.iterdir())}
    for number in range(1, disk + 1):
        name = f'{stem}.z{number:02d}'
        volume = path.with_name(name)
        record_path_dependency(volume)
        if not volume.is_file():
            record_path_dependency(path.parent)
            volume = names.get(name.lower(), volume)
            record_path_dependency(volume)
        if not volume.is_file():
            raise BadZipFile(f'Missing ZIP volume {name}')
        paths.append(volume)
    stream = VolumeFile((*paths, path))
    try:
        starts = stream.starts
        end += starts[-1]
        if locator.startswith(_LOCATOR):
            if end_disk >= len(starts):
                raise BadZipFile('Invalid ZIP64 end record disk')
            location = starts[end_disk] + end_offset
            stream.seek(location)
            raw = stream.read(56)
            if len(raw) != 56 or not raw.startswith(_END64):
                raise BadZipFile('Missing ZIP64 end record')
            length, _, _, last_disk, cd_disk, _, entries, cd_size, cd_offset = struct.unpack_from('<Q2H2I4Q', raw, 4)
            if last_disk != end_disk or location + 12 + length != end - 20:
                raise BadZipFile('Invalid ZIP64 end record')
            end = location
        if cd_disk >= len(starts):
            raise BadZipFile('Invalid ZIP central directory disk')
        directory = starts[cd_disk] + cd_offset
        if (cd_disk < disk and directory >= starts[cd_disk + 1]) or directory + cd_size != end:
            raise BadZipFile('Invalid ZIP central directory offset')
        # Give zipfile a single-disk end record with absolute offsets, then rebase
        # each local header using its own disk number after zipfile reads the directory.
        tail = (
            struct.pack('<4sQ2H2I4Q', _END64, 44, 45, 45, 0, 0, entries, entries, cd_size, directory)
            + struct.pack('<4sIQI', _LOCATOR, 0, end, 1)
            + struct.pack('<4s4H2IH', _END, 0, 0, 0xffff, 0xffff, 0xffff_ffff, 0xffff_ffff, len(record) - 22)
            + record[22:]
        )
        stream.replace_tail(end, tail)
    except BaseException:
        stream.close()
        raise
    return stream


def rebase_members(stream: VolumeFile, entries: Sequence[ZipInfo], directory: int) -> None:
    '''Translate each local header address and restore member overlap checks.'''
    starts = stream.starts
    if any(entry.volume == 0xffff for entry in entries):
        stream.seek(directory)
        for entry in entries:
            header = stream.read(46)
            name_size, extra_size, comment_size = struct.unpack_from('<3H', header, 28)
            stream.seek(name_size + extra_size + comment_size, 1)
            if entry.volume == 0xffff:
                # The disk field follows only the size and offset fields whose 32-bit values overflowed.
                fields = struct.unpack_from('<2I', header, 20) + struct.unpack_from('<I', header, 42)
                entry.volume = _zip64_disk(entry.extra, fields.count(0xffff_ffff) * 8)

    for entry in entries:
        if entry.volume >= len(starts):
            raise BadZipFile('Invalid ZIP member disk')
        start = starts[entry.volume]
        limit = starts[entry.volume + 1] if entry.volume + 1 < len(starts) else directory
        if entry.header_offset >= limit - start:
            raise BadZipFile('Invalid ZIP local header offset')
        entry.header_offset += start

    end = directory
    for entry in sorted(entries, key=lambda item: item.header_offset, reverse=True):
        setattr(entry, '_end_offset', end)
        end = entry.header_offset


def _zip64_disk(extra: bytes, offset: int) -> int:
    while len(extra) >= 4:
        kind, size = struct.unpack_from('<2H', extra)
        if kind == 1 and offset + 4 <= size <= len(extra) - 4:
            return int.from_bytes(extra[4 + offset:8 + offset], 'little')
        extra = extra[4 + size:]
    raise BadZipFile('Missing ZIP64 member disk')


class _LockedZipFile(zipfile.ZipFile):
    '''ZipFile subclass that serializes _fileRefCnt updates across open(), close(), and _fpclose().

       It closes the file it was given once nothing uses it, which ZipFile
       itself leaves to the caller.'''
    __slots__ = ('__ref_lock',)

    def __init__(self: Self, file: VolumeFile | IO[bytes], *, rebase: bool = False) -> None:
        self.__ref_lock = RLock()
        super().__init__(file, mode='r')
        if rebase and isinstance(file, VolumeFile):
            rebase_members(file, self.infolist(), getattr(self, 'start_dir'))

    def open(
        self: Self,
        name: str | zipfile.ZipInfo,
        mode: Literal['r', 'w'] = 'r',
        pwd: bytes | None = None,
        *,
        force_zip64: bool = False,
    ) -> IO[bytes]:
        with self.__ref_lock:
            return super().open(name, mode=mode, pwd=pwd, force_zip64=force_zip64)

    def close(self: Self) -> None:
        with self.__ref_lock:
            super().close()

    def _fpclose(self: Self, fp: IO[bytes]) -> None:
        with self.__ref_lock:
            cast('Callable[[zipfile.ZipFile, IO[bytes]], None]', getattr(zipfile.ZipFile, '_fpclose'))(self, fp)
            if getattr(self, '_fileRefCnt') == 0:
                fp.close()


class _ZipReader(Archive, base=True):
    '''Read ZIP archives with Python’s zipfile module.'''
    __slots__ = (
        '__members',
    )
    # ZipFile serializes access to the shared archive file internally.
    _HANDLE_THREAD_SAFE: ClassVar[bool] = True

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = frozenset()) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)

        with self._handle() as handle:
            self.__members = tuple(cast(zipfile.ZipFile, handle).namelist())

    def _open_handle(self: Self) -> zipfile.ZipFile:
        return self._reader(self.path)

    @staticmethod
    def _reader(path: Path) -> zipfile.ZipFile:
        source: VolumeFile | IO[bytes] | None = open_volumes(path)
        if source is None:
            # Open the file with shared delete access, so that it can be replaced while the archive is open.
            source = open_shared(path)
        try:
            return _LockedZipFile(source, rebase=path.suffix != '.001')
        except BaseException:
            source.close()
            raise

    @staticmethod
    def _close_handle(handle: object) -> None:
        cast(zipfile.ZipFile, handle).close()

    @property
    def members(self: Self) -> Sequence[str]:
        return self.__members

    def open_member(self: Self, member: str) -> ROBinaryFile:
        # Member streams keep their own reference to the archive file,
        # so they remain usable after the ZipFile itself is closed. They
        # decompress again from the start to seek backwards, so they are
        # wrapped to only be read sequentially.
        with self._handle() as handle:
            archive = cast(zipfile.ZipFile, handle)
            entry = archive.getinfo(member)
            return SpooledSequentialFile(open_zip_entry(archive, entry), entry.file_size)

    def member_recorded_size(self: Self, member: str) -> int | None:
        with self._handle() as handle:
            return cast(zipfile.ZipFile, handle).getinfo(member).file_size

    def member_digests(self: Self, member: str) -> Mapping[str, RecordedDigest]:
        with self._handle() as handle:
            checksum = f'{cast(zipfile.ZipFile, handle).getinfo(member).CRC:08x}'
        return {'crc32': RecordedDigest(type='crc32', value=checksum)}

    def member_hashes(self: Self, member: str) -> Mapping[str, ContainerHash]:
        with self._handle() as handle:
            archive = cast(zipfile.ZipFile, handle)
            return self._verify_entry(archive, archive.getinfo(member))

    @staticmethod
    def _verify_entry(archive: zipfile.ZipFile, entry: zipfile.ZipInfo) -> Mapping[str, ContainerHash]:
        checksum = f'{entry.CRC:08x}'
        crc = CRC32()
        try:
            with open_zip_entry(archive, entry) as stream:
                update_hashes(stream, (crc,))
        except zipfile.BadZipFile:
            valid = False
        else:
            valid = checksum == crc.value
        return {'crc32': ContainerHash(type='crc32', value=checksum, valid=valid)}

    def _verification_entries(
        self: Self,
    ) -> Iterator[tuple[str, Callable[[], Mapping[str, ContainerHash]], Callable[[], ROBinaryFile]]]:
        with self._handle() as handle:
            archive = cast(zipfile.ZipFile, handle)
            for entry in archive.infolist():
                yield entry.filename, partial(self._verify_entry, archive, entry), partial(open_zip_entry, archive, entry)

    def _verification_hashes(self: Self) -> Mapping[str, ContainerHash]:
        with self._handle() as handle:
            comment = cast(zipfile.ZipFile, handle).comment
        variant = next((kind for kind in (TORRENTZIP, RVZSTD) if comment.startswith(kind.comment_prefix)), None)
        if variant is None:
            return {}
        source = open_volumes(self.path)
        with source if source is not None else open_shared(self.path) as stream:
            valid = has_torrentzip_comment(stream, variant=variant)
        value = comment[len(variant.comment_prefix):].decode('ascii', errors='replace').lower()
        return {'central_directory_crc32': ContainerHash(type='crc32', value=value, valid=valid)}

class Zip(
    _ZipReader, WritableArchive,
    name='ZIP archive',
    id='zip',
    file_extensions=frozenset({
        '.zip',
        '.zip.001',
    }),
    output_extensions=frozenset({'.zip'}),
    priority=PRIORITY_DIRECTORY,
    create_flags=frozendict({
        'type': CreateFlag(
            type=str,
            default='torrentzip',
            choices=('torrentzip', 'rvzstd', 'zip'),
            doc=(
                'The type of ZIP archive to write: torrentzip (TorrentZip), rvzstd (RVZSTD), or zip (a regular ZIP archive). '
                'torrentzip and rvzstd require frit-native-zip, without which the default is zip.'
            ),
        ),
    }),
):
    '''Container class for handling of ZIP archive files.'''
    __slots__ = ()

    @classmethod
    def check_flags(cls: type[Zip], flags: Mapping[str, CreateFlagValue]) -> frozendict[str, CreateFlagValue]:
        '''Validate creation flags, rejecting the deterministic types when frit.native.zip is not installed.

           Without frit.native.zip, the type defaults to zip.'''
        available = deterministic_available()

        if not available and 'type' not in flags:
            flags = {**flags, 'type': 'zip'}

        ret = super().check_flags(flags)

        if not available and ret['type'] != 'zip':
            raise ValueError(f"ZIP archive type {ret['type']!r} requires the frit-native-zip package; install frit-core[zip]")

        return ret

    @classmethod
    def is_valid_output(cls: type[Zip], path: Path, flags: Mapping[str, CreateFlagValue] = frozendict()) -> bool:
        '''Return whether an existing archive is a valid example of what create() writes with the given flags.

           Archives of the deterministic types are recognized by the
           comment in their end record, which holds a checksum of the
           central directory. How the members were compressed is not
           checked. Any ZIP archive is valid for the type `zip`.'''
        variant = {'torrentzip': TORRENTZIP, 'rvzstd': RVZSTD}.get(cast('str', cls.check_flags(flags)['type']))

        if not cls.check_structure(path):
            return False
        if variant is None:
            return True

        with open_shared(path) as stream:
            return has_torrentzip_comment(stream, variant=variant)

    @classmethod
    def _new_archive(cls: type[Zip], path: Path, flags: frozendict[str, CreateFlagValue]) -> zipfile.ZipFile | TorrentZipWriter:
        match flags['type']:
            case 'torrentzip':
                return TorrentZipWriter(path, TORRENTZIP)
            case 'rvzstd':
                return TorrentZipWriter(path, RVZSTD)
            case 'zip':
                return zipfile.ZipFile(path, mode='x', compression=zipfile.ZIP_DEFLATED)
            case _:
                raise RuntimeError

    @classmethod
    def _write_members(
        cls: type[Zip],
        archive: zipfile.ZipFile | TorrentZipWriter,
        members: Iterable[tuple[str, MemberOpener]],
        progress: CreateProgress | None,
    ) -> None:
        if isinstance(archive, TorrentZipWriter):
            archive.add_files(members, progress=progress)
        else:
            super()._write_members(archive, members, progress)

    @classmethod
    def _new_member(cls: type[Zip], archive: zipfile.ZipFile | TorrentZipWriter, name: str, source: ROBinary) -> None:
        if isinstance(archive, TorrentZipWriter):
            archive.add(name, source)
        else:
            with archive.open(name, mode='w', force_zip64=True) as target:
                copy_file_data(source, target)

    @classmethod
    def _structure_match(cls: type[Zip], path: Path) -> bool:
        try:
            source = open_volumes(path)
            if source is None:
                return zipfile.is_zipfile(path)
            with source, _LockedZipFile(source, rebase=path.suffix != '.001'):
                return True
        except (OSError, zipfile.BadZipFile, NotImplementedError, UnicodeError):
            return False


#: The signatures that can precede the first record of a ZIP archive, for archives that were or could have been split.
_SPAN_MARKERS: Final = (b'PK\x07\x08', b'PK00')
_ECD64: Final = struct.Struct('<4sQHHIIQQQQ')


def _zip_start(data: memoryview) -> bool:
    '''Check whether a ZIP archive starts at the start of `data`, as the 7-Zip ZIP handler does in IsArc_Zip().

       This accepts a local file header with a plausible name and extra
       field, or the end of central directory record or ZIP64 end of
       central directory record of an empty archive, each of which may be
       preceded by a spanning marker. Data that ends before the check can
       be completed is not accepted.'''
    if bytes(data[:4]) in _SPAN_MARKERS:
        data = data[4:]

    match bytes(data[:4]):
        case b'PK\x06\x06':
            if len(data) < _ECD64.size:
                return False

            _, record_size, _, _, *fields = _ECD64.unpack_from(data)
            return 0x2C <= record_size <= 0x2C + (1 << 20) and not any(fields)
        case b'PK\x05\x06':
            return len(data) >= 0x16 and not any(struct.unpack_from('<4H2I', data, 4))
        case b'PK\x03\x04' if len(data) >= 0x1E and any(data[4:0x1E]):
            pass
        case _:
            return False

    name_size, extra_size = struct.unpack_from('<HH', data, 0x1A)
    offset = 0x1E + name_size
    name = bytes(data[0x1E:offset])

    # Names padded with NUL characters are accepted, but not names with other data after a NUL character.
    if len(name) < name_size or name.rstrip(b'\0').count(0):
        return False

    while extra_size:
        if extra_size < 4:
            return True

        if len(data) < offset + 4:
            return False

        field_size = int.from_bytes(data[offset + 2:offset + 4], 'little')
        offset += 4
        extra_size -= 4

        if field_size > extra_size:
            return bool(0 < name_size <= 0x200 and extra_size <= 0x200)

        if len(data) < offset + field_size:
            return False

        offset += field_size
        extra_size -= field_size

    return True


class ZipSFX(
    SFXArchive, _ZipReader,
    name='self-extracting ZIP archive',
    id='zip-sfx',
    file_extensions=frozenset({'.exe'}),
    priority=PRIORITY_DIRECTORY,
):
    '''Read-only container class for self-extracting ZIP archives.

       The file must start with a valid executable header, as described in
       frit.core.file.container._sfx. As in 7-Zip, the start of the ZIP
       archive must be found within the first 8 MiB of the file, after
       which the archive is read through its central directory.'''
    __slots__ = ()

    @classmethod
    def _archive_match(cls: type[ZipSFX], path: Path) -> bool:
        try:
            return next(find_archive(path, b'PK', _zip_start), None) is not None and zipfile.is_zipfile(path)
        except OSError:
            return False


#: The formats provided by this module.
FORMATS: Final = (
    Zip,
    ZipSFX,
)
