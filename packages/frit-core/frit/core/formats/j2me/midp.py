# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Java ME MIDlet suites in JAR and JAD formats, and as a pair of both.'''

import re

from typing import TYPE_CHECKING, cast
lazy from contextlib import ExitStack
lazy from pathlib import Path
lazy from urllib.parse import unquote

from ..platform import Platform
from ...rom.base import ROM, FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.helpers.zip_package import ZIP_ERRORS, ZIP_SIGNATURE, ZIP_SIGNATURE_FIELDS, open_rom_zip
from ...types.format import PRIORITY_DIRECTORY, PRIORITY_STEP
lazy from ...file import open_file
lazy from ...file.expansion import open_zip_entry
lazy from ...file.node import FileBase, get_node, join_sibling
lazy from ...rom.base import ROMFile, ROMView, ROMViewRole
lazy from ...rom.header.exceptions import BadHeader
lazy from ...types.format import FormatMatch, InvalidFormat
lazy from ...util import preserve_stream_position, stream_lock

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping
    from typing import Any, Final, Self

    from ...file import FileObjectInfo
    from ...rom.base import ROMPart
    from ...rom.header.core import BaseHeader
    from ...types.file import ROBinary
    from ...types.info import InfoDict

_PROBE_SIZE: Final = 16 * 1024
_JAD_ATTRIBUTE: Final = re.compile(rb'(?:^|[\r\n])MIDlet-Jar-(?:URL|Size):')
_TEXT_LIMIT: Final = 1024 * 1024
_SUITE: Final = ('MIDlet-Name', 'MIDlet-Version', 'MIDlet-Vendor')
_RUNTIME: Final = ('MicroEdition-Profile', 'MicroEdition-Configuration')
_JAD: Final = ('MIDlet-Jar-URL', 'MIDlet-Jar-Size')
_MANIFEST: Final = 'META-INF/MANIFEST.MF'
_KEY: Final = re.compile('[A-Za-z0-9][A-Za-z0-9_-]*')
_LOCAL_JAR: Final = re.compile(r'[^/\\:?#\x00-\x1f\x7f]+\.jar', re.IGNORECASE)


def _parse_attributes(data: bytes, *, manifest: bool) -> frozendict[str, str]:
    if len(data) > _TEXT_LIMIT or b'\0' in data:
        raise BadHeader('Invalid Java ME metadata text')

    attributes: dict[str, str] = {}
    # Unfold JAR manifest continuations before decoding UTF-8; the
    # continuation boundary may split a multibyte character.
    lines = data.replace(b'\r\n', b'\n').replace(b'\r', b'\n')
    if manifest:
        lines = lines.partition(b'\n\n')[0].replace(b'\n ', b'')

    for line in lines.decode('utf-8-sig', errors='replace').split('\n'):
        if not line.strip():
            continue
        name, separator, value = line.partition(':')
        if not separator or not _KEY.fullmatch(name):
            raise BadHeader('Invalid Java ME attribute')
        if name in attributes:
            raise BadHeader(f'Duplicate Java ME attribute {name}')
        attributes[name] = value.strip()

    mandatory = _SUITE + (_RUNTIME + ('MIDlet-1',) if manifest else _JAD)
    if any(not attributes.get(name) for name in mandatory):
        raise BadHeader('Required Java ME attributes are missing')

    return frozendict(attributes)


class _MIDletHeader(FixedHeader, base=True, fields=()):
    '''Shared storage for parsed suite attributes.'''
    __slots__ = ('_attributes',)

    _attributes: frozendict[str, str]


def _attribute(key: str) -> Callable[[BaseHeader], str | None]:
    def read(header: BaseHeader) -> str | None:
        return cast('_MIDletHeader', header)._attributes.get(key)
    return read


def _midlets(header: BaseHeader) -> list[str]:
    return [
        value for name, value in cast('_MIDletHeader', header)._attributes.items()
        if name.startswith('MIDlet-') and name.removeprefix('MIDlet-').isascii() and name.removeprefix('MIDlet-').isdecimal()
    ]


def _jar_size(header: BaseHeader) -> int:
    return int(cast('_MIDletHeader', header)._attributes['MIDlet-Jar-Size'])


_SUITE_DATA: Final[tuple[HeaderDataMeta, ...]] = (
    *(HeaderDataMeta(name=key, parser=_attribute(key)) for key in _SUITE + _RUNTIME),
    HeaderDataMeta(name='MIDlets', parser=_midlets),
)


