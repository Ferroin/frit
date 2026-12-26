# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''MAME and FinalBurn Neo arcade ROM sets.'''

import re

from typing import TYPE_CHECKING
lazy import hashlib
lazy import os

lazy from collections import defaultdict
lazy from io import BytesIO
lazy from pathlib import Path
lazy from tempfile import TemporaryDirectory

from ..platform import Platform
from ...rom.base import ROM, ROMMedia, ROMPart
from ...rom.convert import ROMConverter
from ...rom.hash import DeferredHash
from ...types.format import PRIORITY_HEURISTIC
lazy from .._plugin.neosd import catalog_layouts
lazy from ...file.container import _torrentzip
lazy from ...file.node import Archive, ArchiveMemberDirectory, Directory, get_node, join_archive_member
lazy from ...rom.base import ROMView, ROMViewRole
lazy from ...rom.hash import CRC32, update_hashes
lazy from ...rom.systems.neogeo import unpack
lazy from ...types.format import FormatMatch, InvalidFormat
lazy from ...util import _note_read_error, note_read_errors, open_shared, record_path_dependency

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable
    from typing import Any, Final, Self

    from ...file import FileObjectInfo
    from ...types.file import ROBinary, ROBinaryFile
    from ...types.info import InfoDict

_SOCKET: Final = re.compile(r'.+\.((?:u|ic)[0-9]+|[a-z][0-9]{1,2}|[0-9]{1,2}[a-z])')
_BANK: Final = re.compile(r'(.*[^0-9])([0-9]+)\.(bin|rom)')
_ROLE: Final = re.compile(r'(.+)[._-]([pcmsv])([0-9]+)[a-z0-9]*\.\2\3')
# Files of the Neo Geo system BIOS that MAME and FinalBurn Neo merge into every set using it.
_NEOGEO_BIOS: Final = frozenset(('000-lo.lo', 'sfix.sfix', 'sm1.sm1'))
_SUBSYSTEMS: Final = frozenset((
    'nes', 'fds', 'sms', 'msx', 'ngp', 'pce', 'chf', 'sgx', 'tg16', 'msx1', 'neocd', 'coleco', 'sg1000', 'genesis',
    'gamegear', 'megadriv', 'pcengine', 'channelf', 'spectrum', 'megadrive', 'supergrafx', 'zxspectrum', 'mastersystem', 'colecovision',
))


def _classify(names: Iterable[str]) -> tuple[FormatMatch, str]:
    sockets: defaultdict[str, set[str]] = defaultdict(set)
    banks: defaultdict[tuple[str, str, str], set[int]] = defaultdict(set)
    roles: defaultdict[tuple[str, str], set[str]] = defaultdict(set)
    bios: defaultdict[str, set[str]] = defaultdict(set)
    for member in names:
        parent, _, name = member.rpartition('/')
        name = name.lower()
        if name in _NEOGEO_BIOS:
            bios[parent].add(name)
        if match := _ROLE.fullmatch(name):
            roles[parent, match[1]].add(match[2])
        if match := _SOCKET.fullmatch(name):
            sockets[parent].add(match[1])
        if match := _BANK.fullmatch(name):
            digits = match[2].lstrip('0') or '0'
            if len(digits) <= 18:
                banks[parent, match[1], match[3]].add(int(digits))

    if any({'p', 'c'} <= group and group & {'m', 's', 'v'} for group in roles.values()) or _NEOGEO_BIOS in bios.values():
        return FormatMatch.HEURISTIC_MATCH, 'SNK Neo Geo'
    if any(len(group) >= 3 for group in sockets.values()):
        return FormatMatch.HEURISTIC_MATCH, Platform.ARCADE
    if any(i + 1 in group and i + 2 in group for group in banks.values() for i in group):
        return FormatMatch.POSSIBLE_MATCH, Platform.ARCADE
    return FormatMatch.NO_MATCH, Platform.ARCADE


def _members_below(node: ArchiveMemberDirectory) -> tuple[tuple[str, str], ...]:
    '''List the members of the archive below `node`, as pairs of their paths relative to it and their full names.

       The paths use slashes, and those of directories end with one. If
       several members have the same path, only the one that
       Archive.member_name() prefers for it is listed.'''
    archive = node.archive
    base = len(archive.path.parts)
    prefix = node.path.parts[base:]
    members: list[tuple[str, str]] = []
    preferred: dict[str, str] = {}

    for member in archive.members:
        path = join_archive_member(archive.path, member)
        parts = path.parts[base:]

        if len(parts) <= len(prefix) or parts[:len(prefix)] != prefix:
            continue

        directory = member.endswith(('/', os.path.sep))
        name = '/'.join(parts[len(prefix):]) + ('/' if directory else '')
        members.append((name, member))

        if preferred.setdefault(name, member) != member and not directory:
            preferred[name] = archive.member_name(path)

    # Members with exactly the same name are all kept, so that sets with duplicates are still rejected.
    return tuple((name, member) for name, member in members if preferred[name] == member)


