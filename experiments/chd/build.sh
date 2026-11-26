#!/usr/bin/env bash
# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail

root=$(cd "$(dirname "$0")/../.." && pwd)
src="$root/experiments/chd"
python=${PYTHON:-"$root/.venv/bin/python"}
build=${1:-"$src/tmp"}
mkdir -p "$build"
build=$(realpath "$build")
include=$("$python" -c 'import sysconfig; print(sysconfig.get_path("include"))')
suffix=$("$python" -c 'import sysconfig; print(sysconfig.get_config_var("EXT_SUFFIX"))')
libchdr="$root/packages/frit-native-chd/vendor/libchdr"
read -ra cflags <<< "$(pkg-config --cflags zlib liblzma flac libzstd)"
read -ra libs <<< "$(pkg-config --libs zlib liblzma flac libzstd)"
cc=${CC:-cc}
flags=(-std=c11 -D_FILE_OFFSET_BITS=64 -O3 -fPIC -Wall -Wextra "${cflags[@]}" "-I$src")
"$cc" -Werror "${flags[@]}" -I"$libchdr/include" -c "$src/codecs.c" -o "$build/codecs.o"
"$cc" -Werror "${flags[@]}" -c "$src/huffman.c" -o "$build/huffman.o"
"$cc" "${flags[@]}" -DWANT_RAW_DATA_SECTOR=1 -c "$libchdr/src/libchdr_cdrom.c" -o "$build/ecc.o"
"$python" -m cython -Werror -o "$build/_chd_cython.c" "$src/_chd_cython.pyx"
for name in c cython; do
    module="_chd_${name}"
    source="$src/$module.c"
    if [[ $name == cython ]]; then
        source="$build/$module.c"
    fi
    "$cc" -Werror "${flags[@]}" -I"$include" -shared "$source" "$build/"{codecs,huffman,ecc}.o "${libs[@]}" -o "$build/$module$suffix"
done
wheel_dir=$(mktemp -d "$build/wheels.XXXXXX")
trap 'rm -rf -- "$wheel_dir"' EXIT
CARGO_TARGET_DIR="$build/target" maturin build --manifest-path "$src/rust/Cargo.toml" \
    --locked --release --interpreter "$python" --out "$wheel_dir"
"$python" -m zipfile -e "$wheel_dir/"*.whl "$build"
