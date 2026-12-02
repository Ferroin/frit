/*
 * Copyright (c) 2026 Austin S. Hemmelgarn
 * SPDX-License-Identifier: LGPL-2.1-or-later
 */

#include "_seven_zip_bridge.h"

#include "Common/MyInitGuid.h"
#include "Common/ComTry.h"
#include "Common/UTFConvert.h"
#include "7zip/Archive/7z/7zHandler.h"
#include "7zip/Common/RegisterArc.h"
#include "7zip/Common/RegisterCodec.h"
#include "7zip/Compress/ZstdDecoder.h"
#include "7zip/IPassword.h"
#include "Windows/PropVariant.h"

#include <new>
#include <vector>

/*
 * The official decoder is also used for the Zstandard method assigned
 * by the 7-Zip ZS extension. The engine has no corresponding encoder.
 */
namespace NCompress::NZstd
{
REGISTER_CODEC_CREATE(create_zstd_decoder, CDecoder())
REGISTER_CODEC_2(FritZstd, create_zstd_decoder, nullptr, 0x04F71101, "ZSTD")
} /* namespace NCompress::NZstd */

namespace
{

using NWindows::NCOM::CPropVariant;

/* Upstream handlers register during shared library initialization. Only readers access this table afterward. */
const CArcInfo *registered_formats[256] = {};

constexpr UInt32 archive_index = UINT32_MAX;
constexpr PROPID time_properties[] = {kpidCTime, kpidATime, kpidMTime};

int status(HRESULT result)
{
    if (result == S_OK) {
        return FRIT_NATIVE_SEVEN_ZIP_OK;
    }
    return result == E_OUTOFMEMORY ? FRIT_NATIVE_SEVEN_ZIP_MEMORY_ERROR : FRIT_NATIVE_SEVEN_ZIP_ERROR;
}

class Input final : public IInStream, public CMyUnknownImp
{
    Z7_IFACES_IMP_UNK_1(IInStream)
    Z7_IFACE_COM7_IMP(ISequentialInStream)

    const frit_native_seven_zip_io &io_;
    const UInt32 index_;

  public:
    Input(const frit_native_seven_zip_io &io, UInt32 index) : io_(io), index_(index)
    {
    }
};

Z7_COM7F_IMF(Input::Read(void *data, UInt32 size, UInt32 *processed))
{
    uint32_t count = 0;
    const int result = io_.read(io_.context, index_, data, size, &count);
    if (processed) {
        *processed = count;
    }
    return result == 0 ? S_OK : E_ABORT;
}

Z7_COM7F_IMF(Input::Seek(Int64 offset, UInt32 whence, UInt64 *position))
{
    if (index_ != archive_index && !io_.open_volume) {
        return E_NOTIMPL;
    }
    uint64_t result = 0;
    if (io_.seek(io_.context, index_, offset, whence, &result) != 0) {
        return E_ABORT;
    }
    if (position) {
        *position = result;
    }
    return S_OK;
}

class Output final : public IOutStream, public CMyUnknownImp
{
    Z7_IFACES_IMP_UNK_1(IOutStream)
    Z7_IFACE_COM7_IMP(ISequentialOutStream)

    const frit_native_seven_zip_io &io_;
    const UInt32 index_;

  public:
    Output(const frit_native_seven_zip_io &io, UInt32 index) : io_(io), index_(index)
    {
    }
};

Z7_COM7F_IMF(Output::Write(const void *data, UInt32 size, UInt32 *processed))
{
    const int result = io_.write(io_.context, index_, data, size);
    if (processed) {
        *processed = result == 0 ? size : 0;
    }
    return result == 0 ? S_OK : E_ABORT;
}

Z7_COM7F_IMF(Output::Seek(Int64 offset, UInt32 whence, UInt64 *position))
{
    if (index_ != archive_index) {
        return E_NOTIMPL;
    }
    uint64_t result = 0;
    if (io_.seek(io_.context, index_, offset, whence, &result) != 0) {
        return E_ABORT;
    }
    if (position) {
        *position = result;
    }
    return S_OK;
}

Z7_COM7F_IMF(Output::SetSize(UInt64 size))
{
    if (index_ != archive_index) {
        return E_NOTIMPL;
    }
    return io_.truncate(io_.context, size) == 0 ? S_OK : E_ABORT;
}

HRESULT password_bstr(const char *password, BSTR *value)
{
    if (!password) {
        return E_ABORT;
    }
    UString wide;
    if (!ConvertUTF8ToUnicode(AString(password), wide)) {
        return E_INVALIDARG;
    }
    return StringToBstr(wide, value);
}

class OpenCallback final : public IArchiveOpenCallback, public ICryptoGetTextPassword, public IArchiveOpenVolumeCallback, public CMyUnknownImp
{
    Z7_IFACES_IMP_UNK_3(IArchiveOpenCallback, ICryptoGetTextPassword, IArchiveOpenVolumeCallback)

