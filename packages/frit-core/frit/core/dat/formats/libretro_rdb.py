# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''libretro RDB database files.

   An RDB file, as written by RetroArch's `libretro-db`, starts with the
   8-byte magic `RARCHDB\\0`, followed by the offset of the metadata as a
   big-endian 64-bit unsigned integer. The records follow, each a
   MessagePack map, and are terminated by a MessagePack nil. The metadata
   at its offset is a map holding the number of records under `count`. An
   offset of zero indicates that there is no metadata.

   Records are converted from DAT files by `libretro-db/c_converter.c`,
   which stores `rom.name` as `rom_name`, `rom.size` as `size`, `rom.crc`,
   `rom.md5`, and `rom.sha1` as binary `crc`, `md5`, and `sha1` values, and
   `serial` and `rom.serial` as a binary `serial` value, along with
   descriptive fields such as `name`, `description`, `region`, and
   `developer`.'''

from importlib import import_module
from typing import TYPE_CHECKING, Protocol, cast

from frit.core.dat.base import FileDatabase
lazy from frit.core.dat.types import LIBRETRO_SERIAL, DatabaseEntry, DatabaseMetadata, EntryItem, normalize_hashes
lazy from frit.core.types.format import InvalidFormat

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Final, Self

    from frit.core.types.file import ROBinary
    from frit.core.types.info import InfoProp

MAGIC: Final = b'RARCHDB\0'
_HEADER_SIZE: Final = 0x10
_HASHES: Final = frozendict({'crc': 'crc32', 'md5': 'md5', 'sha1': 'sha1'})
_ITEM_FIELDS: Final = frozenset({'rom_name', 'size', 'serial', *_HASHES})


class _Unpacker(Protocol):
    def __iter__(self: Self) -> Iterator[object]: ...

    def unpack(self: Self) -> object: ...


class _MessagePack(Protocol):
    UnpackException: type[Exception]

    def Unpacker(self: Self, file: ROBinary, /, *, raw: bool, strict_map_key: bool) -> _Unpacker: ...


MSGPACK: Final = cast('_MessagePack', import_module('msgpack'))
'''The msgpack package.'''


def _unpacker(file: ROBinary) -> _Unpacker:
    '''Create a MessagePack unpacker for a file.'''
    return MSGPACK.Unpacker(file, raw=False, strict_map_key=False)


def _text(value: object) -> str | None:
    '''Convert a string or binary value to a string.'''
    if isinstance(value, bytes):
        return value.decode('utf-8', errors='replace')

    return value if isinstance(value, str) else None


def _entry(record: object) -> DatabaseEntry:
    '''Convert a record to a DatabaseEntry.'''
    if not isinstance(record, dict) or not all(isinstance(key, str) for key in record):
        raise InvalidFormat('RDB record is not a map with string keys')

    hashes = {name: record[key].hex() for key, name in _HASHES.items() if isinstance(record.get(key), bytes)}

    if 'crc32' in hashes:
        hashes['libretro_crc'] = f'{hashes["crc32"]}|crc'

    serial = _text(record.get('serial'))

    if serial is not None and serial.strip():
        hashes[LIBRETRO_SERIAL] = f'{serial.strip()}|serial'

    size = record.get('size')
    rom_name = _text(record.get('rom_name'))
    record_name = _text(record.get('name'))
    name = record_name or rom_name or ''
    item_name = rom_name or name
    extra: dict[str, InfoProp] = {
        key: value for key, value in record.items()
        if key not in _ITEM_FIELDS and key not in ('name', 'description') and isinstance(value, (str, int, bytes))
    }

    # Keep the original fields when the names used for generic matching differ.
    if record_name != name:
        extra['name'] = record_name
    if rom_name != item_name:
        extra['rom_name'] = rom_name

    item = EntryItem(
        name=item_name,
        size=size if isinstance(size, int) and not isinstance(size, bool) else None,
        hashes=normalize_hashes(hashes),
        serial=serial,
    )

    return DatabaseEntry(
        name=name,
        description=_text(record.get('description')),
        items=(item,) if hashes or rom_name is not None else (),
        serials=frozenset(filter(None, (serial,))),
        extra=frozendict(extra),
    )


class LibretroRDB(
    FileDatabase,
    name='libretro RDB database',
    id='libretro-rdb',
    file_extensions=frozenset({'.rdb'}),
):
    '''A libretro RDB database, as described for the module.

       Each record is one entry with a single file holding the `rom_name`,
       `size`, and hashes of the record. The CRC32 of the record is also
       recorded as the `libretro_crc` identifier of the file, as RetroArch
       records it for ROMs identified by CRC32. The serial number of the
       record is recorded for both the entry and the file, and also as the
       libretro ID of ROMs identified by serial number, under the name
       given by LIBRETRO_SERIAL. Both match the `libretro_crc` identifier
       of a ROM. Other string, integer, and binary fields are kept in the
       `extra` data of the entry. If a record's `name` or `rom_name`
       differs from the corresponding entry or file name, its original
       value is kept in the extra data as well.

       RDB files have no name in their metadata, so they are named after
       the file, as libretro-database names them after the system. The
       number of records given by the metadata, if any, is kept as `count`
       in the `extra` metadata.'''
    __slots__ = ()

    @classmethod
    def _probe(cls: type[LibretroRDB], head: bytes) -> bool:
        return head.startswith(MAGIC) and len(head) >= _HEADER_SIZE

    def _load_metadata(self: Self, file: ROBinary) -> DatabaseMetadata:
        header = file.read(_HEADER_SIZE)
        offset = int.from_bytes(header[0x8:0x10], 'big')

        if not offset:
            return DatabaseMetadata()

        file.seek(offset)
        try:
            metadata = _unpacker(file).unpack()
        except (MSGPACK.UnpackException, TypeError, ValueError) as exc:
            raise InvalidFormat(f'Invalid RDB metadata: {exc}') from exc

        count = metadata.get('count') if isinstance(metadata, dict) else None

        return DatabaseMetadata(extra=frozendict({'count': count}) if isinstance(count, int) and not isinstance(count, bool) else frozendict())

    def _load_entries(self: Self, file: ROBinary) -> tuple[DatabaseEntry, ...]:
        file.seek(_HEADER_SIZE)
        entries: list[DatabaseEntry] = []

        try:
            for record in _unpacker(file):
                if record is None:
                    return tuple(entries)

                entries.append(_entry(record))
        except (MSGPACK.UnpackException, TypeError, ValueError) as exc:
            raise InvalidFormat(f'Invalid RDB record: {exc}') from exc

        raise InvalidFormat('RDB records are not terminated')


#: The formats provided by this module.
FORMATS: Final = (
    LibretroRDB,
)

__all__: Final = (
    'MAGIC',
    'LibretroRDB',
)