def _member_entries(node: ArchiveMemberDirectory) -> tuple[str, ...]:
    '''List the paths of the members of the archive below `node`, relative to it.'''
    return tuple(name for name, _ in _members_below(node))


def _entries(node: Archive | ArchiveMemberDirectory | Directory) -> tuple[str, ...]:
    if isinstance(node, Archive):
        return tuple(node.members)
    if isinstance(node, ArchiveMemberDirectory):
        return _member_entries(node)
    names: list[str] = []
    # Directories that cannot be listed are left out, but the results are then not kept.
    for root, directories, files in node.path.walk(on_error=_note_read_error):
        prefix = root.relative_to(node.path)
        names.extend(f'{(prefix / name).as_posix()}/' for name in directories)
        names.extend((prefix / name).as_posix() for name in files if not (root / name).is_symlink() and (root / name).is_file())
    return tuple(sorted(names))


class ArcadeRAHash(DeferredHash, name='Arcade set name'):
    '''The filename-based identifier from rcheevos rc_hash_arcade().'''
    __slots__ = ('__value',)

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        name = os.fsencode(rom.path.name)
        stem, dot, extension = name.rpartition(b'.')
        if dot and extension:
            name = stem
            parent = rom.path.parent.name.lower()
            if parent in _SUBSYSTEMS and len(parent) + 1 + len(name) < 128:
                name = parent.encode('ascii') + b'_' + name
        self.__value = hashlib.md5(name, usedforsecurity=False).hexdigest()

    @property
    def value(self: Self) -> str:
        return self.__value


class ArcadeLibretroCRC(DeferredHash, name='CRC32 of canonical TorrentZip'):
    '''Hash a TorrentZip representation of the set.

       Reuse an archive whose TorrentZip comment matches its central
       directory CRC. Other sets require native compression to rebuild.'''
    __slots__ = ('__value',)

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        assert isinstance(rom, ArcadeROM)
        if (whole := rom._hash_data) is not None:
            assert isinstance(whole, _SetFile)
            with whole.open() as stream:
                if _torrentzip.has_torrentzip_comment(stream):
                    stream.seek(0)
                    self.__hash(stream)
                    return

        if not _torrentzip.available():
            self.__value = 'Not Supported'
            return

        with TemporaryDirectory() as directory:
            target = Path(directory) / 'set.zip'
            writer = _torrentzip.TorrentZipWriter(target, _torrentzip.TORRENTZIP)
            try:
                writer.add_files(self.__members(rom))
            finally:
                writer.close()
            with open_shared(target) as stream:
                self.__hash(stream)

    @staticmethod
    def __members(rom: ArcadeROM) -> Iterable[tuple[str, Callable[[], ROBinaryFile]]]:
        for name in rom.directory_entries:
            yield name, BytesIO
        for name, part in rom.items():
            assert isinstance(part, _SetFile)
            yield name, part.open

    def __hash(self: Self, stream: ROBinary) -> None:
        crc = CRC32()
        update_hashes(stream, (crc,))
        self.__value = f'{crc.value.upper()}|crc'

    @property
    def value(self: Self) -> str:
        return self.__value


class _SetFile(ROMPart):
    '''An independently seekable part. Open its stream on demand and release it at EOF.

       `source` is either a physical file, or the archive holding the
       part as the member `member`, which defaults to `name`.'''
    __slots__ = ('__archive', '__member', '__name', '__offset', '__path', '__size', '__stream')

    def __init__(self: Self, name: str, source: Path | Archive, member: str | None = None) -> None:
        self.__archive = source if isinstance(source, Archive) else None
        self.__path = None if isinstance(source, Archive) else source
        self.__member = name if member is None else member
        self.__name = name
        self.__offset = 0
        self.__size: int | None = None
        self.__stream: ROBinaryFile | None = None

    def open(self: Self) -> ROBinaryFile:
        if self.__archive is not None:
            return self.__archive.open_member(self.__member)
        assert self.__path is not None
        return open_shared(self.__path)

    @property
    def path(self: Self) -> Path | None:
        '''The path of the file holding the part, or None if it is an archive member that no path within the archive refers to.'''
        if self.__archive is None:
            return self.__path

        # Names such as `.` refer to the archive itself, and other members may be preferred for the same path.
        path = join_archive_member(self.__archive.path, self.__member)
        return None if path == self.__archive.path or self.__archive.member_name(path) != self.__member else path

    @property
    def name(self: Self) -> str:
        return self.__name

    @property
    def size(self: Self) -> int:
        if self.__size is None and self.__archive is not None:
            self.__size = self.__archive.member_recorded_size(self.__member)
        if self.__size is None:
            with self.open() as stream:
                self.__size = stream.seek(0, os.SEEK_END)
        return self.__size

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        if whence == os.SEEK_CUR:
            offset += self.__offset
        elif whence == os.SEEK_END:
            offset += self.size
        elif whence != os.SEEK_SET:
            raise ValueError('Invalid seek origin')
        if offset < 0:
            raise ValueError('Negative seek position')
        self.__offset = offset
        return offset

    def tell(self: Self) -> int:
        return self.__offset

    def read(self: Self, size: int = -1) -> bytes:
        if size == 0 or self.__size is not None and self.__offset >= self.__size:
            return b''
        if self.__stream is None:
            self.__stream = self.open()
        stream = self.__stream
        stream.seek(self.__offset)
        data = stream.read(size)
        self.__offset += len(data)
        if size < 0 or len(data) < size:
            self.__size = stream.seek(0, os.SEEK_END)
            stream.close()
            self.__stream = None
        return data


