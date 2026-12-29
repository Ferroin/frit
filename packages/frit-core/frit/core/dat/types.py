# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Data types describing the contents of ROM databases.'''

from dataclasses import dataclass, field
from enum import StrEnum, unique
from typing import TYPE_CHECKING

from frit.core.types.info import ObjectInfo

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Final, Self

    from frit.core.types.info import InfoDict, InfoProp

FILE_HASHES: Final = ('sha256', 'sha1', 'md5', 'crc32')
'''Names of the hashes computed from the data of a file, strongest first.

   These are the names used for the same hashes by frit.core.rom.hash.Hashes.'''

MATCH_HASHES: Final = (
    'sha3_512',
    'blake2b',
    'sha512',
    'sha3_384',
    'sha3_256',
    'blake3',
    'blake2b_256',
    'blake2s',
    'sha256',
    'sha3_224',
    'sha1',
    'md5',
    'xxh3_128',
    'xxh3_64',
    'crc32',
)
'''Names of the hashes that can be selected for matching files by their data, strongest first.

   These are the hashes of the FDAT hash registry. The FILE_HASHES are the
   ones used by default.'''

LIBRETRO_SERIAL: Final = 'libretro_serial'
'''The name in EntryItem.hashes of the libretro ID that a file has when it is identified by its serial number.

   This is a value that the `libretro_crc` identifier of a ROM can have, as
   `<serial>|serial`. It has a name of its own as a file can be recorded
   with both a CRC32 and a serial number, and RetroArch looks up whichever
   one it detects for a ROM.'''


@unique
class DumpStatus(StrEnum):
    '''The status of the dump of a file recorded in a ROM database.

       `GOOD` is a dump believed to be good. `BAD` is a dump known to be
       bad. `NODUMP` is a file known to exist that has not been dumped,
       which has no data to compare against. `VERIFIED` is a good dump that
       has been verified by more than one dump.'''
    GOOD = 'good'
    BAD = 'baddump'
    NODUMP = 'nodump'
    VERIFIED = 'verified'


@unique
class ItemKind(StrEnum):
    '''The kind of a file recorded in a ROM database.

       `ROM` is an ordinary file. `DISK` is a disk image, such as a CHD
       file recorded in a MAME DAT file. `SAMPLE` is an audio sample used
       by an emulator, which is not part of the dump itself.'''
    ROM = 'rom'
    DISK = 'disk'
    SAMPLE = 'sample'


@unique
class SupportStatus(StrEnum):
    '''What a ROM database says about the support for the software it identifies.

       `RECOGNIZED` means the database identifies the software but makes no
       claim about support, as is the case for ordinary DAT files.
       `SUPPORTED` means the database has content usable with the ROM.
       `NO_CONTENT` means the database identifies the software but has no
       content for it. `UNSUPPORTED` means the database has content for
       the software, but none of it supports the ROM. `UNVERIFIED` means
       that whether the content of the database supports the ROM has not
       been determined.'''
    RECOGNIZED = 'recognized'
    SUPPORTED = 'supported'
    NO_CONTENT = 'no-content'
    UNSUPPORTED = 'unsupported'
    UNVERIFIED = 'unverified'


def info_mapping(mapping: Mapping[str, InfoProp]) -> InfoDict:
    '''Convert a mapping with string keys to an InfoDict.'''
    return {k: v for k, v in mapping.items()}


def normalize_hashes(hashes: Mapping[str, str | None]) -> frozendict[str, str]:
    '''Normalize a mapping of hash names to values for use in an EntryItem.

       Missing and empty values are dropped, and values are stripped of
       surrounding whitespace and converted to lowercase.'''
    return frozendict({k: v.strip().lower() for k, v in hashes.items() if v is not None and v.strip()})


@dataclass(kw_only=True, frozen=True, slots=True)
class EntryItem(ObjectInfo):
    '''A file recorded in a ROM database.

       `hashes` maps hash names to values, as lowercase hexadecimal for the
       MATCH_HASHES. Hash names match those used by frit.core.rom.hash.Hashes,
       so that identifiers such as `retroachievements_hash` and
       `libretro_crc` can be recorded alongside the hashes of the data. The
       libretro ID based on the serial number is named by LIBRETRO_SERIAL.
       `extra` holds any other data recorded for the file, such as the name
       of the file it is merged with in a parent set.'''
    name: str
    size: int | None = None
    hashes: frozendict[str, str] = field(default_factory=frozendict)
    kind: ItemKind = ItemKind.ROM
    dump_status: DumpStatus = DumpStatus.GOOD
    support: SupportStatus | None = None
    serial: str | None = None
    extra: frozendict[str, InfoProp] = field(default_factory=frozendict)

    @property
    def info(self: Self) -> InfoDict:
        return {
            'name': self.name,
            'size': self.size,
            'hashes': info_mapping(self.hashes),
            'kind': self.kind,
            'dump_status': self.dump_status,
            'support': self.support,
            'serial': self.serial,
            'extra': info_mapping(self.extra),
        }


@dataclass(kw_only=True, frozen=True, slots=True)
class DatabaseEntry(ObjectInfo):
    '''An entry in a ROM database, such as a game, machine, or set of files.

       `parent` is the name of the entry this is a clone of, if any.
       `identifiers` holds identifiers for the entry assigned by the
       database, such as a game ID. `extra` holds any other data recorded
       for the entry.'''
    name: str
    description: str | None = None
    items: tuple[EntryItem, ...] = ()
    parent: str | None = None
    category: str | None = None
    serials: frozenset[str] = frozenset()
    identifiers: frozendict[str, str] = field(default_factory=frozendict)
    support: SupportStatus | None = None
    extra: frozendict[str, InfoProp] = field(default_factory=frozendict)

    @property
    def info(self: Self) -> InfoDict:
        return {
            'name': self.name,
            'description': self.description,
            'items': tuple(item.info for item in self.items),
            'parent': self.parent,
            'category': self.category,
            'serials': self.serials,
            'identifiers': info_mapping(self.identifiers),
            'support': self.support,
            'extra': info_mapping(self.extra),
        }


@dataclass(kw_only=True, frozen=True, slots=True)
class DatabaseMetadata(ObjectInfo):
    '''Metadata describing a ROM database as a whole, such as the header of a DAT file.'''
    name: str | None = None
    description: str | None = None
    version: str | None = None
    date: str | None = None
    author: str | None = None
    homepage: str | None = None
    url: str | None = None
    comment: str | None = None
    category: str | None = None
    extra: frozendict[str, InfoProp] = field(default_factory=frozendict)

    @property
    def info(self: Self) -> InfoDict:
        return {
            'name': self.name,
            'description': self.description,
            'version': self.version,
            'date': self.date,
            'author': self.author,
            'homepage': self.homepage,
            'url': self.url,
            'comment': self.comment,
            'category': self.category,
            'extra': info_mapping(self.extra),
        }


__all__: Final = (
    'FILE_HASHES',
    'LIBRETRO_SERIAL',
    'MATCH_HASHES',
    'DatabaseEntry',
    'DatabaseMetadata',
    'DumpStatus',
    'EntryItem',
    'ItemKind',
    'SupportStatus',
    'info_mapping',
    'normalize_hashes',
)
