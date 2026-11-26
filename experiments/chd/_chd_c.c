/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <limits.h>

#include "codecs.h"
#include "hunk.h"

static PyObject *read_hunk(PyObject *module, PyObject *args)
{
    (void)module;
    int fd, codec, checksum_type;
    unsigned checksum;
    long long offset;
    Py_ssize_t length, hunk_bytes;
    if (!PyArg_ParseTuple(args, "iLnniiI:read_hunk", &fd, &offset, &length, &hunk_bytes, &codec, &checksum_type, &checksum)) {
        return NULL;
    }
    if (offset < 0 || length <= 0 || hunk_bytes <= 0 || (codec < 0 && length != hunk_bytes)
        || (unsigned long long)length > (unsigned long long)(LLONG_MAX - offset) || codec > CHD_AVHU) {
        return PyErr_Format(PyExc_ValueError, "invalid hunk location, length or codec");
    }
    PyObject *result = PyBytes_FromStringAndSize(NULL, hunk_bytes);
    if (result == NULL) {
        return NULL;
    }
    uint8_t *output = (uint8_t *)PyBytes_AS_STRING(result);
    uint8_t *input = codec < 0 ? output : malloc((size_t)length);
    if (input == NULL) {
        Py_DECREF(result);
        return PyErr_NoMemory();
    }
    int status;
    uint32_t actual = checksum;
    Py_BEGIN_ALLOW_THREADS
    status = chd_pread(fd, input, (size_t)length, (off_t)offset);
    if (status == 0 && codec >= 0) {
        status = chd_decode((enum chd_codec)codec, input, (size_t)length, output, (size_t)hunk_bytes);
    }
    if (status == 0 && checksum_type == 1) {
        actual = chd_crc16(output, (size_t)hunk_bytes);
    } else if (status == 0 && checksum_type == 2) {
        actual = chd_crc32(output, (size_t)hunk_bytes);
    }
    Py_END_ALLOW_THREADS
    if (codec >= 0) {
        free(input);
    }
    if (status != 0 || actual != checksum) {
        Py_DECREF(result);
        return PyErr_Format(PyExc_ValueError, "could not read, decode or verify CHD hunk");
    }
    return result;
}

static PyObject *compress_hunk(PyObject *module, PyObject *args)
{
    (void)module;
    PyObject *data;
    PyObject *codecs;
    if (!PyArg_ParseTuple(args, "O!O!:compress_hunk", &PyBytes_Type, &data, &PyTuple_Type, &codecs)) {
        return NULL;
    }
    Py_ssize_t count = PyTuple_GET_SIZE(codecs);
    Py_ssize_t size = PyBytes_GET_SIZE(data);
    if (count > 4 || size <= 0) {
        return PyErr_Format(PyExc_ValueError, "invalid hunk length or codec count");
    }
    enum chd_codec tags[4];
    for (Py_ssize_t index = 0; index < count; ++index) {
        long value = PyLong_AsLong(PyTuple_GET_ITEM(codecs, index));
        if (value < CHD_ZLIB || value > CHD_AVHU) {
            if (PyErr_Occurred()) {
                return NULL;
            }
            return PyErr_Format(PyExc_ValueError, "invalid CHD codec");
        }
        tags[index] = (enum chd_codec)value;
    }
    uint8_t *scratch = malloc((size_t)size);
    uint8_t *best = malloc((size_t)size);
    if (scratch == NULL || best == NULL) {
        free(scratch);
        free(best);
        return PyErr_NoMemory();
    }
    size_t length = (size_t)size;
    int code = 4;
    const uint8_t *source = (const uint8_t *)PyBytes_AS_STRING(data);
    uint16_t checksum;
    Py_BEGIN_ALLOW_THREADS
    checksum = chd_crc16(source, (size_t)size);
    for (int index = 0; index < count; ++index) {
        size_t written = chd_encode(tags[index], source, (size_t)size, scratch, length - 1);
        if (written != 0 && written < length) {
            uint8_t *previous = best;
            best = scratch;
            scratch = previous;
            length = written;
            code = index;
        }
    }
    Py_END_ALLOW_THREADS
    PyObject *payload = code == 4 ? Py_NewRef(data) : PyBytes_FromStringAndSize((const char *)best, (Py_ssize_t)length);
    free(scratch);
    free(best);
    if (payload == NULL) {
        return NULL;
    }
    return Py_BuildValue("iNi", code, payload, (int)checksum);
}

static PyMethodDef methods[] = {
    { "read_hunk", read_hunk, METH_VARARGS, "Read, decompress and validate a stored hunk." },
    { "compress_hunk", compress_hunk, METH_VARARGS, "Choose the smallest stored form for a hunk." },
    { NULL, NULL, 0, NULL },
};

static PyModuleDef module_definition = {
    .m_base = PyModuleDef_HEAD_INIT,
    .m_name = "_chd_c",
    .m_size = 0,
    .m_methods = methods,
};

PyMODINIT_FUNC PyInit__chd_c(void)
{
    return PyModuleDef_Init(&module_definition);
}
