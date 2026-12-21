# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Structure and metadata of Sinclair ZX Spectrum disk and Microdrive images.'''

from typing import TYPE_CHECKING
from zlib import crc32

from .._helpers.mfm import MFMHeader
from ...rom.header.exceptions import BadHeader
from ...util import le_int, read_bounded, skip_bounded

if TYPE_CHECKING:
    from typing import Final

    from ...types.file import ROBinary
    from ...types.info import InfoDict

MGT_SIZE: Final = 80 * 2 * 10 * 512
SAD_MAGIC: Final = b"Aley's disk backup"
HDF_MAGIC: Final = b'RS-IDE\x1a'
MDR_SECTOR_SIZE: Final = 543
_TRD_GEOMETRY: Final = {0x16: (80, 2), 0x17: (40, 2), 0x18: (80, 1), 0x19: (40, 1)}


def _geometry(tracks: int, sides: int, sectors: int, sector_size: int) -> InfoDict:
    return {'tracks': tracks, 'sides': sides, 'sectors_per_track': sectors, 'sector_size': sector_size}


def scl(source: ROBinary, size: int) -> InfoDict:
    '''Read the SCL catalog and validate its additive checksum.'''
    header = read_bounded(source, 9)
    if header[:8] != b'SINCLAIR' or header[8] > 128:
        raise ValueError('Invalid SCL header')
    entries = [read_bounded(source, 14) for _ in range(header[8])]
    remaining = sum(entry[13] for entry in entries) * 256
    if source.tell() + remaining + 4 != size:
        raise ValueError('SCL catalog and image size disagree')
    checksum = sum(header) + sum(map(sum, entries))
    while remaining:
        count = min(65536, remaining)
        checksum += sum(read_bounded(source, count))
        remaining -= count
    if checksum & 0xffffffff != le_int(read_bounded(source, 4), 0, 4):
        raise ValueError('Invalid SCL checksum')
    return {'file_count': len(entries), 'file_names': tuple(_trdos_name(entry) for entry in entries)}


def _trdos_name(entry: bytes) -> str:
    return entry[:8].decode('latin-1').rstrip(' \0') + '.' + chr(entry[8])


def trd(source: ROBinary, size: int) -> InfoDict:
    '''Read the TR-DOS directory and disk information sector.'''
    directory = read_bounded(source, 0x800)
    volume = read_bounded(source, 0x100)
    geometry = _TRD_GEOMETRY.get(volume[0xe3])
    if geometry is None or volume[0xe7] != 0x10:
        raise ValueError('Missing TR-DOS volume descriptor')
    tracks, sides = geometry
    if size % 256 or size > tracks * sides * 4096:
        raise ValueError('TRD size does not fit its volume geometry')
    entries = []
    for offset in range(0, len(directory), 16):
        entry = directory[offset:offset + 16]
        if not entry[0]:
            break
        if entry[0] != 1:
            entries.append(_trdos_name(entry))
    return _geometry(tracks, sides, 16, 256) | {'volume_name': volume[0xf5:0xfd].decode('latin-1').rstrip(' \0'),
                                               'file_names': tuple(entries), 'free_sectors': le_int(volume, 0xe5)}


def mgt(source: ROBinary, size: int) -> InfoDict:
    '''Read the geometry of an alternating-sides +D/DISCiPLE dump.'''
    if size != MGT_SIZE:
        raise ValueError('Invalid MGT disk size')
    return _geometry(80, 2, 10, 512) | {'track_order': 'alternating sides'}


def img(source: ROBinary, size: int) -> InfoDict:
    '''Read the geometry of a sequential-sides +D/DISCiPLE dump.'''
    if size != MGT_SIZE:
        raise ValueError('Invalid IMG disk size')
    return _geometry(80, 2, 10, 512) | {'track_order': 'sequential sides'}