def _from_neosd(source: ROM, target: Path) -> None:
    '''Write the NeoSD image `source` as a Neo Geo arcade ROM set, using the layouts of the NeoSD plugin.'''
    unpack(source, target, catalog_layouts())


class ArcadeROM(
    ROM,
    name='Arcade ROM set in FinalBurn Neo / MAME format',
    id='arcade',
    priority=PRIORITY_HEURISTIC,
    aliases=frozenset(('mame', 'fbneo')),
    file_extensions=frozenset(('.zip', '.7z')),
    # The converter always writes a ZIP archive.
    output_extensions=frozenset({'.zip'}),
    platform=Platform.ARCADE,
    media_types=(ROMMedia.DIGITAL_DIR, ROMMedia.DIGITAL_ARCHIVE),
    supports_softpatching=False,
    converter=ROMConverter({'snk-neo-geo-aes-neosd': _from_neosd}),
    ra_hash=ArcadeRAHash,
    lr_crc=ArcadeLibretroCRC,
    multi_file=True,
):
    '''An arcade board dump composed of individually named files.'''
    __slots__ = ('__archive', '__platform', 'directory_entries')
    directory_entries: tuple[str, ...]
    whole_set = True

    @classmethod
    def _match_format(
        cls: type[ArcadeROM], file: Path | FileObjectInfo, *args: Any, skip_container_formats: Collection[str] = (), **kwargs: Any,
    ) -> FormatMatch:
        node = get_node(file, skip_container_formats=skip_container_formats) if isinstance(file, Path) else file.node
        if isinstance(node, Archive):
            return _classify(node.members)[0]
        if isinstance(node, ArchiveMemberDirectory):
            return _classify(_member_entries(node))[0]
        if isinstance(node, Directory):
            # A physical directory may be a collection of separate games. Inspect the root, or the single directory it
            # wraps if it holds nothing else, so that a collection holding one set alongside other files is not a set.
            with note_read_errors():
                entries = [p for p in node.path.iterdir() if not p.is_symlink()]
            roots = [p for p in entries if p.is_dir()]
            files = [p for p in entries if p.is_file()]
            match, _ = _classify(p.name for p in files)
            if len(roots) == 1 and not files:
                # The wrapped directory is listed directly, so the cached match also depends on its state.
                record_path_dependency(roots[0])
                with note_read_errors():
                    wrapper, _ = _classify(p.name for p in roots[0].iterdir() if not p.is_symlink() and p.is_file())
                return max(match, wrapper)
            return match
        return FormatMatch.NO_MATCH

    def __init__(self: Self, path: Path, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        node = get_node(path, skip_container_formats=self.skip_container_formats)
        if not isinstance(node, (Directory, Archive, ArchiveMemberDirectory)):
            raise InvalidFormat('An arcade ROM set requires an archive or directory')
        entries = _entries(node)
        self.directory_entries = tuple(name for name in entries if name.endswith('/'))
        names = tuple(name for name in entries if not name.endswith('/'))
        if len(set(names)) != len(names):
            raise InvalidFormat('Arcade ROM set contains duplicate member paths')
        _, self.__platform = _classify(names)
        self.__archive = _SetFile(path.name, path) if isinstance(node, Archive) else None
        members = dict(_members_below(node)) if isinstance(node, ArchiveMemberDirectory) else {}
        for name in names:
            if isinstance(node, Archive):
                self._parts[name] = _SetFile(name, node)
            elif isinstance(node, ArchiveMemberDirectory):
                self._parts[name] = _SetFile(name, node.archive, members[name])
            else:
                self._parts[name] = _SetFile(name, path / name)

    @property
    def _hash_data(self: Self) -> ROMPart | None:
        return self.__archive

    @property
    def media(self: Self) -> str:
        return ROMMedia.DIGITAL_DIR if self.__archive is None else ROMMedia.DIGITAL_ARCHIVE

    @property
    def match_views(self: Self) -> tuple[ROMView, ...]:
        return tuple(
            ROMView(name=name, role=ROMViewRole.STORED, data=part, part=name, path=part.path)
            for name, part in self.items() if isinstance(part, _SetFile)
        )

    @property
    def info(self: Self) -> InfoDict:
        files: InfoDict = {}
        hashes = {} if self._skip_info_hashes else self.hashes.components
        for name, part in self.items():
            digests: InfoDict = {k: value for k, value in hashes.get(name, {}).items()}
            files[name] = {'size': part.size, 'hashes': digests}
        return super().info | {'platform': self.__platform, 'file_count': len(self), 'files': files}


FORMATS: Final = (ArcadeROM,)
