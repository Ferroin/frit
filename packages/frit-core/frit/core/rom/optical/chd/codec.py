# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Hunk codecs for CHD files.

   Each codec is identified by the four-character tag stored in CHD v5
   headers. CHD v3 and v4 files use numeric compression identifiers, which
   are mapped onto the equivalent v5 codecs by `LEGACY_CODECS`.

   Codecs are instantiated per CHD file with its hunk size, allowing them to
   retain state between hunks. Only decompression is currently implemented;
   a future writer can extend `CHDCodec` with a matching `compress()` method.
   The `avhu` A/V Huffman codec is recognized by `CODEC_NAMES` but has no
   implementation, so `get_codec()` raises NotImplementedError for it.
'''

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING
lazy import lzma
lazy import zlib

lazy from compression import zstd

lazy from ._bitstream import BitReader, HuffmanDecoder
lazy from ._ecc import SYNC, regenerate_many
lazy from ._flac_backend import select as select_flac, select_encoder as select_flac_encoder
lazy from ._native import encode_huff, extract_frames, strip_cd_ecc

if TYPE_CHECKING:
    from typing import ClassVar, Final, Self

# Sizes of the components of a CD frame as stored in CHD files.
CD_SECTOR_SIZE: Final = 2352
CD_SUBCODE_SIZE: Final = 96
CD_FRAME_SIZE: Final = CD_SECTOR_SIZE + CD_SUBCODE_SIZE

CODEC_NAMES: Final = frozendict({
    'zlib': 'Deflate',
    'zstd': 'Zstandard',
    'lzma': 'LZMA',
    'huff': 'Huffman',
    'flac': 'FLAC',
    'cdzl': 'CD Deflate',
    'cdzs': 'CD Zstandard',
    'cdlz': 'CD LZMA',
    'cdfl': 'CD FLAC',
    'avhu': 'A/V Huffman',
})


class CHDCodec(ABC):
    '''Base class for CHD hunk codecs.'''
    __slots__ = ('_hunk_bytes',)

    TAG: ClassVar[str]

    def __init__(self: Self, hunk_bytes: int) -> None:
        self._hunk_bytes = hunk_bytes

    @property
    def name(self: Self) -> str:
        return CODEC_NAMES[self.TAG]

    @abstractmethod
    def decompress(self: Self, data: bytes, length: int) -> bytes:
        '''Decompress `data` into exactly `length` bytes.

           Raises ValueError if the data is corrupt or decompresses to a
           different length.'''

    @abstractmethod
    def compress(self: Self, data: bytes) -> bytes:
        '''Compress a hunk of `data`.'''

    def decompress_partial(self: Self, data: bytes, length: int) -> tuple[bytes, bool]:
        '''Decompress `data` into exactly `length` bytes, possibly omitting redundant data.

           Codecs that store data that can be recomputed may leave it zeroed
           when that is faster, such as the P/Q parity of CD sectors. Returns
           the data, and whether it is complete. By default, this is the same
           as decompress(), and the data is always complete.'''
        return self.decompress(data, length), True


def _exact(data: bytes, length: int) -> bytes:
    if len(data) != length:
        raise ValueError('Decompressed CHD data has an unexpected length')
    return data


class ZlibCodec(CHDCodec):
    '''Raw Deflate streams without zlib headers.'''
    __slots__ = ()

    TAG = 'zlib'

    def decompress(self: Self, data: bytes, length: int) -> bytes:
        try:
            # Unused trailing input is ignored, as it is by MAME.
            return _exact(zlib.decompressobj(-15).decompress(data, length), length)
        except zlib.error as exc:
            raise ValueError(f'Corrupt Deflate data: {exc}') from exc

    def compress(self: Self, data: bytes) -> bytes:
        compressor = zlib.compressobj(9, zlib.DEFLATED, -15)
        return compressor.compress(data) + compressor.flush()


class ZstdCodec(CHDCodec):
    '''Single Zstandard frames.'''
    __slots__ = ()

    TAG = 'zstd'

    def decompress(self: Self, data: bytes, length: int) -> bytes:
        try:
            decompressor = zstd.ZstdDecompressor()
            return _exact(decompressor.decompress(data, length), length)
        except zstd.ZstdError as exc:
            raise ValueError(f'Corrupt Zstandard data: {exc}') from exc

    def compress(self: Self, data: bytes) -> bytes:
        return zstd.compress(data)


def _lzma_dictionary_size(hunk_bytes: int) -> int:
    '''Replicate the LZMA SDK dictionary sizing MAME uses for level 8 and its hunk size.'''
    for shift in range(11, 31):
        if hunk_bytes <= 2 << shift:
            return 2 << shift
        if hunk_bytes <= 3 << shift:
            return 3 << shift
    return 1 << 26


class LZMACodec(CHDCodec):
    '''Raw LZMA streams using MAME's fixed encoder properties and no end marker.'''
    __slots__ = ('_filters',)

    TAG = 'lzma'

    def __init__(self: Self, hunk_bytes: int) -> None:
        super().__init__(hunk_bytes)
        self._filters = ({
            'id': lzma.FILTER_LZMA1,
            'dict_size': min(_lzma_dictionary_size(hunk_bytes), 1 << 26),
            'lc': 3,
            'lp': 0,
            'pb': 2,
        },)

    def decompress(self: Self, data: bytes, length: int) -> bytes:
        try:
            decompressor = lzma.LZMADecompressor(lzma.FORMAT_RAW, filters=self._filters)
            return _exact(decompressor.decompress(data, length), length)
        except lzma.LZMAError as exc:
            raise ValueError(f'Corrupt LZMA data: {exc}') from exc

    def compress(self: Self, data: bytes) -> bytes:
        compressor = lzma.LZMACompressor(lzma.FORMAT_RAW, filters=self._filters)
        return compressor.compress(data) + compressor.flush()