def opd(source: ROBinary, size: int) -> InfoDict:
    '''Read the geometry of a single- or double-sided Opus Discovery dump.'''
    if size not in (184320, 368640):
        raise ValueError('Invalid Opus Discovery disk size')
    return _geometry(40, size // 184320, 18, 256) | {'track_order': 'sequential sides'}


def _didaktik(source: ROBinary, size: int, tracks: int) -> InfoDict:
    if size != tracks * 2 * 9 * 512:
        raise ValueError('Invalid Didaktik disk size')
    boot_sector = read_bounded(source, 512)
    metadata = _geometry(tracks, 2, 9, 512)
    if boot_sector[204:208] == b'SDOS':
        metadata['volume_name'] = boot_sector[192:202].decode('latin-1').rstrip(' \0')
    return metadata


def d40(source: ROBinary, size: int) -> InfoDict:
    '''Read the geometry and optional MDOS volume name of a 40-track disk.'''
    return _didaktik(source, size, 40)


def d80(source: ROBinary, size: int) -> InfoDict:
    '''Read the geometry and optional MDOS volume name of an 80-track disk.'''
    return _didaktik(source, size, 80)


def fdi(source: ROBinary, size: int) -> InfoDict:
    '''Read the FDI variable-length track and sector tables.'''
    header = read_bounded(source, 14)
    tracks, sides, description, data_start, extra = (le_int(header, offset) for offset in range(4, 14, 2))
    table_start = 14 + extra
    table_end = description or data_start
    if header[:3] != b'FDI' or header[3] > 1 or not tracks or not sides or not table_start <= table_end <= data_start <= size:
        raise ValueError('Invalid FDI geometry or offsets')
    if tracks * sides * 7 > table_end - table_start:
        raise ValueError('Truncated FDI track table')
    source.seek(table_start)
    sector_count = 0
    for _ in range(tracks * sides):
        track = read_bounded(source, 7)
        count = track[6]
        if source.tell() + count * 7 > table_end:
            raise ValueError('Truncated FDI sector table')
        track_start = data_start + le_int(track, 0, 4)
        for _ in range(count):
            sector = read_bounded(source, 7)
            if sector[3] > 7 or track_start + le_int(sector, 5) + (128 << sector[3]) > size:
                raise ValueError('FDI sector extends past the image')
        sector_count += count
    text = ''
    if description:
        source.seek(description)
        text = read_bounded(source, data_start - description).split(b'\0', 1)[0].decode('latin-1')
    return {'tracks': tracks, 'sides': sides, 'sectors': sector_count, 'description': text, 'write_protected': bool(header[3])}


_UDI_MASKS: Final = {0: 1, 1: 1, 2: 2, 0x80: 2, 0x81: 2, 0x82: 3}


def udi(source: ROBinary, size: int) -> InfoDict:
    '''Read UDI geometry, track framing and trailing CRC.'''
    header = read_bounded(source, 16)
    end = size - 4
    if header[:4] != b'UDI!' or le_int(header, 4, 4) != end or header[8] not in (0, 1) or header[10] > 1:
        raise ValueError('Invalid UDI header')
    skip_bounded(source, le_int(header, 12, 4), end)
    tracks, sides = header[9] + 1, header[10] + 1
    track_types = set()
    physical_tracks = 0
    while source.tell() < end:
        kind = read_bounded(source, 1)[0]
        length = le_int(read_bounded(source, 2), 0)
        track_types.add(kind)
        if kind in _UDI_MASKS:
            payload = length + _UDI_MASKS[kind] * ((length + 7) // 8)
        elif kind == 0x83:
            aligned = length & ~7
            payload = 2 + ((length & 7) + 1) * (aligned + aligned // 8)
        elif kind == 0xe0:
            payload = length * 9
        elif kind == 0xf0:
            payload = 4 + length
        else:
            raise ValueError('Unknown UDI track type')
        skip_bounded(source, payload, end)
        if kind != 0x83:
            physical_tracks += 1
    if physical_tracks != tracks * sides:
        raise ValueError('UDI track count does not match its geometry')
    checksum = le_int(read_bounded(source, 4), 0, 4)
    source.seek(0)
    calculated = 0xffffffff
    remaining = end
    while remaining:
        count = min(65536, remaining)
        calculated = crc32(read_bounded(source, count), calculated)
        remaining -= count
    return {'version': f'1.{header[8]}', 'tracks': tracks, 'sides': sides, 'track_types': tuple(sorted(track_types)),
            'checksum_valid': checksum == calculated}


def sad(source: ROBinary, size: int) -> InfoDict:
    '''Read Aley Keprt’s SAD header and check its raw sector geometry.'''
    header = read_bounded(source, 22)
    sides, tracks, sectors, units = header[18:]
    sector_size = units * 64
    if header[:18] != SAD_MAGIC or not all((sides, tracks, sectors, units)) or size != 22 + sides * tracks * sectors * sector_size:
        raise ValueError('Invalid SAD header or disk geometry')
    return _geometry(tracks, sides, sectors, sector_size)


def _td_crc(data: bytes) -> int:
    crc = 0
    for value in data:
        crc ^= value << 8
        for _ in range(8):
            crc = ((crc << 1) ^ (0xa097 if crc & 0x8000 else 0)) & 0xffff
    return crc


def td0(source: ROBinary, size: int) -> InfoDict:
    '''Read a TeleDisk header and the record structure of normal-compression images.'''
    header = read_bounded(source, 12)
    if header[:2] not in (b'TD', b'td') or not header[9] or _td_crc(header[:10]) != le_int(header, 10):
        raise ValueError('Invalid TeleDisk header')
    major, minor = divmod(header[4], 10)
    advanced = header[:2] == b'td'
    metadata: InfoDict = {'version': f'{major}.{minor}', 'volume': header[2], 'data_rate_code': header[5],
                          'drive_type': header[6], 'sides': header[9], 'advanced_compression': advanced}
    if advanced:
        if size <= 12:
            raise ValueError('Empty TeleDisk compressed stream')
        return metadata
    if header[7] & 0x80:
        comment = read_bounded(source, 10)
        metadata['comment'] = read_bounded(source, le_int(comment, 2)).rstrip(b'\0').replace(b'\0', b'\n').decode('cp437')
    tracks = sectors = 0
    while (count := read_bounded(source, 1)[0]) != 0xff:
        read_bounded(source, 3)
        tracks += 1
        sectors += count
        for _ in range(count):
            sector = read_bounded(source, 6)
            if sector[3] <= 6 and not sector[4] & 0x30:
                length = le_int(read_bounded(source, 2), 0)
                if not length or read_bounded(source, 1)[0] > 2:
                    raise ValueError('Invalid TeleDisk sector encoding')
                skip_bounded(source, length - 1, size)
    return metadata | {'tracks': tracks, 'sectors': sectors}


def mfm(source: ROBinary, size: int) -> InfoDict:
    '''Read an HxC MFM floppy header and track table.'''
    del size
    try:
        header = MFMHeader(source)
    except BadHeader as exc:
        raise ValueError(str(exc)) from exc
    return {'tracks': header.tracks, 'sides': header.sides, 'rpm': header.rpm}


def hdf(source: ROBinary, size: int) -> InfoDict:
    '''Read the Ramsoft IDE header and stored sector geometry.'''
    header = read_bounded(source, 128)
    revision = header[7]
    offset = le_int(header, 9)
    sector_size = 256 if header[8] & 1 else 512
    if header[:7] != HDF_MAGIC or revision not in (0x10, 0x11):
        raise ValueError('Invalid HDF signature or revision')
    minimum_offset = 128 if revision == 0x10 else 534
    if not minimum_offset <= offset <= size or (size - offset) % sector_size:
        raise ValueError('Invalid HDF data offset or sector count')
    return {'version': f'1.{revision & 15}', 'data_offset': offset, 'sector_size': sector_size,
            'sectors': (size - offset) // sector_size, 'cylinders': le_int(header, 24),
            'heads': le_int(header, 28), 'sectors_per_track': le_int(header, 34)}


def mdr(source: ROBinary, size: int) -> InfoDict:
    '''Read Microdrive sector descriptors and the optional write-protect byte.'''
    sectors, remainder = divmod(size, MDR_SECTOR_SIZE)
    if remainder == 2:
        source.seek(size - 1)
        if read_bounded(source, 1) == b'\0':
            remainder = 1
        source.seek(0)
    if not 10 <= sectors <= 254 or remainder > 1:
        raise ValueError('Invalid MDR cartridge length')
    labels = set()
    for _ in range(sectors):
        header = read_bounded(source, 15)
        if header[0] & 1 and 1 <= header[1] <= 254:
            labels.add(header[4:14].decode('latin-1').rstrip(' \0'))
        skip_bounded(source, MDR_SECTOR_SIZE - 15, size)
    protected = bool(read_bounded(source, 1)[0]) if remainder else False
    return {'sectors': sectors, 'write_protected': protected, 'cartridge_labels': tuple(sorted(labels - {''}))}
