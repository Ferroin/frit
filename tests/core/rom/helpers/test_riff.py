# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for reading RIFF files.

   The structure follows the IBM and Microsoft Multimedia Programming Interface and Data Specifications 1.0, chapter 2
   (https://www.mmsp.ece.mcgill.ca/Documents/AudioFormats/WAVE/Docs/riffmci.pdf): a `RIFF` header with a little-endian
   size of the data after the size field and a form type, followed by chunks of an ID, a size, and data padded to an
   even length; `RIFX` files use big-endian sizes; `LIST` chunks start with a list type followed by chunks.'''

lazy from io import BytesIO
lazy from threading import Thread

import pytest

lazy from frit.core.rom.helpers.riff import NotRIFF, RIFFChunk, read_list, read_riff
lazy from frit.core.util import stream_lock


def chunk(chunk_id: bytes, data: bytes, *, big_endian: bool = False) -> bytes:
    '''Build a chunk, with a pad byte after odd-sized data.'''
    return chunk_id + len(data).to_bytes(4, 'big' if big_endian else 'little') + data + b'\0' * (len(data) & 1)


def riff(form_type: bytes, body: bytes, *, big_endian: bool = False, size: int | None = None) -> bytes:
    '''Build a RIFF or RIFX file holding the chunks in `body`.'''
    data = form_type + body
    recorded = len(data) if size is None else size
    return (b'RIFX' if big_endian else b'RIFF') + recorded.to_bytes(4, 'big' if big_endian else 'little') + data


def test_read_riff() -> None:
    '''Chunks MUST be read in order, with their data offsets, and odd-sized chunks MUST be followed by a pad byte.'''
    data = riff(b'TEST', chunk(b'abcd', b'xyz') + chunk(b'efgh', b'1234'))
    result = read_riff(BytesIO(data))

    assert (result.type, result.big_endian, result.size, result.end, result.problems) == (b'TEST', False, len(data) - 8, len(data), ())
    assert result.chunks == (
        RIFFChunk(id=b'abcd', offset=0x14, size=3, stored=3),
        RIFFChunk(id=b'efgh', offset=0x20, size=4, stored=4),
    )
    assert data[0x14:0x17] == b'xyz'
    assert data[0x20:0x24] == b'1234'
    assert result.chunks[1].name == 'efgh'
    assert result.chunks[1].header_offset == 0x18
    assert not result.chunks[1].truncated
    assert result.find(b'efgh') == (result.chunks[1],)
    assert result.find(b'none') == ()


def test_read_rifx() -> None:
    '''RIFX files MUST be read with big-endian sizes.'''
    data = riff(b'TEST', chunk(b'abcd', b'12345678', big_endian=True), big_endian=True)
    result = read_riff(BytesIO(data))

    assert result.big_endian
    assert result.size == len(data) - 8
    assert result.chunks == (RIFFChunk(id=b'abcd', offset=0x14, size=8, stored=8),)
    assert result.problems == ()


def test_empty_riff() -> None:
    '''A RIFF file holding only a form type MUST have no chunks and no problems.'''
    result = read_riff(BytesIO(riff(b'TEST', b'')))

    assert (result.chunks, result.problems) == ((), ())


@pytest.mark.parametrize('data', (b'', b'RIFF\4\0\0\0AB', b'RIFZ\4\0\0\0TEST', b'FORM\4\0\0\0TEST'))
def test_not_riff(data: bytes) -> None:
    '''Files without a complete RIFF or RIFX header MUST be rejected.'''
    with pytest.raises(NotRIFF):
        read_riff(BytesIO(data))


def test_trailing_data_ignored() -> None:
    '''Data after the end of the RIFF data given by the header MUST be ignored.'''
    data = riff(b'TEST', chunk(b'abcd', b'1234')) + chunk(b'junk', b'5678')
    result = read_riff(BytesIO(data))

    assert result.end == len(data) - 0xc
    assert [c.id for c in result.chunks] == [b'abcd']
    assert result.problems == ()


def test_truncated_file() -> None:
    '''A file shorter than its RIFF data MUST report that, and the chunk that is cut short.'''
    data = riff(b'TEST', chunk(b'abcd', b'12345678'))[:-3]
    result = read_riff(BytesIO(data))

    assert result.end == len(data)
    assert result.chunks == (RIFFChunk(id=b'abcd', offset=0x14, size=8, stored=5),)
    assert result.chunks[0].truncated
    assert result.problems == (
        'RIFF data extends past the end of the file',
        "Chunk 'abcd' at offset 0xc extends past the end of the enclosing data",
    )


def test_truncated_chunk_header() -> None:
    '''Fewer than eight bytes left after the last chunk MUST be reported as a truncated chunk header.'''
    result = read_riff(BytesIO(riff(b'TEST', chunk(b'abcd', b'12') + b'efg')))

    assert [c.id for c in result.chunks] == [b'abcd']
    assert result.problems == ('Truncated chunk header at offset 0x16',)


def test_short_stream_chunk_header() -> None:
    '''A stream that ends while a chunk header is read MUST be reported as a truncated chunk header.'''

    class Short(BytesIO):
        __slots__ = ()

        def read(self: Short, size: int | None = -1, /) -> bytes:
            return super().read(size)[:4] if self.tell() >= 0xc else super().read(size)

    result = read_riff(Short(riff(b'TEST', chunk(b'abcd', b'1234'))))

    assert result.chunks == ()
    assert result.problems == ('Truncated chunk header at offset 0xc',)


def test_size_too_small() -> None:
    '''A RIFF size too small to hold the form type MUST be reported, and the form type still read.'''
    result = read_riff(BytesIO(riff(b'TEST', b'', size=2)))

    assert result.type == b'TEST'
    assert result.problems == ('RIFF data size 2 is too small to hold the form type',)


def test_read_list() -> None:
    '''The chunks of a LIST chunk MUST be read after its list type.'''
    inner = chunk(b'abcd', b'123', big_endian=True) + chunk(b'efgh', b'', big_endian=True)
    data = riff(b'TEST', chunk(b'LIST', b'INFO' + inner, big_endian=True), big_endian=True)
    file = BytesIO(data)
    outer = read_riff(file)
    result = read_list(file, outer.chunks[0], big_endian=True)

    assert (result.type, result.big_endian, result.size, result.end) == (b'INFO', True, 4 + len(inner), len(data))
    assert result.problems == ()
    assert [(c.id, c.offset, c.size) for c in result.chunks] == [(b'abcd', 0x20, 3), (b'efgh', 0x2c, 0)]


def test_read_list_truncated() -> None:
    '''Only the stored data of a truncated LIST chunk MUST be read, and the truncation reported.'''
    data = riff(b'TEST', chunk(b'LIST', b'INFO' + chunk(b'abcd', b'12345678')))[:-4]
    file = BytesIO(data)
    result = read_list(file, read_riff(file).chunks[0])

    assert result.chunks == (RIFFChunk(id=b'abcd', offset=0x20, size=8, stored=4),)
    assert result.problems == (
        "Chunk 'LIST' at offset 0xc is truncated",
        "Chunk 'abcd' at offset 0x18 extends past the end of the enclosing data",
    )


def test_read_list_too_small() -> None:
    '''A LIST chunk too small to hold a list type MUST be reported and have no chunks.'''
    file = BytesIO(riff(b'TEST', chunk(b'LIST', b'AB')))
    result = read_list(file, read_riff(file).chunks[0])

    assert (result.type, result.chunks) == (b'', ())
    assert result.problems == ("Chunk 'LIST' at offset 0xc is too small to hold a list type",)


def test_stream_lock_held() -> None:
    '''The stream MUST be positioned and read while holding its stream lock.'''
    held = []

    class Checked(BytesIO):
        __slots__ = ()

        def read(self: Checked, size: int | None = -1, /) -> bytes:
            thread = Thread(target=lambda: held.append(not stream_lock(self).acquire(blocking=False)))
            thread.start()
            thread.join()
            return super().read(size)

    file = Checked(riff(b'LIST', chunk(b'LIST', b'INFO' + chunk(b'abcd', b'1234'))))
    read_list(file, read_riff(file).chunks[0])

    assert held and all(held)
