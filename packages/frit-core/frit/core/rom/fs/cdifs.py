# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read-only Philips CD-i (CD-RTOS) filesystems.

   The layout follows chapters II and III of the CD-i Full Functional Specification (the Green Book). Block N of a
   CD-i disc is sector N of track 1, and the Disc Label starts at block 16. Its first record, a File Structure Volume
   Descriptor, gives the size and block address of the Path Table, whose first record gives the block address of the
   root directory. Multi-byte numbers are big-endian, and the fields that ISO 9660 records in both byte orders are
   preceded by reserved bytes instead.

   Directories hold directory records that do not cross block boundaries, with the unused end of each block zeroed.
   The first record of each directory describes the directory itself, with a name made of a single 0x00 byte, and its
   file size gives the size of the directory. The second describes its parent, with a name made of a single 0x01 byte.
   The directory attribute bit marks subdirectories. Names are decoded as ISO 8859-1, and version suffixes are not
   used. A record's extended attribute record length gives a number of blocks reserved before its data.

   File data is read raw: each Form 1 sector of a file contributes its 2048 bytes of user data, and each Form 2 sector
   its 2324 bytes, as selected by the form bit of the sector's subheader. File sizes recorded in directory records
   count every sector as 2048 bytes, so a file occupies as many sectors as its recorded size needs at 2048 bytes each,
   and only a final Form 1 sector is truncated to the recorded size. The sectors of a file with an interleave of m:n
   are the first m of every m + n sectors starting at its first block; other files occupy consecutive sectors. Every
   channel of a real-time file is included. Tracks with 2048-byte sectors record no subheaders, so every sector of them
   is read as a Form 1 sector, and only the first 2048 bytes of Form 2 sectors are available. Files with the CD-DA
   attribute refer to audio outside the data track, and are empty.

   File and directory metadata holds `uid` and `gid` from the owner ID, the raw `attributes` bits, the `file_number`
   that the subheaders of the file's sectors carry, `hidden` from the file flags, `created` as an ISO 8601 timestamp
   without a timezone, `interleave` as a pair of sector counts when the file is interleaved, and `cd_da` when the
   file is a CD-DA file.

   Files read the track directly, holding its frit.core.util.stream_lock() for each read. The sectors and forms of a
   file are found the first time its size or data is needed, under a lock of its own. Instances of CDiFSFile keep
   their own position and are not meant to be used from several threads at once.'''

from dataclasses import dataclass
from typing import TYPE_CHECKING
lazy from datetime import datetime
lazy from threading import Lock

from ._filesystem import _Directory, _Extent, _FilesystemFile, _Stream
from ..base import ROMFSImage
from ..optical.cue import CUETrackType
lazy from ._filesystem import _Children
lazy from ..optical.base import CDUserData

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from typing import ClassVar, Final, Self

    from ..base import ROMFSDir, ROMFSFile
    from ..optical.cue import CUETrack

_BLOCK: Final = 0x800
_FORM2_SIZE: Final = 2324
_LABEL_BLOCK: Final = 16
_FORM2: Final = 0x20
_HIDDEN: Final = 0x01
_CD_DA: Final = 0x4000
_DIRECTORY: Final = 0x8000
_SELF: Final = b'\x00'
_PARENT: Final = b'\x01'

#: Offsets within each sector of the submode byte of its subheader and of its user data, by track type. Tracks with
#: 2048-byte sectors hold only user data, and record no subheaders.
_LAYOUTS: Final = frozendict({
    CUETrackType.MODE2_2048: (None, 0),
    CUETrackType.MODE2_2336: (0x02, 0x08),
    CUETrackType.MODE2_2352: (0x12, 0x18),
    CUETrackType.CDI_2336: (0x02, 0x08),
    CUETrackType.CDI_2352: (0x12, 0x18),
})


@dataclass(frozen=True, slots=True, kw_only=True)
class _Record:
    '''The fields of a directory record.'''
    name: bytes
    block: int
    size: int
    metadata: Mapping[str, object]
    attributes: int
    interleave: tuple[int, int]


def _parse_record(data: bytes) -> _Record:
    '''Parse a directory record, or raise ValueError if it is malformed.'''
    if len(data) < 0x21:
        raise ValueError('Truncated CD-i directory record')

    name_size = data[0x20]
    owner = 0x21 + name_size + (0 if name_size % 2 else 1)
    if not name_size or len(data) < owner + 10:
        raise ValueError('Invalid CD-i directory record')

    attributes = int.from_bytes(data[owner + 4:owner + 6], 'big')
    interleave = (data[0x1a], data[0x1b])
    metadata: dict[str, object] = {
        'uid': int.from_bytes(data[owner + 2:owner + 4], 'big'),
        'gid': int.from_bytes(data[owner:owner + 2], 'big'),
        'attributes': attributes,
        'file_number': data[owner + 8],
        'hidden': bool(data[0x19] & _HIDDEN),
    }

    try:
        metadata['created'] = datetime(1900 + data[0x12], *data[0x13:0x18]).isoformat()
    except ValueError:
        pass

    if all(interleave):
        metadata['interleave'] = interleave

    if attributes & _CD_DA:
        metadata['cd_da'] = True

    return _Record(
        name=data[0x21:0x21 + name_size],
        block=int.from_bytes(data[0x06:0x0a], 'big') + data[0x01],
        size=int.from_bytes(data[0x0e:0x12], 'big'),
        metadata=frozendict(metadata),
        attributes=attributes,
        interleave=interleave,
    )


class CDiFSFile(_FilesystemFile['CDiFSImage']):
    '''A file of a CD-i filesystem, read raw as described in the module docstring.'''
    __slots__ = ('_block', '_logical_size', '_interleave', '_loaded', '_load_lock')

    FORMAT: ClassVar[str] = 'CD-i'

    def __init__(self: Self, image: CDiFSImage, record: _Record, name: str) -> None:
        super().__init__(image._track, image, (), name)
        self._stat_metadata.update(record.metadata)
        self._block = record.block
        self._logical_size = 0 if record.attributes & _CD_DA else record.size
        self._interleave = record.interleave if all(record.interleave) else None
        self._loaded = False
        self._load_lock = Lock()

    def _sectors(self: Self) -> Iterator[int]:
        '''Yield the blocks holding the file, in order.'''
        count = -(-self._logical_size // _BLOCK)

        if self._interleave is None:
            yield from range(self._block, self._block + count)
            return

        used, skipped = self._interleave
        for index in range(count):
            group, within = divmod(index, used)
            yield self._block + group * (used + skipped) + within

    def _load(self: Self) -> None:
        '''Find the sectors and forms of the file and build its extents, if that has not been done yet.'''
        with self._load_lock:
            if self._loaded:
                return

            track = self._source
            sector_size = self._image._sector_size
            submode, data = _LAYOUTS[self._image._track_type]
            remaining = self._logical_size
            runs: list[list[int]] = []

            with self._source_lock:
                for block in self._sectors():
                    form2 = False
                    if submode is not None:
                        track.seek(block * sector_size + submode)
                        flags = track.read(1)
                        if not flags:
                            raise ValueError('Truncated CD-i file data')
                        form2 = bool(flags[0] & _FORM2)

                    unit = _FORM2_SIZE if form2 else _BLOCK
                    length = unit if form2 else min(_BLOCK, remaining)
                    remaining -= _BLOCK

                    # [first block, sector count, bytes per sector, bytes]: runs of consecutive sectors of one form.
                    # Only the final sector of a file can be truncated, so it never needs a run of its own.
                    if runs and runs[-1][2] == unit and runs[-1][0] + runs[-1][1] == block:
                        runs[-1][1] += 1
                        runs[-1][3] += length
                    else:
                        runs.append([block, 1, unit, length])

            # Each extent reads `unit` bytes of user data from each sector, skipping the rest of the sector.
            self._extents = tuple(
                _Extent(start=start * sector_size + data, size=size, unit=unit, gap=sector_size - unit)
                for start, _, unit, size in runs
            )
            self._size = sum(extent.size for extent in self._extents)
            self._loaded = True

    def read(self: Self, size: int = -1) -> bytes:
        self._load()
        return super().read(size)

    @property
    def size(self: Self) -> int:
        self._load()
        return self._size


class CDiFSDirectory(_Directory['CDiFSImage']):
    '''A directory of a CD-i filesystem.'''
    __slots__ = ()

    def __init__(self: Self, image: CDiFSImage, record: _Record, name: str, ancestors: frozenset[int]) -> None:
        super().__init__(image, image._children(record.block, ancestors), name)
        self._stat_metadata.update(record.metadata)


class CDiFSImage(_Stream, ROMFSImage):
    '''A CD-i filesystem in a CD-i data track, which must be track 1 of the disc.

       The image itself reads the 2048-byte user data of the sectors of the track, as frit.core.rom.optical.base.CDUserData
       does. Its name is the volume identifier of the Disc Label. Malformed structures raise ValueError when they are
       read, and a Disc Label or Path Table that cannot be used raises ValueError on creation.'''
    __slots__ = ('_track', '_track_type', '_sector_size', '_root', '_children_map')

    FORMAT: ClassVar[str] = 'CD-i'

    def __init__(self: Self, track: CUETrack) -> None:
        if track.track_type not in _LAYOUTS:
            raise ValueError(f'{track.track_type} tracks do not hold CD-i filesystems')

        data = CDUserData(track)
        super().__init__(data, (_Extent(start=0, size=data.size),), '')
        self._track = track
        self._track_type = track.track_type
        self._sector_size = track.sector_size

        label = self._at(_LABEL_BLOCK * _BLOCK, _BLOCK)
        if label[0] not in (1, 2) or label[0x01:0x06] != b'CD-I ' or label[0x06] != 1:
            raise ValueError('Missing CD-i File Structure Volume Descriptor')

        self._name = label[0x28:0x48].decode('latin-1').rstrip(' \x00')
        path_table_size = int.from_bytes(label[0x88:0x8c], 'big')
        path_table = int.from_bytes(label[0x94:0x98], 'big')
        if path_table_size < 10:
            raise ValueError('Invalid CD-i Path Table size')

        # The first Path Table record is that of the root directory: a one-byte name, and itself as its parent.
        root = self._at(path_table * _BLOCK, 10)
        if root[0] != 1 or int.from_bytes(root[0x06:0x08], 'big') != 1:
            raise ValueError('Invalid CD-i Path Table root record')

        block = int.from_bytes(root[0x02:0x06], 'big') + root[0x01]
        self._root = _parse_record(self._first_record(block))
        if self._root.name != _SELF or not self._root.attributes & _DIRECTORY:
            raise ValueError('Invalid CD-i root directory')

        self._children_map = _Children(self._children(block, frozenset()))

    def _first_record(self: Self, block: int) -> bytes:
        '''Return the first directory record of the directory starting at a block.'''
        length = self._at(block * _BLOCK, 1)[0]
        return self._at(block * _BLOCK, length)

    def _children(self: Self, block: int, ancestors: frozenset[int]) -> Iterator[tuple[str, ROMFSDir | ROMFSFile]]:
        '''Yield the names and objects of the entries of the directory starting at a block.'''
        own = _parse_record(self._first_record(block))
        if own.name != _SELF:
            raise ValueError('Invalid CD-i directory')

        ancestors |= {block}
        for index in range(-(-own.size // _BLOCK)):
            data = self._at((block + index) * _BLOCK, _BLOCK)
            offset = 0
            while offset < _BLOCK and data[offset]:
                length = data[offset]
                if offset + length > _BLOCK:
                    raise ValueError('CD-i directory record crosses a block boundary')
                record = _parse_record(data[offset:offset + length])
                offset += length
                if record.name in (_SELF, _PARENT):
                    continue

                name = record.name.decode('latin-1')
                if '/' in name or '\0' in name or name in ('.', '..'):
                    raise ValueError(f'Invalid CD-i file name {name!r}')

                if record.attributes & _DIRECTORY:
                    if record.block in ancestors:
                        raise ValueError('CD-i directory loop')
                    yield name, CDiFSDirectory(self, record, name, ancestors)
                else:
                    yield name, CDiFSFile(self, record, name)

    @property
    def fs_image(self: Self) -> Self:
        return self

    @property
    def metadata(self: Self) -> Mapping[str, object]:
        return self._root.metadata

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return self._children_map
