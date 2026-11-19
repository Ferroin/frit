# UDF fixtures

The `udf-*.img.zst` fixtures are empty filesystems created with udftools 2.3.
They contain no third-party files or ROM contents. They provide independent
coverage of descriptor layouts, sector sizes, physical partitions, and both VAT
formats. The constructed images in `test_udf.py` isolate file contents, metadata
partitions, fragmentation, and malformed structures that ordinary game images
cannot cover reliably. The installed mkudffs does not create metadata partitions.

Regenerate the independent images with:

```sh
mkudffs --new-file --media-type=hd --udfrev=1.01 --blocksize=512 --label=FRIT_UDF_101 udf-101.img 4096
mkudffs --new-file --media-type=hd --udfrev=1.02 --blocksize=2048 --label=FRIT_UDF udf-102.img 1024
mkudffs --new-file --media-type=hd --udfrev=2.00 --blocksize=4096 --label=FRIT_UDF_200 udf-200.img 1024
mkudffs --new-file --media-type=cdr --udfrev=1.50 --blocksize=2048 --label=FRIT_UDF_VAT150 \
  --vat --minblocks=300 udf-vat150.img 1024
mkudffs --new-file --media-type=cdr --udfrev=2.01 --blocksize=2048 --label=FRIT_UDF_VAT201 \
  --vat --minblocks=300 udf-vat201.img 1024
mkudffs --new-file --media-type=bdr --udfrev=2.50 --blocksize=2048 --label=FRIT_UDF_250 udf-vat250.img 1024
for image in udf-*.img; do
  zstd --ultra --long -22 "$image"
done
```

UUIDs and timestamps may differ on regeneration. The existing `*.zst` Git LFS
attributes cover all these fixtures. Tests MUST use bundled fixtures and MUST NOT
require external tools or network access.

Format references: ECMA-167 (third edition), parts 3 and 4; ECMA TR/112-3
(UDF 2.50), sections 2.1–2.3 and 6.6; ECMA TR/112-6 (UDF 1.50), section 2.2.10.
