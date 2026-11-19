# 3DO test fixtures

`3do-synthetic.chd` contains only self-authored data. Its source is a synthetic 3DO disc built by
`build_track()` in `tests/core/formats/threedo/conftest.py` with its default arguments: a raw Mode 1 data track of
6 sectors holding an Opera filesystem with a root directory containing the files `LaunchMe` and `readme.txt`,
followed by an audio track of `AUDIO_SECTORS` (4) raw sectors of the byte `0x5a`. Both tracks were stored
in one file, `3do-synthetic.bin`, with this CUE sheet:

```text
FILE "3do-synthetic.bin" BINARY
  TRACK 01 MODE1/2352
    INDEX 01 00:00:00
  TRACK 02 AUDIO
    INDEX 01 00:00:06
```

The CHD file was created with chdman 0.284 using `chdman createcd -i 3do-synthetic.cue -o 3do-synthetic.chd`,
with the default codecs. It is smaller than 16 KiB, so it is stored uncompressed. The SHA-1 digest of
`3do-synthetic.bin` is `99af25bcea77680e7963ffb91e18d370fc7c9409`. The tests check that the track data of the CHD
file matches the output of the builder, so changes to the builder that affect its default output require
regenerating the fixture.