    const frit_native_seven_zip_io &io_;
    const char *password_;

  public:
    UInt32 streams_opened = 1;

    OpenCallback(const frit_native_seven_zip_io &io, const char *password) : io_(io), password_(password)
    {
    }
};

Z7_COM7F_IMF(OpenCallback::SetTotal(const UInt64 *, const UInt64 *))
{
    return S_OK;
}

Z7_COM7F_IMF(OpenCallback::SetCompleted(const UInt64 *, const UInt64 *))
{
    return S_OK;
}

Z7_COM7F_IMF(OpenCallback::CryptoGetTextPassword(BSTR *value))
{
    COM_TRY_BEGIN
    return password_bstr(password_, value);
    COM_TRY_END
}

Z7_COM7F_IMF(OpenCallback::GetProperty(PROPID property, PROPVARIANT *value))
{
    COM_TRY_BEGIN
    CPropVariant result;
    if (property == kpidName && io_.volume_name) {
        UString name;
        if (!ConvertUTF8ToUnicode(AString(io_.volume_name), name)) {
            return E_INVALIDARG;
        }
        result = name;
    }
    result.Detach(value);
    return S_OK;
    COM_TRY_END
}

Z7_COM7F_IMF(OpenCallback::GetStream(const wchar_t *name, IInStream **stream))
{
    COM_TRY_BEGIN
    *stream = nullptr;
    if (!io_.open_volume) {
        return S_FALSE;
    }
    AString utf8;
    ConvertUnicodeToUTF8(UString(name), utf8);
    uint32_t index;
    if (io_.open_volume(io_.context, utf8.Ptr(), &index) != 0) {
        return E_ABORT;
    }
    CMyComPtr<IInStream> input(new Input(io_, index));
    *stream = input.Detach();
    ++streams_opened;
    return S_OK;
    COM_TRY_END
}

class ExtractCallback final : public IArchiveExtractCallback, public ICryptoGetTextPassword, public CMyUnknownImp
{
    Z7_IFACES_IMP_UNK_2(IArchiveExtractCallback, ICryptoGetTextPassword)
    Z7_IFACE_COM7_IMP(IProgress)

    const frit_native_seven_zip_io &io_;
    const char *password_;
    IInArchive &archive_;

  public:
    int result = FRIT_NATIVE_SEVEN_ZIP_OK;

    ExtractCallback(const frit_native_seven_zip_io &io, const char *password, IInArchive &archive) : io_(io), password_(password), archive_(archive)
    {
    }
};

Z7_COM7F_IMF(ExtractCallback::SetTotal(UInt64))
{
    return S_OK;
}

Z7_COM7F_IMF(ExtractCallback::SetCompleted(const UInt64 *))
{
    return S_OK;
}

Z7_COM7F_IMF(ExtractCallback::GetStream(UInt32 index, ISequentialOutStream **stream, Int32 mode))
{
    COM_TRY_BEGIN
    *stream = nullptr;
    if (io_.check_size) {
        CPropVariant property;
        RINOK(archive_.GetProperty(index, kpidSize, &property))
        const UInt64 size = property.vt == VT_UI8 ? property.uhVal.QuadPart : property.vt == VT_UI4 ? property.ulVal : 0;
        if (io_.check_size(io_.context, size) != 0) {
            return E_ABORT;
        }
    }
    if (mode == NArchive::NExtract::NAskMode::kExtract) {
        CMyComPtr<ISequentialOutStream> output(new Output(io_, index));
        *stream = output.Detach();
    }
    return S_OK;
    COM_TRY_END
}

Z7_COM7F_IMF(ExtractCallback::PrepareOperation(Int32))
{
    return S_OK;
}

Z7_COM7F_IMF(ExtractCallback::SetOperationResult(Int32 operation))
{
    if (operation != NArchive::NExtract::NOperationResult::kOK) {
        result = operation == NArchive::NExtract::NOperationResult::kCRCError ? FRIT_NATIVE_SEVEN_ZIP_CRC_ERROR : FRIT_NATIVE_SEVEN_ZIP_ERROR;
        return E_ABORT;
    }
    return S_OK;
}

Z7_COM7F_IMF(ExtractCallback::CryptoGetTextPassword(BSTR *value))
{
    COM_TRY_BEGIN
    return password_bstr(password_, value);
    COM_TRY_END
}

class UpdateCallback final : public IArchiveUpdateCallback, public ICryptoGetTextPassword2, public CMyUnknownImp
{
    Z7_IFACES_IMP_UNK_2(IArchiveUpdateCallback, ICryptoGetTextPassword2)
    Z7_IFACE_COM7_IMP(IProgress)

