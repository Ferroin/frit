# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Java ME MIDlet suites in JAR and JAD formats.'''

import re

from typing import TYPE_CHECKING, cast

from ..platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.helpers.zip_package import ZIP_ERRORS, ZIP_SIGNATURE, ZIP_SIGNATURE_FIELDS, open_rom_zip
from ...types.format import PRIORITY_DIRECTORY
lazy from ...file.expansion import open_zip_entry
lazy from ...rom.header.exceptions import BadHeader
lazy from ...util import stream_lock

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final, Self

    from ...rom.header.core import BaseHeader
    from ...types.file import ROBinary

_PROBE_SIZE: Final = 16 * 1024
_JAD_ATTRIBUTE: Final = re.compile(rb'(?:^|[\r\n])MIDlet-Jar-(?:URL|Size):')
_TEXT_LIMIT: Final = 1024 * 1024
_SUITE: Final = ('MIDlet-Name', 'MIDlet-Version', 'MIDlet-Vendor')
_RUNTIME: Final = ('MicroEdition-Profile', 'MicroEdition-Configuration')
_JAD: Final = ('MIDlet-Jar-URL', 'MIDlet-Jar-Size')
_MANIFEST: Final = 'META-INF/MANIFEST.MF'
_KEY: Final = re.compile('[A-Za-z0-9][A-Za-z0-9_-]*')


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


FORMATS: Final = (JAD, JAR)
