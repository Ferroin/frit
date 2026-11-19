# Saturn test fixtures

`saturn-synthetic.chd` contains only self-authored data. Its source is a synthetic Sega Saturn disc built by
`build_track(sector0=saturn_boot_sector())` in `tests/core/formats/sega/conftest.py`: a raw Mode 1 data track of
20 sectors holding a Saturn system ID with the default `SaturnSystemID` fields, system program data, and an ISO 9660
filesystem, followed by an audio track of `AUDIO_SECTORS` (4) raw sectors of the byte `0x5a`. Both tracks were stored
in one file, `saturn-synthetic.bin`, with this CUE sheet:

```text
FILE "saturn-synthetic.bin" BINARY
  TRACK 01 MODE1/2352
    INDEX 01 00:00:00
  TRACK 02 AUDIO
    INDEX 01 00:00:20
```

The CHD file was created with chdman 0.284 using `chdman createcd -i saturn-synthetic.cue -o saturn-synthetic.chd`,
with the default codecs. It is smaller than 16 KiB, so it is stored uncompressed. The SHA-1 digest of
`saturn-synthetic.bin` is `3e7fde3765a43c6cf34f6d81aa80c9fea10005fb`. The tests check that the track data of the CHD
file matches the output of the builder, so changes to the builder that affect its default output require
regenerating the fixture.