    const frit_native_seven_zip_io &io_;
    const char *password_;
    const frit_native_seven_zip_member *members_;

  public:
    UpdateCallback(const frit_native_seven_zip_io &io, const char *password, const frit_native_seven_zip_member *members)
        : io_(io), password_(password), members_(members)
    {
    }
};

Z7_COM7F_IMF(UpdateCallback::SetTotal(UInt64))
{
    return S_OK;
}

Z7_COM7F_IMF(UpdateCallback::SetCompleted(const UInt64 *))
{
    return S_OK;
}

Z7_COM7F_IMF(UpdateCallback::GetUpdateItemInfo(UInt32, Int32 *new_data, Int32 *new_props, UInt32 *index_in_archive))
{
    *new_data = 1;
    *new_props = 1;
    *index_in_archive = archive_index;
    return S_OK;
}

Z7_COM7F_IMF(UpdateCallback::GetProperty(UInt32 index, PROPID id, PROPVARIANT *value))
{
    COM_TRY_BEGIN
    CPropVariant result;
    const frit_native_seven_zip_member &member = members_[index];
    switch (id) {
    case kpidPath: {
        UString name;
        if (!ConvertUTF8ToUnicode(AString(member.name), name)) {
            return E_INVALIDARG;
        }
        result = name;
        break;
    }
    case kpidSize:
        result = static_cast<UInt64>(member.size);
        break;
    case kpidIsDir:
        result = (member.flags & FRIT_NATIVE_SEVEN_ZIP_DIRECTORY) != 0;
        break;
    case kpidIsAnti:
        result = (member.flags & FRIT_NATIVE_SEVEN_ZIP_ANTI) != 0;
        break;
    case kpidAttrib:
        if (member.flags & FRIT_NATIVE_SEVEN_ZIP_ATTRIBUTES) {
            result = static_cast<UInt32>(member.attributes);
        }
        break;
    default:
        for (unsigned i = 0; i < 3; ++i) {
            if (id == time_properties[i] && (member.flags & (FRIT_NATIVE_SEVEN_ZIP_CTIME << i))) {
                const uint64_t time = member.times[i];
                const FILETIME timestamp = {static_cast<DWORD>(time), static_cast<DWORD>(time >> 32)};
                result = timestamp;
            }
        }
    }
    result.Detach(value);
    return S_OK;
    COM_TRY_END
}

Z7_COM7F_IMF(UpdateCallback::GetStream(UInt32 index, ISequentialInStream **stream))
{
    COM_TRY_BEGIN
    *stream = nullptr;
    if (!(members_[index].flags & (FRIT_NATIVE_SEVEN_ZIP_DIRECTORY | FRIT_NATIVE_SEVEN_ZIP_ANTI))) {
        CMyComPtr<ISequentialInStream> input(new Input(io_, index));
        *stream = input.Detach();
    }
    return S_OK;
    COM_TRY_END
}

Z7_COM7F_IMF(UpdateCallback::SetOperationResult(Int32 result))
{
    return result == NArchive::NExtract::NOperationResult::kOK ? S_OK : E_FAIL;
}

Z7_COM7F_IMF(UpdateCallback::CryptoGetTextPassword2(Int32 *defined, BSTR *value))
{
    COM_TRY_BEGIN
    *defined = password_ != nullptr;
    return *defined ? password_bstr(password_, value) : S_OK;
    COM_TRY_END
}

HRESULT set_properties(ISetProperties &handler, const frit_native_seven_zip_property *properties, UInt32 count, bool multi_filter)
{
    std::vector<UString> names(count + 2);
    std::vector<const wchar_t *> pointers;
    std::vector<CPropVariant> values(count + 2);
    pointers.reserve(count + 2);
    names[0] = L"mt";
    pointers.push_back(names[0].Ptr());
    values[0] = static_cast<UInt32>(1);
    names[1] = L"mtf";
    pointers.push_back(names[1].Ptr());
    values[1] = multi_filter;
    for (UInt32 i = 0; i < count; ++i) {
        const frit_native_seven_zip_property &property = properties[i];
        if (!ConvertUTF8ToUnicode(AString(property.name), names[i + 2])) {
            return E_INVALIDARG;
        }
        pointers.push_back(names[i + 2].Ptr());
        if (property.kind == FRIT_NATIVE_SEVEN_ZIP_PROPERTY_NUMBER) {
            values[i + 2] = static_cast<UInt32>(property.number);
        } else if (property.kind == FRIT_NATIVE_SEVEN_ZIP_PROPERTY_BOOL) {
            values[i + 2] = property.number != 0;
        } else if (property.kind == FRIT_NATIVE_SEVEN_ZIP_PROPERTY_STRING) {
            UString value;
            if (!ConvertUTF8ToUnicode(AString(property.value), value)) {
                return E_INVALIDARG;
            }
            values[i + 2] = value;
        }
    }
    return handler.SetProperties(pointers.data(), values.data(), count + 2);
}

HRESULT open_archive(const frit_native_seven_zip_io &io, uint8_t format, const char *password, CMyComPtr<IInArchive> &handler)
{
    UInt64 search_limit = 0;
    if (format == FRIT_NATIVE_SEVEN_ZIP_FORMAT_7Z) {
        auto *seven_zip = new NArchive::N7z::CHandler;
        handler = seven_zip;
        RINOK(set_properties(*seven_zip, nullptr, 0, false))
        /* Search for the signature after a self-extracting stub as the 7-Zip CLI does. */
        search_limit = 1 << 23;
    } else {
        const CArcInfo *registered = registered_formats[format];
        if (!registered) {
            return E_NOTIMPL;
        }
        handler = registered->CreateInArchive();
    }
    CMyComPtr<IInStream> input(new Input(io, archive_index));
    auto *callback_impl = new OpenCallback(io, password);
    CMyComPtr<IArchiveOpenCallback> callback(callback_impl);
    RINOK(handler->Open(input, &search_limit, callback))
    if (format == FRIT_NATIVE_SEVEN_ZIP_FORMAT_CAB && io.open_volume) {
        CPropVariant property;
        RINOK(handler->GetArchiveProperty(kpidNumVolumes, &property))
        if (property.vt != VT_UI4 || property.ulVal != callback_impl->streams_opened) {
            return S_FALSE;
        }
    }
    return S_OK;
}

HRESULT member_count(IInArchive &handler, uint8_t format, UInt32 &count)
{
    RINOK(handler.GetNumberOfItems(&count))
    if (format == FRIT_NATIVE_SEVEN_ZIP_FORMAT_XAR && count != 0) {
        /* The upstream handler appends a virtual TOC item with no directory property. */
        CPropVariant directory;
        RINOK(handler.GetProperty(count - 1, kpidIsDir, &directory))
        if (directory.vt == VT_EMPTY) {
            --count;
        }
    }
    return S_OK;
}

HRESULT visit_member(IInArchive &archive, UInt32 index, void *context, frit_native_seven_zip_visit visit)
{
    frit_native_seven_zip_member member = {};
    CPropVariant property;
    AString name;
    RINOK(archive.GetProperty(index, kpidPath, &property))
    if (property.vt == VT_BSTR) {
        ConvertUnicodeToUTF8(UString(property.bstrVal), name);
    }
    member.name = name.Ptr();
    RINOK(archive.GetProperty(index, kpidSize, &property))
    if (property.vt == VT_UI8) {
        member.size = property.uhVal.QuadPart;
    } else if (property.vt == VT_UI4) {
        member.size = property.ulVal;
    }
    RINOK(archive.GetProperty(index, kpidIsDir, &property))
    if (property.vt == VT_BOOL && property.boolVal) {
        member.flags |= FRIT_NATIVE_SEVEN_ZIP_DIRECTORY;
    }
    RINOK(archive.GetProperty(index, kpidIsAnti, &property))
    if (property.vt == VT_BOOL && property.boolVal) {
        member.flags |= FRIT_NATIVE_SEVEN_ZIP_ANTI;
    }
    RINOK(archive.GetProperty(index, kpidCRC, &property))
    if (property.vt == VT_UI4) {
        member.crc = property.ulVal;
        member.flags |= FRIT_NATIVE_SEVEN_ZIP_CRC;
    }
    RINOK(archive.GetProperty(index, kpidAttrib, &property))
    if (property.vt == VT_UI4) {
        member.attributes = property.ulVal;
        member.flags |= FRIT_NATIVE_SEVEN_ZIP_ATTRIBUTES;
    }
    for (unsigned i = 0; i < 3; ++i) {
        RINOK(archive.GetProperty(index, time_properties[i], &property))
        if (property.vt == VT_FILETIME) {
            member.flags |= FRIT_NATIVE_SEVEN_ZIP_CTIME << i;
            member.times[i] = (static_cast<uint64_t>(property.filetime.dwHighDateTime) << 32) | property.filetime.dwLowDateTime;
        }
    }
    return visit(context, &member) == 0 ? S_OK : E_ABORT;
}

} /* namespace */