class HuffmanCodec(CHDCodec):
    '''Bytes coded with a single Huffman-compressed tree, as used by MAME.'''
    __slots__ = ()

    TAG = 'huff'

    def decompress(self: Self, data: bytes, length: int) -> bytes:
        bits = BitReader(data)
        decoder = HuffmanDecoder(256, 16)
        decoder.import_tree_huffman(bits)
        result = decoder.decode_bytes(bits, length)
        if bits.overflowed:
            raise ValueError('Truncated Huffman data')
        return result

    def compress(self: Self, data: bytes) -> bytes:
        return encode_huff(data)


def _is_deflate(data: bytes, length: int) -> bool:
    '''Whether `data` is exactly one raw Deflate stream decompressing to `length` bytes.'''
    decompressor = zlib.decompressobj(-15)
    try:
        output = decompressor.decompress(data, length + 1)
    except zlib.error:
        return False
    return decompressor.eof and not decompressor.unused_data and len(output) == length


def _flac_endianness(marker: int) -> bool:
    if marker not in b'LB':
        raise ValueError('Invalid CHD FLAC byte order marker')
    return marker == ord('B')


class FLACCodec(CHDCodec):
    '''FLAC-compressed 16-bit stereo samples preceded by a byte order marker.

       Decoding uses the backend chosen by frit.core.rom.optical.chd._flac_backend.'''
    __slots__ = ('_decode', '_encode')

    TAG = 'flac'

    def __init__(self: Self, hunk_bytes: int) -> None:
        super().__init__(hunk_bytes)
        self._decode = select_flac()[1]
        self._encode = select_flac_encoder()[1]

    def decompress(self: Self, data: bytes, length: int) -> bytes:
        if not data or length % 4:
            raise ValueError('Invalid CHD FLAC hunk')
        return self._decode(data[1:], length // 4, big_endian=_flac_endianness(data[0]))[0]

    def compress(self: Self, data: bytes) -> bytes:
        if len(data) % 4:
            raise ValueError('Invalid CHD FLAC hunk')
        return b'L' + self._encode(data, big_endian=False)


class _CDCodec(CHDCodec):
    '''Common handling for CD codecs that split sector data and subcode.

       Subclasses decode the sector data and subcode streams, and this
       class interleaves them back into frames.'''
    __slots__ = ()

    @staticmethod
    def _frames(length: int) -> int:
        if length % CD_FRAME_SIZE:
            raise ValueError('CD hunk size is not a whole number of frames')
        return length // CD_FRAME_SIZE

    @staticmethod
    def _interleave(sectors: bytes, subcode: bytes, frames: int) -> bytearray:
        result = bytearray(frames * CD_FRAME_SIZE)
        for frame in range(frames):
            offset = frame * CD_FRAME_SIZE
            result[offset:offset + CD_SECTOR_SIZE] = sectors[frame * CD_SECTOR_SIZE:(frame + 1) * CD_SECTOR_SIZE]
            result[offset + CD_SECTOR_SIZE:offset + CD_FRAME_SIZE] = subcode[frame * CD_SUBCODE_SIZE:(frame + 1) * CD_SUBCODE_SIZE]
        return result

    @staticmethod
    def _deinterleave(data: bytes) -> tuple[bytes, bytes]:
        sectors = extract_frames(data, frame_size=CD_FRAME_SIZE, offset=0, size=CD_SECTOR_SIZE)
        subcode = extract_frames(data, frame_size=CD_FRAME_SIZE, offset=CD_SECTOR_SIZE, size=CD_SUBCODE_SIZE)
        return sectors, subcode


class _CDGenericCodec(_CDCodec):
    '''CD codecs with an ECC bitmap and separately compressed sector data and subcode.'''
    __slots__ = ('_base', '_subcode')

    BASE: ClassVar[type[CHDCodec]]
    SUBCODE: ClassVar[type[CHDCodec]]

    def __init__(self: Self, hunk_bytes: int) -> None:
        super().__init__(hunk_bytes)
        frames = self._frames(hunk_bytes)
        self._base = self.BASE(frames * CD_SECTOR_SIZE)
        self._subcode = self.SUBCODE(frames * CD_SUBCODE_SIZE)

    def decompress(self: Self, data: bytes, length: int) -> bytes:
        return self._decode(data, length, regenerate=True)[0]

    def decompress_partial(self: Self, data: bytes, length: int) -> tuple[bytes, bool]:
        '''Decompress a hunk without regenerating the P/Q parity of its sectors.

           The sync pattern of sectors with stripped parity is restored, but their parity is left zeroed, in which case
           the data is reported as incomplete.'''
        return self._decode(data, length, regenerate=False)

    def compress(self: Self, data: bytes) -> bytes:
        self._frames(len(data))
        sectors, subcode = self._deinterleave(data)
        stripped, bitmap = strip_cd_ecc(sectors)
        base = self._base.compress(stripped)
        sub = self._subcode.compress(subcode)
        length_bytes = 2 if len(data) < 0x10000 else 3
        return bitmap + len(base).to_bytes(length_bytes, 'big') + base + sub

    def _decode(self: Self, data: bytes, length: int, *, regenerate: bool) -> tuple[bytes, bool]:
        frames = self._frames(length)
        ecc_bytes = (frames + 7) // 8
        length_bytes = 2 if length < 0x10000 else 3
        header = ecc_bytes + length_bytes
        if len(data) < header:
            raise ValueError('Truncated CD hunk')
        base_length = int.from_bytes(data[ecc_bytes:header], 'big')
        if header + base_length > len(data):
            raise ValueError('Truncated CD hunk')
        sectors = self._base.decompress(data[header:header + base_length], frames * CD_SECTOR_SIZE)
        subcode = self._subcode.decompress(data[header + base_length:], frames * CD_SUBCODE_SIZE)
        result = self._interleave(sectors, subcode, frames)
        flagged = [frame * CD_FRAME_SIZE for frame in range(frames) if data[frame >> 3] & (1 << (frame & 7))]

        if regenerate:
            view = memoryview(result)
            regenerate_many([view[offset:offset + CD_SECTOR_SIZE] for offset in flagged])
            view.release()
        else:
            for offset in flagged:
                result[offset:offset + len(SYNC)] = SYNC

        return bytes(result), regenerate or not flagged


class CDZlibCodec(_CDGenericCodec):
    __slots__ = ()

    TAG = 'cdzl'
    BASE = ZlibCodec
    SUBCODE = ZlibCodec


class CDZstdCodec(_CDGenericCodec):
    __slots__ = ()

    TAG = 'cdzs'
    BASE = ZstdCodec
    SUBCODE = ZstdCodec


class CDLZMACodec(_CDGenericCodec):
    __slots__ = ()

    TAG = 'cdlz'
    BASE = LZMACodec
    SUBCODE = ZlibCodec


class CDFLACCodec(_CDCodec):
    '''Big-endian FLAC sector data followed by Deflate-compressed subcode.

       Decoding uses the backend chosen by frit.core.rom.optical.chd._flac_backend. For
       backends that cannot report where the FLAC frames end, the subcode is
       identified as a complete Deflate stream ending exactly at the end of
       the hunk.'''
    __slots__ = ('_subcode', '_decode', '_encode')

    TAG = 'cdfl'

    def __init__(self: Self, hunk_bytes: int) -> None:
        super().__init__(hunk_bytes)
        self._subcode = ZlibCodec(self._frames(hunk_bytes) * CD_SUBCODE_SIZE)
        self._decode = select_flac()[1]
        self._encode = select_flac_encoder()[1]

    def decompress(self: Self, data: bytes, length: int) -> bytes:
        frames = self._frames(length)
        size = frames * CD_SUBCODE_SIZE
        sectors, consumed = self._decode(data, frames * CD_SECTOR_SIZE // 4, big_endian=True, trailer=lambda rest: _is_deflate(rest, size))
        subcode = self._subcode.decompress(data[consumed:], size)
        return bytes(self._interleave(sectors, subcode, frames))

    def compress(self: Self, data: bytes) -> bytes:
        self._frames(len(data))
        sectors, subcode = self._deinterleave(data)
        return self._encode(sectors, big_endian=True) + self._subcode.compress(subcode)


CODECS: Final = frozendict({
    codec.TAG: codec for codec in (
        ZlibCodec,
        ZstdCodec,
        LZMACodec,
        HuffmanCodec,
        FLACCodec,
        CDZlibCodec,
        CDZstdCodec,
        CDLZMACodec,
        CDFLACCodec,
    )
})

# CHD v3/v4 compression identifiers; both zlib variants decode identically.
# Identifier 3 is the legacy A/V codec, which is not supported.
LEGACY_CODECS: Final = frozendict({
    1: 'zlib',
    2: 'zlib',
})


def get_codec(tag: str, hunk_bytes: int) -> CHDCodec:
    '''Instantiate the codec identified by `tag` for the given hunk size.

       Raises NotImplementedError for recognized but unsupported codecs, and
       ValueError for unknown codec tags.'''
    if tag in CODECS:
        return CODECS[tag](hunk_bytes)
    if tag in CODEC_NAMES:
        raise NotImplementedError(f'Unsupported CHD codec: {CODEC_NAMES[tag]}')
    raise ValueError(f'Unknown CHD codec: {tag!r}')
