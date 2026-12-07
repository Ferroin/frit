# `ares_bml` plugin

Both formats are provided by the `ares_bml` plugin in the `frit.core.dat.formats` [plugin module](../../user/PLUGINS.md).

## ares BML per-ROM game manifest

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Detection**: Named game with per-ROM records or an ares ROM-set header and a board
- **File Extensions**: `.bml`
- **Format ID**: `ares-bml-per-rom`

Reads Arcade and Vs. System game manifests and databases. Each top-level game becomes an entry, and each named ROM
load becomes a file with its size, CRC32, SHA-1, and dump status where present. Continuation lengths are added to
the corresponding file size. Fill and reload directives are skipped. A game can name a parent set. FRIT records the
first database revision and preserves the ROM-set and drivers fields when present. The `serial` and `id` fields of a
game are read as its serial and identifier, and its `board`, `label`, `region`, `revision`, and `type` fields as extra
metadata.

## ares BML whole-ROM game manifest

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: No
- **Detection**: Named game with a game-level SHA-256
- **File Extensions**: `.bml`
- **Format ID**: `ares-bml-whole-rom`

Reads cartridge game manifests and databases. Each top-level game becomes an entry identified by its whole-image
SHA-256. FRIT leaves the file size unspecified because board memory describes individual chips and may include
firmware or save memory. FRIT records the first database revision when present.

Both readers accept UTF-8. Matching content with a `.bml` extension gives full detection, a `.bml` file without
matching content is rejected, and matching content with another extension gives structure-only detection. A board-only
BML database has no game entries and is outside both formats.
