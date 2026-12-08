/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: BSD-3-Clause
 */

/*
 * Supplies the Byte type that the zconf.h of zlib 1.1.3 omits on Apple platforms.
 *
 * zconf.h of zlib 1.1.3 skips its typedef of Byte when MACOS or TARGET_OS_MAC is defined, as the headers of the classic
 * Mac OS defined that type. TARGET_OS_MAC is also defined on macOS, whose headers do not define Byte, so every file that
 * includes zlib.h from that release fails to build there. This header is included ahead of every source that may include
 * zlib.h, so that the vendored sources can stay unmodified, and defines Byte exactly when zconf.h does not.
 */

#ifndef FRIT_NATIVE_ZLIB_BYTE_H
#define FRIT_NATIVE_ZLIB_BYTE_H

#if defined(__APPLE__)
  #include <TargetConditionals.h>
#endif

#if defined(MACOS) || defined(TARGET_OS_MAC)
/*
 * The 8-bit type that zconf.h of zlib 1.1.3 defines on every other platform.
 */
typedef unsigned char Byte;
#endif

#endif
