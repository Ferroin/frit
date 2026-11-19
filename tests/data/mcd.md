# Mega CD test fixtures

`mcd-synthetic.chd` contains only self-authored data. Its source is a synthetic Sega Mega CD disc built by
`build_track()` in `tests/core/formats/sega/conftest.py` with its default arguments: a raw Mode 1 data track of 20
sectors holding a boot sector, system program data, and an ISO 9660 filesystem, followed by an audio track of
`AUDIO_SECTORS` (4) raw sectors of the byte `0x5a`. Both tracks were stored in one file, `mcd-synthetic.bin`, with this
CUE sheet:

```text
FILE "mcd-synthetic.bin" BINARY
  TRACK 01 MODE1/2352
    INDEX 01 00:00:00
  TRACK 02 AUDIO
    INDEX 01 00:00:20
```

The CHD file was created with chdman 0.284 using `chdman createcd -i mcd-synthetic.cue -o mcd-synthetic.chd`, with the
default codecs. It is smaller than 16 KiB, so it is stored uncompressed. The SHA-1 digest of `mcd-synthetic.bin` is
`43f77ddd3303ad07729934e4d732fd9a125dd3aa`. The tests check that the track data of the CHD file matches the output of
`build_track()`, so changes to the builder that affect its default output require regenerating the fixture.
