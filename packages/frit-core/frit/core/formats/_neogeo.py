# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Reversible Neo Geo chip layouts for NeoSD and arcade conversion.'''

import re

from contextlib import contextmanager
from dataclasses import dataclass, replace
from functools import cache
from threading import Lock
from typing import TYPE_CHECKING
lazy import hashlib
lazy import struct
lazy import zlib

lazy from pathlib import Path
lazy from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

lazy from ..types.format import InvalidFormat

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from typing import BinaryIO, ClassVar, Final, Self

    from ..rom.base import ROM, ROMPart

_REGIONS: Final = ('p', 's', 'm', 'v1', 'v2', 'c')
_SOCKET: Final = re.compile(r'(?:^|[._-])([psmvc])([0-9]{1,2})(?:\.(?:bin|rom))?$', re.I)
_GENERIC_LABEL: Final = re.compile(r'([0-9a-f]{3,8})-([psmvc][0-9]+)\.\2')
_BIOS: Final = re.compile(r'(?:uni-bios[_-][0-9][._0-9a-z]*\.rom|sp-(?:s[123]?|u2|e|j[23]|45)\.sp1|sp-1v1_3db8c\.bin|'
                          r'sp1-(?:j3\.bin|u[234](?:\.bin)?)|sp1\.jipan\.1024|neo-(?:epo|po)\.bin|neodebug\.bin|neopen\.sp1|japan-j3\.bin|vs-bios\.rom|'
                          r'000-lo\.lo|sfix\.sfix|sm1\.sm1)', re.I)


@dataclass(frozen=True, slots=True, kw_only=True)
class Chip:
    name: str
    size: int
    crc: str
    sha1: str
    region: int = 0
    offset: int = 0
    swap: bool = False

    def matches(self: Self, other: Chip) -> bool:
        if self.size != other.size:
            return False
        checks = [a == b for a, b in ((self.crc, other.crc), (self.sha1, other.sha1)) if a and b]
        return bool(checks) and all(checks)

    @property
    def span(self: Self) -> slice:
        stride = 2 if self.region == 5 else 1
        return slice(self.offset, self.offset + self.size * stride, stride)

    def transform(self: Self, data: bytes) -> bytes:
        if self.swap:
            middle = self.size // 2
            return data[middle:] + data[:middle]
        return data


@dataclass(frozen=True, slots=True, kw_only=True)
class Layout:
    name: str
    chips: tuple[Chip, ...]
    year: str = ''
    publisher: str = ''
    title: str = ''
    shared_v1: int = 0

    @property
    def sizes(self: Self) -> tuple[int, ...]:
        sizes = [0] * 6
        for chip in self.chips:
            sizes[chip.region] += chip.size
        return tuple(sizes)

    def match(self: Self, parts: Sequence[Chip]) -> tuple[Chip, ...]:
        '''Match the whole set, preferring original labels when two chips have identical data.'''
        if len(parts) != len(self.chips):
            return ()
        remaining = list(parts)
        matches = []
        for chip in self.chips:
            candidates = [part for part in remaining if chip.matches(part)]
            if not candidates:
                return ()
            part = min(candidates, key=lambda p: (p.name != chip.name, p.name))
            matches.append(part)
            remaining.remove(part)
        return tuple(matches)


@cache
def builtin_catalog() -> tuple[Layout, ...]:
    layouts = []
    for entry in (Path(__file__).parent / 'snk' / 'neogeo-layouts.txt').read_text(encoding='utf-8').split('\n@')[1:]:
        header, *rows = entry.splitlines()
        name, year, publisher, title, shared_v1 = header.split('\t')
        chips = []
        for row in rows:
            region, offset, size, swap, crc, sha1, label = row.split(maxsplit=6)
            chips.append(Chip(name=label, size=int(size, 16), crc=crc, sha1=sha1, region=int(region), offset=int(offset, 16), swap=swap == '1'))
        layouts.append(Layout(name=name, year=year, publisher=publisher, title=title, shared_v1=int(shared_v1, 16), chips=tuple(chips)))
    return tuple(layouts)


