# Dreamcast test fixtures

`dreamcast-synthetic.chd` contains only self-authored data. Its source is a synthetic Sega Dreamcast GD-ROM built by
`dreamcast_tracks()` in `tests/core/formats/sega/conftest.py` with its default arguments: a raw Mode 1 data track of
20 sectors holding a Dreamcast system ID with the default `DreamcastSystemID` fields, bootstrap data, and an ISO 9660
filesystem, an audio track of `AUDIO_SECTORS` (4) raw sectors of the byte `0x5a`, and in the high-density area, a raw
Mode 1 data track of 20 sectors holding the same system ID, bootstrap data, and an ISO 9660 filesystem, another such
audio track, and a raw Mode 1 data track of 2 sectors holding the boot file. Each track was stored in its own file,
with this GDI sheet:

```text
5
1 0 4 2352 "dreamcast-synthetic01.bin" 0
2 20 0 2352 "dreamcast-synthetic02.raw" 0
3 45000 4 2352 "dreamcast-synthetic03.bin" 0
4 45020 0 2352 "dreamcast-synthetic04.raw" 0
5 45024 4 2352 "dreamcast-synthetic05.bin" 0
```

The CHD file was created with chdman 0.284 using
`chdman createcd -i dreamcast-synthetic.gdi -o dreamcast-synthetic.chd`, with the default codecs. It is smaller than 16
KiB, so it is stored uncompressed. The SHA-1 digests of the track files are:

| File | SHA-1 |
|------|-------|
| `dreamcast-synthetic01.bin` | `fe53672716722c8e8ae941938f557c0ad339963a` |
| `dreamcast-synthetic02.raw` | `189d93d38c90d74e45b4b4b94027930147a4245e` |
| `dreamcast-synthetic03.bin` | `28b3ec5833cc6820e13ba3656c17cc4e451c5e9e` |
| `dreamcast-synthetic04.raw` | `189d93d38c90d74e45b4b4b94027930147a4245e` |
| `dreamcast-synthetic05.bin` | `0c41523d2935907b0b46c6037a8c5a55504a9bf1` |

The tests check that the track data of the CHD file matches the output of the builder, so changes to the builder that
affect its default output require regenerating the fixture.
