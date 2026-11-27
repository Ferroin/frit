# Internal DAT cache format

This format is registered directly by the `frit.core.dat.formats` [plugin module](../../user/PLUGINS.md) rather than by a plugin,
and cannot be disabled.

## FRIT DAT cache

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **Detection**: Header
- **File Extensions**: `.json`
- **Format ID**: `frit-dat-cache-v0`

An internal FRIT format holding the parsed contents of another DAT, used by the
[DAT cache](../../user/cli/README.md#dat-cache). A cache is a directory loaded from its `header.json` file, which must start
with a `format` key set to `frit-dat-cache-v0`, and a match index in `index.sqlite`, an SQLite database whose
`application_id` is `0x46524954` and whose `meta` table records the same format ID. Chunks of up to 100 entries are
compressed with Zstandard. When `inline_chunks` is true in the header, the chunks are stored in the SQLite `chunks`
table. Other headers use separate `entries-NNNNN.json.zst` files. A file matches fully when both its content and its
extension match, and partially when only its content matches. The entries and metadata are those of the DAT the cache
was made from. Only the header is read when a cache is
loaded; matching looks values up in the index as needed instead of loading it, and chunks are read as they are needed,
with the number kept in memory limited by [`cache.dat.mem-entries`](../../user/CONFIG.md#cache). Caches are only read from
the filesystem, not from archives.