def socket_layout(chips: Sequence[Chip]) -> tuple[Chip, ...]:
    '''Infer linear regions, separate V banks and paired sprite lanes from socket labels.'''
    sockets: dict[tuple[int, int], Chip] = {}
    for chip in chips:
        match = _SOCKET.search(chip.name)
        if not match:
            raise InvalidFormat(f'Unknown Neo Geo chip socket: {chip.name}')
        role, digits = match.groups()
        bank = int(digits)
        role = role.lower()
        if role == 'v':
            role = 'v2' if len(digits) == 2 and digits[0] == '2' else 'v1'
        key = (_REGIONS.index(role), bank)
        if key in sockets:
            raise InvalidFormat(f'Duplicate Neo Geo socket: {chip.name}')
        sockets[key] = chip
    offsets = [0] * 6
    result = []
    for (region, bank), chip in sorted(sockets.items()):
        offset = offsets[region]
        if region == 5:
            if bank % 2:
                partner = sockets.get((region, bank + 1))
                even_size = partner.size if partner else 0
                if chip.size - even_size not in (0, 1):
                    raise InvalidFormat('Incompatible Neo Geo sprite lanes')
            else:
                if (region, bank - 1) not in sockets:
                    raise InvalidFormat('Missing odd Neo Geo sprite lane')
                offset -= sockets[region, bank - 1].size - 1
        result.append(replace(chip, region=region, offset=offset))
        offsets[region] += chip.size
    return tuple(result)


_CATALOG_LOCK: Final = Lock()


class Catalog:
    '''The NeoSD plugin owns the optional DAT path for both conversion directions.'''
    __slots__ = ()
    path: ClassVar[Path | None] = None
    _generation: ClassVar[int] = 0

    @classmethod
    def layouts(cls: type[Catalog]) -> tuple[Layout, ...]:
        with _CATALOG_LOCK:
            path = cls.path
            generation = cls._generation
        return builtin_catalog() if path is None else _dat_catalog(path, generation)


def _safe_label(name: str) -> bool:
    return bool(name and name not in ('.', '..') and not re.search(r'[\\/:\x00-\x1f]', name))


@cache
def _dat_catalog(path: Path, _generation: int = 0) -> tuple[Layout, ...]:
    try:
        from frit.dat.registry import DATABASE_REGISTRY
    except ImportError as exc:
        raise InvalidFormat('The NeoSD layout DAT requires frit-dat') from exc
    if not path.is_file():
        raise InvalidFormat(f'Layout DAT file does not exist: {path}')
    fmt = DATABASE_REGISTRY.best_format(path)
    if fmt is None:
        raise InvalidFormat(f'Unrecognized NeoSD layout DAT: {path}')
    layouts = []
    for entry in fmt(path):
        chips = []
        for item in entry.items:
            if _BIOS.fullmatch(item.name):
                continue
            crc = item.hashes.get('crc32', '')
            sha1 = item.hashes.get('sha1', '')
            if not (_safe_label(item.name) and item.size and (crc or sha1) and item.kind == 'rom' and item.dump_status in ('good', 'verified')):
                break
            chips.append(Chip(name=item.name, size=item.size, crc=crc, sha1=sha1))
        else:
            if not chips or len({c.name.lower() for c in chips}) != len(chips):
                continue
            shared_v1 = 0
            for known in builtin_catalog():
                if matches := known.match(chips):
                    shared_v1 = known.shared_v1
                    wired = tuple(replace(c, name=m.name) for c, m in zip(known.chips, matches, strict=True))
                    break
            else:
                try:
                    wired = socket_layout(chips)
                except InvalidFormat:
                    continue
            if not any(chip.region == 0 for chip in wired):
                continue
            layouts.append(Layout(name=entry.name, title=entry.description or entry.name, chips=wired, shared_v1=shared_v1,
                                  year=str(entry.extra.get('year', '')), publisher=str(entry.extra.get('manufacturer', ''))))
    if not layouts:
        raise InvalidFormat(f'No usable Neo Geo layouts in {path}')
    return tuple(sorted(layouts, key=lambda layout: layout.name))


def configure_catalog(path: str | None) -> None:
    with _CATALOG_LOCK:
        Catalog.path = Path(path).expanduser() if path else None
        Catalog._generation += 1
        _dat_catalog.cache_clear()


def _identify(name: str, data: bytes) -> Chip:
    return Chip(name=name, size=len(data), crc=f'{zlib.crc32(data):08x}', sha1=hashlib.sha1(data, usedforsecurity=False).hexdigest())


def _read(part: ROMPart) -> bytes:
    position = part.tell()
    try:
        part.seek(0)
        return part.read()
    finally:
        part.seek(position)