void RegisterArc(const CArcInfo *format) noexcept
{
    registered_formats[format->Id] = format;
}

int frit_native_seven_zip_list(const frit_native_seven_zip_io *io, uint8_t format, const char *password, frit_native_seven_zip_visit visit)
{
    try {
        CMyComPtr<IInArchive> handler;
        const HRESULT opened = open_archive(*io, format, password, handler);
        if (opened != S_OK) {
            return status(opened);
        }
        UInt32 count = 0;
        const HRESULT counted = member_count(*handler, format, count);
        if (counted != S_OK) {
            return status(counted);
        }
        for (UInt32 i = 0; i < count; ++i) {
            const HRESULT visited = visit_member(*handler, i, io->context, visit);
            if (visited != S_OK) {
                return status(visited);
            }
        }
        return FRIT_NATIVE_SEVEN_ZIP_OK;
    } catch (const std::bad_alloc &) {
        return FRIT_NATIVE_SEVEN_ZIP_MEMORY_ERROR;
    } catch (...) {
        return FRIT_NATIVE_SEVEN_ZIP_ERROR;
    }
}

int frit_native_seven_zip_extract(const frit_native_seven_zip_io *io, uint8_t format, const char *password, const uint32_t *indices, uint32_t count)
{
    try {
        CMyComPtr<IInArchive> handler;
        const HRESULT opened = open_archive(*io, format, password, handler);
        if (opened != S_OK) {
            return status(opened);
        }
        UInt32 item_count = 0;
        const HRESULT counted = member_count(*handler, format, item_count);
        if (counted != S_OK || count == 0 || indices[count - 1] >= item_count) {
            return counted == S_OK ? FRIT_NATIVE_SEVEN_ZIP_ERROR : status(counted);
        }
        auto *extract = new ExtractCallback(*io, password, *handler);
        CMyComPtr<IArchiveExtractCallback> callback(extract);
        const HRESULT extracted = handler->Extract(indices, count, 0, callback);
        return extract->result == FRIT_NATIVE_SEVEN_ZIP_OK ? status(extracted) : extract->result;
    } catch (const std::bad_alloc &) {
        return FRIT_NATIVE_SEVEN_ZIP_MEMORY_ERROR;
    } catch (...) {
        return FRIT_NATIVE_SEVEN_ZIP_ERROR;
    }
}

int frit_native_seven_zip_write(const frit_native_seven_zip_io *io, const char *password, const frit_native_seven_zip_member *members,
    uint32_t count, const frit_native_seven_zip_property *properties, uint32_t property_count)
{
    try {
        NArchive::N7z::CHandler handler;
        /* The single-thread mixer cannot encode some branching graphs such as BCJ2 plus LZMA2. */
        const HRESULT configured = set_properties(handler, properties, property_count, true);
        if (configured != S_OK) {
            return status(configured);
        }
        CMyComPtr<IOutStream> output(new Output(*io, archive_index));
        CMyComPtr<IArchiveUpdateCallback> callback(new UpdateCallback(*io, password, members));
        return status(static_cast<IOutArchive &>(handler).UpdateItems(output, count, callback));
    } catch (const std::bad_alloc &) {
        return FRIT_NATIVE_SEVEN_ZIP_MEMORY_ERROR;
    } catch (...) {
        return FRIT_NATIVE_SEVEN_ZIP_ERROR;
    }
}