class JARHeader(
    _MIDletHeader,
    name='Java ME JAR manifest',
    regex=ZIP_SIGNATURE,
    fields=ZIP_SIGNATURE_FIELDS,
    data=_SUITE_DATA,
):
    '''The main attributes of a MIDlet suite manifest.'''
    __slots__ = ()

    def _init_header(self: Self, file: ROBinary) -> None:
        super()._init_header(file)
        try:
            with open_rom_zip(file) as archive, open_zip_entry(archive, archive.getinfo(_MANIFEST)) as manifest:
                data = manifest.read(_TEXT_LIMIT + 1)
                members = frozenset(archive.namelist())
        except (*ZIP_ERRORS, KeyError) as error:
            raise BadHeader('Unreadable Java ME manifest') from error

        self._attributes = _parse_attributes(data, manifest=True)
        for midlet in _midlets(self):
            entry = midlet.split(',')
            if len(entry) != 3 or not entry[0].strip() or not entry[2].strip():
                raise BadHeader('Invalid MIDlet manifest entry')
            class_path = entry[2].strip().replace('.', '/')
            if f'{class_path}.class' not in members:
                raise BadHeader(f'Missing MIDlet class {entry[2].strip()}')


class JADHeader(
    _MIDletHeader,
    name='Java ME application descriptor',
    regex=re.compile(rb'[\x09\x0a\x0d\x20-\x7e\xef]'),
    fields=(HeaderFieldMeta(name='First Byte', type=FieldType.INTEGER, size=1),),
    data=(
        *_SUITE_DATA,
        HeaderDataMeta(name='MIDlet-Jar-URL', parser=_attribute('MIDlet-Jar-URL')),
        HeaderDataMeta(name='MIDlet-Jar-Size', parser=_jar_size),
    ),
):
    '''Suite attributes and the reference to its JAR file.'''
    __slots__ = ()

    def _init_header(self: Self, file: ROBinary) -> None:
        super()._init_header(file)
        with stream_lock(file):
            file.seek(0)
            data = file.read(_TEXT_LIMIT + 1)
        self._attributes = _parse_attributes(data, manifest=False)
        size = self._attributes['MIDlet-Jar-Size']
        if not re.fullmatch('[0-9]{1,19}', size) or int(size) == 0:
            raise BadHeader('Invalid MIDlet-Jar-Size')


