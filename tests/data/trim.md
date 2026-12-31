# Trimmed ROM test fixtures

The files in `trim/` are synthetic ROMs that were trimmed with the tools that people use to trim their own dumps. They
contain only self-authored data, apart from the Nintendo logo that the headers require. The ROMs are built by
`tests/trim_roms.py`, and changes to it that affect their data require regenerating the fixtures.

`trim/manifest.json` lists for each file:

- `path`, `size` and `sha256`: The file, without the `.zst` extension that it may have in the repository, and its data.
- `tool`, `version`, `commit` and `source`: What trimmed it, and the exact source code that was built.
- `command`: How the tool was called, or the function that was called if the tool has no command line.
- `note`: How the run differed from normal use of the tool, if it did.
- `rom`, `full_size` and `full_sha256`: The name of the ROM in `tests/trim_roms.py`, and its data before trimming.
- `footer`: Whether Rom Weaver added its footer to the trimmed data.
- `matches`: Whether the full dump can be found from the file. If not, it is one of the known limits listed in
  `doc/designs/trim-detection.md`.

GodMode9 and GodMode9i run on game consoles. For them, only the function that decides where to cut was compiled for a
PC, with replacements for the file, screen and button functions that it calls.

`3ds.zcci` is the conversion of `3ds.cci` by FRIT, which Rom Weaver then trimmed. Files of at least 16 KiB are compressed
with `zstd --ultra --long -22`.
