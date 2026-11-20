/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: CC0-1.0
 */

/*
 * Process-wide one-time initialization for the handwritten C of frit.native
 * extension modules.
 *
 * An extension module is loaded only once per process, however many
 * interpreters import it, so its static variables and those of the libraries
 * linked into it are shared between all of them. Interpreters with a GIL of
 * their own run in parallel, so state that such a library initializes lazily
 * on first use MUST be initialized through frit_native_call_once() before any
 * interpreter can use the library.
 */

#ifndef FRIT_NATIVE_ONCE_H
#define FRIT_NATIVE_ONCE_H

#if defined(_WIN32)
#  ifndef WIN32_LEAN_AND_MEAN
#    define WIN32_LEAN_AND_MEAN
#  endif
#  include <windows.h>
#else
#  include <pthread.h>
#endif

/*
 * The state of a one-time initialization. It MUST have static storage
 * duration and MUST be initialized with FRIT_NATIVE_ONCE_INIT.
 */
#if defined(_WIN32)
typedef INIT_ONCE frit_native_once;
#  define FRIT_NATIVE_ONCE_INIT INIT_ONCE_STATIC_INIT
#else
typedef pthread_once_t frit_native_once;
#  define FRIT_NATIVE_ONCE_INIT PTHREAD_ONCE_INIT
#endif

#if defined(_WIN32)
/*
 * Call the function that parameter points to, for InitOnceExecuteOnce().
 * It is an implementation detail of frit_native_call_once().
 */
static BOOL CALLBACK frit_native_call_once_function(PINIT_ONCE once, PVOID parameter, PVOID *context)
{
    (void)once;
    (void)context;
    (*(void (**)(void))parameter)();
    return TRUE;
}
#endif

/*
 * Call function unless it has already been called with once, in any thread
 * of the process. Every caller returns only once the call has completed, and
 * everything the function wrote is visible to it from then on. The function
 * MUST NOT fail, as it is never retried.
 */
static inline void frit_native_call_once(frit_native_once *once, void (*function)(void))
{
#if defined(_WIN32)
    /* Waiting for a call in another thread cannot fail, nor can a function that always succeeds. */
    (void)InitOnceExecuteOnce(once, frit_native_call_once_function, (PVOID)&function, NULL);
#else
    /* pthread_once() only fails for an invalid once, which cannot be passed with static initialization. */
    (void)pthread_once(once, function);
#endif
}

#endif