class JAD(
    FlatROM,
    name='Java ME Application Descriptor',
    id='j2me-jad',
    file_extensions=frozenset({'.jad'}),
    platform=Platform.JAVA_ME,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(maximum=_TEXT_LIMIT),
    headers=(JADHeader,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''A standalone application descriptor for a MIDlet suite.'''
    __slots__ = ()

    @classmethod
    def _probe_structure(cls: type[FlatROM], file: ROBinary, size: int) -> bool:
        return _JAD_ATTRIBUTE.search(file.read(_PROBE_SIZE).removeprefix(b'\xef\xbb\xbf')) is not None


class JAR(
    FlatROM,
    name='Java ME Application Archive',
    id='j2me-jar',
    priority=PRIORITY_DIRECTORY,
    file_extensions=frozenset({'.jar'}),
    platform=Platform.JAVA_ME,
    media_types=(ROMMedia.DIGITAL_ARCHIVE,),
    file_size=FileSizeConstraint(minimum=22),
    headers=(JARHeader,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''A ZIP-format archive holding a Java ME MIDlet suite.'''
    __slots__ = ()


def _referenced_jar(descriptor: JADHeader) -> str | None:
    '''The name of the JAR file that a descriptor refers to, or None if it is not one in the directory of the descriptor.'''
    name = unquote(descriptor._attributes['MIDlet-Jar-URL'].removeprefix('./'))
    return name if _LOCAL_JAR.fullmatch(name) else None


def _find_jar(path: Path, descriptor: JADHeader, skip_container_formats: Collection[str]) -> Path:
    '''Find the JAR file of the descriptor at `path`.

       This is the file that the descriptor refers to, or otherwise the one
       with the name of the descriptor, as the URL often gives the location
       that the suite was originally downloaded from. Files that do not hold
       a MIDlet suite are passed over. Raises InvalidFormat if there is no
       such file.'''
    names = (_referenced_jar(descriptor), f'{path.stem}.jar', f'{path.stem}.JAR')
    for name in dict.fromkeys(filter(None, names)):
        target = join_sibling(path.parent, name, skip_container_formats)
        if (
            isinstance(get_node(target, skip_container_formats=skip_container_formats), FileBase)
            and JAR.file_match(target, skip_container_formats=skip_container_formats) is FormatMatch.FULL_MATCH
        ):
            return target
    raise InvalidFormat(f'{path} has no matching JAR file')


class JADJAR(
    ROM,
    name='Java ME Application with JAD Descriptor',
    id='j2me-jad-jar',
    # An archive holding both files also matches as the JAR file on its own, so unlike other multi-file formats, this has
    # to be preferred over the format of the JAR file.
    priority=PRIORITY_DIRECTORY - PRIORITY_STEP,
    file_extensions=frozenset({'.jad'}),
    platform=Platform.JAVA_ME,
    media_types=(ROMMedia.DIGITAL_FILE,),
    multi_file=True,
    supports_softpatching=False,
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''An application descriptor together with the JAR file of its MIDlet suite.

       The parts are named after the two files. The files do not have to
       agree about the size of the JAR file and the identity of the suite,
       as emulators do not require it, but `mismatches` lists where they
       differ.'''
    __slots__ = (
        '__descriptor',
        '__jar_path',
        '__manifest',
    )

    @classmethod
    def _match_format(
        cls: type[JADJAR], file: Path | FileObjectInfo, *args: Any,
        skip_container_formats: Collection[str] = (), **kwargs: Any,
    ) -> FormatMatch:
        path = file if isinstance(file, Path) else file.path
        if path.suffix.lower() != '.jad':
            return FormatMatch.NO_MATCH
        try:
            with open_file(path, skip_container_formats=skip_container_formats) as opened:
                descriptor = JADHeader(opened.file)
            _find_jar(path, descriptor, skip_container_formats)
        except (BadHeader, InvalidFormat, OSError):
            return FormatMatch.BAD_STRUCTURE
        return FormatMatch.FULL_MATCH

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        with ExitStack() as resources:
            opened = resources.enter_context(open_file(path, skip_container_formats=self.skip_container_formats))
            self._parts[path.name] = jad = ROMFile(file=opened.file, name=path.name)
            with preserve_stream_position(jad):
                self.__descriptor = JADHeader(jad)

            self.__jar_path = _find_jar(path, self.__descriptor, self.skip_container_formats)
            opened = resources.enter_context(open_file(self.__jar_path, skip_container_formats=self.skip_container_formats))
            self._parts[self.__jar_path.name] = jar = ROMFile(file=opened.file, name=self.__jar_path.name)
            with preserve_stream_position(jar):
                self.__manifest = JARHeader(jar)
            resources.pop_all()

    @property
    def headers(self: Self) -> frozendict[str, JADHeader | JARHeader]:
        '''Mapping of header names to the headers of the descriptor and the JAR file.'''
        return frozendict({header.META.name: header for header in (self.__descriptor, self.__manifest)})

    @property
    def attributes(self: Self) -> frozendict[str, str]:
        '''The attributes of the suite as an application sees them.

           These are those of the manifest and the descriptor. The descriptor
           takes precedence, as JSR 118 specifies for untrusted suites.'''
        return self.__manifest._attributes | self.__descriptor._attributes

    @property
    def mismatches(self: Self) -> tuple[str, ...]:
        '''The names of the attributes of the descriptor that have to match the JAR file, but do not.'''
        descriptor = self.__descriptor._attributes
        differing = [name for name in _SUITE if descriptor[name] != self.__manifest._attributes[name]]
        if _jar_size(self.__descriptor) != self[self.__jar_path.name].size:
            differing.append('MIDlet-Jar-Size')
        return tuple(differing)

    @property
    def _hash_data(self: Self) -> ROMPart:
        # RetroArch identifies the descriptor that is opened, and does not follow it to the JAR file.
        return self[self.path.name]

    @property
    def primary_path(self: Self) -> Path:
        return self.path

    @property
    def secondary_paths(self: Self) -> tuple[Path, ...]:
        return (self.__jar_path,)

    @property
    def _storage_hash_paths(self: Self) -> tuple[Path, ...]:
        return (self.path, self.__jar_path)

    @property
    def renamable_files(self: Self) -> Mapping[Path, str]:
        '''The files that can be renamed together, as described for frit.core.rom.base.ROM.

           The JAR file has to keep its name if the descriptor refers to it.
           The descriptor then also has to if both share a name, as some
           emulators only find the one by the name of the other, ignoring
           case.'''
        if self.__jar_path.name != _referenced_jar(self.__descriptor):
            return frozendict({path: path.suffix for path in (self.path, self.__jar_path)})
        if self.__jar_path.stem.casefold() == self.path.stem.casefold():
            return frozendict()
        return frozendict({self.path: self.path.suffix})

    @property
    def match_views(self: Self) -> tuple[ROMView, ...]:
        return tuple(
            ROMView(name=name, role=ROMViewRole.STORED, data=part, part=name, path=self._stored_path(part)) for name, part in self.items()
        )

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'headers': {name: header.info for name, header in self.headers.items()},
            'attributes': {name: value for name, value in self.attributes.items()},
            'mismatches': self.mismatches,
        }


FORMATS: Final = (JAD, JADJAR, JAR)
