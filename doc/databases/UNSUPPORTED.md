# Unsupported databases

These ROM databases are recognized as databases FRIT could manage with database plugins, but do not have database
plugins yet. When a database becomes supported, its entry is moved to its plugin file in [`doc/databases/`](./README.md).

## TOSEC database

FRIT can detect and read [TOSEC DAT files](../formats/dat/tosec.md#tosec-dat-file), including TOSEC-ISO and TOSEC-PIX,
for matching against DATs you supply. Python callers can download the official DAT pack with
`frit.core.dat.formats.tosec.TOSECDAT.fetch()` using the `remote` extra (`frit-core[remote]`). The TOSEC catalog
has no managed database ID for `frit db`, `db_update`, or database selection in DAT matching.