@contextmanager
def _output(target: Path) -> Iterator[BinaryIO]:
    '''Create a new destination exclusively and remove partial writes on failure.'''
    output = target.open('xb')
    try:
        with output:
            yield output
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def pack(source: ROM, target: Path) -> None:
    data = {}
    parents = set()
    for member, part in source.items():
        parent, _, name = member.rpartition('/')
        if _BIOS.fullmatch(name):
            continue
        if name in data:
            raise InvalidFormat(f'Duplicate Neo Geo chip: {name}')
        data[name] = _read(part)
        parents.add(parent)
    if len(parents) != 1:
        raise InvalidFormat('Expected one Neo Geo cartridge set')
    parts = tuple(_identify(name, raw) for name, raw in data.items())
    label_ngh = None
    for layout in sorted(Catalog.layouts(), key=lambda candidate: candidate.name != source.path.stem):
        matches = layout.match(parts)
        if matches:
            break
    else:
        chips = socket_layout(parts)
        prefixes = {match[1] if (match := _GENERIC_LABEL.fullmatch(c.name)) else '' for c in chips}
        if len(prefixes) == 1 and '' not in prefixes:
            label_ngh = int(prefixes.pop(), 16)
        elif not any(chip.region == 0 for chip in chips):
            raise InvalidFormat('Missing Neo Geo program ROM')
        layout = Layout(name=source.path.stem, chips=chips)
        matches = chips
    regions = tuple(bytearray(size) for size in layout.sizes)
    for chip, part_info in zip(layout.chips, matches, strict=True):
        regions[chip.region][chip.span] = chip.transform(data[part_info.name])
    header = bytearray(0x1000)
    if layout.shared_v1:
        # On shared-bus boards V2 addresses the entire sample bank, including V1.
        regions = (*regions[:3], regions[3][:layout.shared_v1], regions[3], regions[5])
    ngh = int.from_bytes(regions[0][0x108:0x10a], 'little') if label_ngh is None else label_ngh
    year = int(layout.year) if layout.year.isdecimal() and len(layout.year) == 4 else 0
    struct.pack_into('<4s10I', header, 0, b'NEO\x01', *map(len, regions), year, 0, 0, ngh)
    header[0x2c:0x4d] = (layout.title or layout.name).encode('latin-1', 'replace')[:33].ljust(33, b'\0')
    header[0x4d:0x5e] = layout.publisher.encode('latin-1', 'replace')[:17].ljust(17, b'\0')
    with _output(target) as output:
        output.write(header)
        output.writelines(regions)


def _region_fits(region: memoryview, length: int) -> bool:
    if len(region) == length:
        return True
    if not length or length > len(region) or 1 << (length - 1).bit_length() != len(region):
        return False
    padding = region[length:]
    return padding[0] in (0, 255) and padding.count(padding[0]) == len(padding)


def unpack(source: ROM, target: Path) -> None:
    raw = _read(source['patched'])
    if len(raw) < 0x1000 or raw[:4] != b'NEO\x01':
        raise InvalidFormat('Invalid NeoSD header')
    sizes = struct.unpack_from('<6I', raw, 0x04)
    if len(raw) != 0x1000 + sum(sizes) or not any(sizes):
        raise InvalidFormat('NeoSD region sizes do not match the payload')
    start = 0x1000
    regions = []
    for size in sizes:
        regions.append(memoryview(raw)[start:start + size])
        start += size
    files: dict[str, bytes] = {}
    # Prefer exact extents when another revision happens to share a padded prefix.
    for layout in sorted(Catalog.layouts(), key=lambda candidate: candidate.sizes != sizes):
        chip_regions = regions
        if layout.shared_v1 and sizes[4]:
            if sizes[3] != layout.shared_v1 or regions[3] != regions[4][:sizes[3]]:
                continue
            chip_regions = [*regions[:3], regions[4], regions[4][:0], regions[5]]
        if not all(_region_fits(region, length) for region, length in zip(chip_regions, layout.sizes, strict=True)):
            continue
        for chip in layout.chips:
            data = chip.transform(bytes(chip_regions[chip.region][chip.span]))
            if not chip.matches(_identify(chip.name, data)):
                files.clear()
                break
            files[chip.name] = data
        else:
            break
    else:
        prefix = f'{struct.unpack_from("<I", raw, 0x28)[0]:03x}'
        for index, socket in enumerate(('p1', 's1', 'm1', 'v11', 'v21')):
            if sizes[index]:
                files[f'{prefix}-{socket}.{socket}'] = bytes(regions[index])
        for lane, socket in enumerate(('c1', 'c2')):
            if sizes[5] > lane:
                files[f'{prefix}-{socket}.{socket}'] = bytes(regions[5][lane::2])
    with _output(target) as output, ZipFile(output, 'w') as archive:
        for name, data in files.items():
            archive.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
